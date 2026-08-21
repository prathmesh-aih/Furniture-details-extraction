# Furniture Catalog PDF Extraction System (Mizuho Microservices Architecture)

Production-grade, microservices-based PDF extraction pipeline designed to process large PDF catalogs (200–500+ pages) into the client's Excel template (`Int.Pricing.Template..xlsx`).

Built following the **Mizuho project architecture**, featuring a decoupled REST API Gateway, pure Python Redis Round-Robin task dispatcher (no Celery required), multi-worker container scaling, and stateful multi-page product continuation.

---

## Directory Architecture

```text
Furniture-details-extraction/
├── shared/                         # Shared Core Extraction Package
│   ├── __init__.py
│   ├── schema.py                   # Client template schema & ActiveProductState
│   ├── pdf_utils.py                # PyMuPDF renderer & page layout chunking
│   ├── extractor.py                # Multimodal vision model prompt generator & response parser
│   ├── pipeline.py                 # Stateful multi-page extraction engine
│   └── excel_builder.py            # Client template Excel export writer
│
├── services/                       # Microservice Layer
│   ├── api_gateway/                # FastAPI REST API Gateway (Port 8000)
│   │   ├── app/
│   │   │   ├── __init__.py
│   │   │   └── main.py             # Upload, queue submission, status, download endpoints
│   │   └── Dockerfile
│   │
│   ├── scheduler/                  # Mizuho Round-Robin Dispatcher
│   │   ├── scheduler.py            # Round-robin algorithm iterating active_sessions_set
│   │   └── Dockerfile
│   │
│   ├── worker/                     # Scalable Background Worker Pool
│   │   ├── worker.py               # Worker loop popping from global_work_queue
│   │   └── Dockerfile
│   │
│   └── ui/                         # Streamlit Web UI Dashboard (Port 8501)
│       ├── app.py                  # Web upload, live queue progress dashboard, download
│       └── Dockerfile
│
├── shared_data/                    # Host-bound volume for uploads and output spreadsheets
│   ├── uploads/
│   └── outputs/
│
├── docker-compose.yml              # Microservice stack orchestration (Redis, API, Scheduler, Worker, UI)
├── .env                            # Azure OpenAI credentials & environment configuration
├── requirements.txt                # Unified production dependencies
└── README.md                       # Architecture & execution guide
```

---

## Key Mizuho Patterns Implemented

1. **Pure Python Redis Round-Robin Queueing (No Celery)**:
   - Enqueues jobs per catalog session into Redis `pending_tasks:{user_id}:{session_id}` and `active_sessions_set`.
   - The `scheduler.py` service iterates over active sessions in a fair Round-Robin loop and dispatches tasks to `global_work_queue`.
   - Worker containers pop from `global_work_queue` and process PDF catalog chunks in parallel.

2. **Stateful Multi-Page Item Continuation (`ActiveProductState`)**:
   - Solves multi-page item boundary splits where product headers, codes, and technical drawings appear on Page N, while category price tables (Cat.1, Cat.2, Pelle, Fabric) continue onto Page N+1 or N+2.
   - Automatically carries forward active product state to eliminate missing rows or hallucinated product codes.

3. **Client Excel Template Alignment (`Int.Pricing.Template..xlsx`)**:
   - Aligns extracted data directly with `Int.Pricing.Template..xlsx` column order and header specifications (including exact padding like `'List Price '`).

---

## Quick Start & Docker Deployment

### Environment Configuration (`.env`)
Create or verify `.env` in the root directory:
```ini
AZURE_OPENAI_ENDPOINT=https://your-azure-openai.openai.azure.com/
AZURE_OPENAI_API_KEY=your_api_key_here
AZURE_OPENAI_DEPLOYMENT=gpt-4o-mini
AZURE_OPENAI_API_VERSION=2024-12-01-preview
```

### Launch Microservice Stack (Direct Terminal Logs)
To run the containers with **live logs streamed directly into your terminal**, run without the `-d` (detached) flag:

```bash
# Build and launch all services with live terminal logs attached
docker compose up --build --scale worker=4
```

*(If you ever want to run in detached background mode instead, simply add `-d` at the end: `docker compose up --scale worker=4 -d`)*


### Microservice Endpoints:
- **Streamlit Web UI**: `http://localhost:8501`
- **FastAPI REST API**: `http://localhost:8000/docs`
- **Redis Queue**: `localhost:6379`

---

## REST API Integration

### 1. Submit Catalog Job
`POST /api/v1/extract`
```bash
curl -X POST "http://localhost:8000/api/v1/extract" \
  -F "file=@/path/to/catalog.pdf" \
  -F "user_id=client_app" \
  -F "page_start=1" \
  -F "page_end=20"
```

### 2. Check Job Status
`GET /api/v1/jobs/{job_id}/status`
```bash
curl "http://localhost:8000/api/v1/jobs/<job_id>/status"
```

### 3. Download Extracted Excel
`GET /api/v1/jobs/{job_id}/download`
```bash
curl -O "http://localhost:8000/api/v1/jobs/<job_id>/download"
```
