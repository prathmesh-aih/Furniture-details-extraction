import os
import json
import time
import datetime
import redis
import logging
from dotenv import load_dotenv

from shared.pipeline import run_pipeline
from shared.excel_builder import write_excel
from costing.cost_manager import CostManager

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [WORKER] %(levelname)s — %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("worker")

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
REDIS_DB   = int(os.getenv("REDIS_DB", 0))

OUTPUT_DIR = os.getenv("OUTPUT_DIR", "/app/shared_data/outputs")
os.makedirs(OUTPUT_DIR, exist_ok=True)

def get_redis():
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)

def run_worker(rc: redis.Redis):
    log.info("👷 Worker process initialized. Listening to global_work_queue...")

    try:
        from costing.price_updater import update_model_prices
        log.info("💰 Running price updater to generate/update model_prices.json...")
        update_model_prices()
    except Exception as exc:
        log.warning(f"⚠️ Price updater execution note: {exc}")

    while True:
        try:
            res = rc.blpop("global_work_queue", timeout=2)
            if not res:
                continue

            _, raw_payload = res
            task = json.loads(raw_payload)

            job_id = task.get("job_id")
            file_path = task.get("file_path")
            page_start = task.get("page_start")
            page_end = task.get("page_end")

            deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
            model_name = os.getenv("AZURE_OPENAI_MODEL_NAME") or os.getenv("AZURE_OPENAI_ENGINE") or deployment.replace("-glo-std", "").replace("-std", "")
            cost_manager = CostManager()

            start_dt = datetime.datetime.now()
            start_time = time.time()

            log.info("=" * 70)
            log.info(f"⏱️ JOB STARTED: {start_dt.strftime('%Y-%m-%d %H:%M:%S')}")
            log.info(f"📋 Job ID: {job_id} | File: {os.path.basename(file_path)}")
            log.info(f"🤖 Azure Deployment: {deployment} | Model for Costing: {model_name}")
            
            model_details = cost_manager.get_model_details(model_name)
            if model_details:
                res_name = model_details.get("resolved_model_name", model_name)
                prov = model_details.get("litellm_provider", "N/A")
                mode = model_details.get("mode", "N/A")
                in_rate = model_details.get("input_cost_per_token", 0.0)
                out_rate = model_details.get("output_cost_per_token", 0.0)
                in_1m = in_rate * 1_000_000
                out_1m = out_rate * 1_000_000
                log.info(f"💵 Model Pricing Rates Loaded for '{res_name}':")
                log.info(f"   • Provider: {prov} | Mode: {mode}")
                log.info(f"   • Input Rate:  ${in_rate:.8f} / token (${in_1m:.4f} / 1M tokens)")
                log.info(f"   • Output Rate: ${out_rate:.8f} / token (${out_1m:.4f} / 1M tokens)")
            else:
                log.warning(f"⚠️ Pricing details for model '{model_name}' could not be resolved from model_prices.json!")
            log.info("=" * 70)


            rc.hset(f"job_status:{job_id}", mapping={
                "status": "PROCESSING",
                "progress": "0%",
                "start_time": start_dt.strftime('%Y-%m-%d %H:%M:%S'),
            })

            try:
                page_range = range(int(page_start), int(page_end) + 1) if (page_start is not None and page_end is not None and str(page_start).strip() != "" and str(page_end).strip() != "") else None
            except (ValueError, TypeError):
                page_range = None

            def _progress(idx, total, page, usage, p_in=0, p_out=0):
                pct = f"{int((idx / total) * 100)}%"
                fname = os.path.basename(file_path)
                if p_in or p_out:
                    cost_manager.log_usage(model_name, p_in, p_out, filename=fname)

                curr_cost = cost_manager.generate_total()
                curr_summary = curr_cost.get("summary", {})
                tot_c = float(curr_summary.get("total_cost", 0.0))
                fmt_cost = f"${tot_c:.4f}"

                rc.hset(f"job_status:{job_id}", mapping={
                    "progress": pct,
                    "current_page": page.page_number,
                    "total_pages": total,
                    "tokens_used": usage.total_tokens,
                    "total_cost": fmt_cost,
                    "cost_summary": json.dumps(curr_cost),
                })
                log.info(f"  Job {job_id}: Page {page.page_number}/{total} ({pct}) - Tokens: {usage.total_tokens:,} | Cost: {fmt_cost}")

            df, usage = run_pipeline(
                pdf_path=file_path,
                dpi=150,
                page_range=page_range,
                progress_callback=_progress,
            )

            output_excel_path = os.path.join(OUTPUT_DIR, f"{job_id}_extracted.xlsx")
            cost_summary = cost_manager.generate_total()
            summary_block = cost_summary.get("summary", {})
            tot_cost_val = float(summary_block.get("total_cost", 0.0))
            formatted_cost = f"${tot_cost_val:.4f}"
            
            # Write Excel output with costing breakdown
            write_excel(df, output_excel_path, cost_summary=cost_summary)

            end_dt = datetime.datetime.now()
            elapsed_seconds = round(time.time() - start_time, 2)
            minutes, secs = divmod(int(elapsed_seconds), 60)
            duration_str = f"{minutes}m {secs}s ({elapsed_seconds}s)"

            log.info("=" * 70)
            log.info(f"⏱️ JOB COMPLETED: {end_dt.strftime('%Y-%m-%d %H:%M:%S')}")
            log.info(f"⏱️ Total Duration: {duration_str}")
            log.info(f"📊 Total Rows: {len(df)} | Pages: {df['_source_page'].nunique() if len(df) else 0}")
            log.info(f" Token Usage: Input={usage.input_tokens:,}, Output={usage.output_tokens:,}, Total={usage.total_tokens:,}")
            log.info(f"💰 Estimated Total Cost: {formatted_cost}")
            log.info("=" * 70)

            rc.hset(f"job_status:{job_id}", mapping={
                "status": "COMPLETED",
                "progress": "100%",
                "end_time": end_dt.strftime('%Y-%m-%d %H:%M:%S'),
                "elapsed_seconds": elapsed_seconds,
                "duration_formatted": duration_str,
                "total_rows": len(df),
                "needs_review_count": int(df["_needs_review"].sum()) if "_needs_review" in df else 0,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "total_cost": formatted_cost,
                "cost_summary": json.dumps(cost_summary),
                "output_file": output_excel_path,
            })

        except redis.ConnectionError as e:
            log.error(f"❌ Redis connection lost: {e}. Retrying in 5s...")
            time.sleep(5)
        except Exception as e:
            log.exception(f"❌ Error processing worker task: {e}")
            time.sleep(1)

if __name__ == "__main__":
    rc = get_redis()
    for attempt in range(30):
        try:
            rc.ping()
            log.info("✅ Redis connected.")
            break
        except redis.ConnectionError:
            log.warning(f"⏳ Redis not ready, retry {attempt + 1}/30...")
            time.sleep(2)
    else:
        log.error("❌ Could not connect to Redis. Exiting.")
        exit(1)

    run_worker(rc)
