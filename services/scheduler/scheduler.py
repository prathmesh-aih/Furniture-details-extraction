"""
Scheduler Service — Mizuho Architecture
=========================================
Pure Python asyncio round-robin task dispatcher.
No Celery. No Celery Beat.

Algorithm every TICK_SECONDS:
  For each active session in active_sessions_set (round-robin):
      Pop 1 task payload from pending_tasks:{user}:{session}
      Push payload JSON to global_work_queue
      Workers BLPOP from global_work_queue and process the catalog page chunks.
"""
import os
import json
import time
import redis
import logging
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [SCHEDULER] %(levelname)s — %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("scheduler")

REDIS_HOST   = os.getenv("REDIS_HOST", "redis")
REDIS_PORT   = int(os.getenv("REDIS_PORT", 6379))
REDIS_DB     = int(os.getenv("REDIS_DB", 0))
TICK_SECONDS = float(os.getenv("SCHEDULER_TICK", 1.0))

def get_redis():
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)

def run_scheduler(rc: redis.Redis):
    """
    Main scheduler loop.
    Each iteration dispatches ONE task per active session (round-robin fairness).
    """
    log.info("🚀 Round-Robin Scheduler started. Waiting for active sessions...")

    while True:
        try:
            active_sessions = rc.smembers("active_sessions_set")

            if not active_sessions:
                time.sleep(TICK_SECONDS)
                continue

            dispatched = 0

            for session_full in list(active_sessions):
                parts = session_full.split(":", 1)
                if len(parts) != 2:
                    log.warning(f"⚠️ Malformed session key: {session_full}")
                    rc.srem("active_sessions_set", session_full)
                    continue

                user_id, session_id = parts
                pending_key = f"pending_tasks:{user_id}:{session_id}"

                # Pop ONE task payload from this session's private queue
                raw_payload = rc.lpop(pending_key)

                if raw_payload:
                    # Push to global work queue — workers BLPOP from here
                    rc.rpush("global_work_queue", raw_payload)
                    dispatched += 1
                    log.info(f"📤 Dispatched task → [{user_id}:{session_id}]")
                else:
                    # Session queue empty — remove from active set
                    rc.srem("active_sessions_set", session_full)
                    log.info(f"✅ Session [{session_full}] completed, removed from active set.")

            if dispatched:
                log.info(f"   Round complete: {dispatched} task(s) dispatched across {len(active_sessions)} session(s).")

        except redis.ConnectionError as e:
            log.error(f"❌ Redis connection lost: {e}. Retrying in 5s...")
            time.sleep(5)
        except Exception as e:
            log.exception(f"❌ Unexpected scheduler error: {e}")
            time.sleep(1)

        time.sleep(TICK_SECONDS)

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

    run_scheduler(rc)
