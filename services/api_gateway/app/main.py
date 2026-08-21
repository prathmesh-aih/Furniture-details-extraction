import os
import uuid
import json
import shutil
import redis
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

app = FastAPI(
    title="Furniture Catalog PDF Extraction API Gateway",
    description="FastAPI REST API Gateway for multi-page PDF catalog extraction with Redis Round-Robin queuing.",
    version="1.0.0",
)

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
REDIS_DB = int(os.getenv("REDIS_DB", 0))

UPLOAD_DIR = os.getenv("UPLOAD_DIR", "/app/shared_data/uploads")
OUTPUT_DIR = os.getenv("OUTPUT_DIR", "/app/shared_data/outputs")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

def get_redis():
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)

class JobSubmissionResponse(BaseModel):
    job_id: str
    session_id: str
    status: str
    message: str

@app.get("/")
def read_root():
    return {"status": "online", "service": "PDF Extraction API Gateway"}

@app.post("/api/v1/extract", response_model=JobSubmissionResponse)
async def submit_extraction(
    file: UploadFile = File(...),
    user_id: str = Form("default_user"),
    page_start: int | None = Form(None),
    page_end: int | None = Form(None),
):
    if not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    job_id = str(uuid.uuid4())[:8]
    session_id = str(uuid.uuid4())[:8]
    
    saved_filename = f"{job_id}_{file.filename}"
    file_path = os.path.join(UPLOAD_DIR, saved_filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    rc = get_redis()
    
    # Mizuho Pattern: Add to pending session queue & active sessions set
    session_key = f"{user_id}:{session_id}"
    pending_key = f"pending_tasks:{user_id}:{session_id}"
    
    task_info = {
        "job_id": job_id,
        "user_id": user_id,
        "session_id": session_id,
        "file_path": file_path,
        "saved_filename": saved_filename,
        "page_start": page_start,
        "page_end": page_end,
    }
    
    # Save job initial status in Redis hash
    rc.hset(f"job_status:{job_id}", mapping={
        "job_id": job_id,
        "status": "QUEUED",
        "progress": "0%",
        "total_rows": 0,
        "output_file": "",
    })
    
    rc.rpush(pending_key, json.dumps(task_info))
    rc.sadd("active_sessions_set", session_key)

    return JobSubmissionResponse(
        job_id=job_id,
        session_id=session_id,
        status="QUEUED",
        message="PDF catalog task queued into Round-Robin dispatcher.",
    )

@app.get("/api/v1/jobs/{job_id}/status")
def get_job_status(job_id: str):
    rc = get_redis()
    status_data = rc.hgetall(f"job_status:{job_id}")
    if not status_data:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    return status_data

@app.get("/api/v1/jobs/{job_id}/download")
def download_result(job_id: str):
    rc = get_redis()
    status_data = rc.hgetall(f"job_status:{job_id}")
    output_file = status_data.get("output_file") if status_data else None
    
    if not output_file or not os.path.exists(output_file):
        excel_path = os.path.join(OUTPUT_DIR, f"{job_id}_extracted.xlsx")
        if os.path.exists(excel_path):
            output_file = excel_path
        else:
            raise HTTPException(status_code=404, detail="Result spreadsheet not ready or file missing.")

    return FileResponse(
        path=output_file,
        filename=f"extracted_{job_id}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
