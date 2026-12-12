"""GoldenPath backend (Person 1): BMTC + weather collection, traffic processing, responder GPS, status.

Run: .venv\\Scripts\\python.exe -m uvicorn backend.app:app --port 8000
API: docs/CONTRACTS.md §1 and §5. Settings: backend/config.py / .env.example.
"""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, text

from backend import auth, bmtc, config, db, traffic, vehicles, weather

log = logging.getLogger("goldenpath.backend")

# name -> (collector, poll interval s); each collector records its own SourceStatus and never raises on upstream failure
JOBS = {
    "bmtc": (bmtc.collect_bmtc, config.BMTC_POLL_S),
    "weather": (weather.collect_weather, config.WEATHER_POLL_S),
    "traffic_processing": (traffic.process_traffic, config.PROCESS_POLL_S),
}


def _run(fn):
    with db.SessionLocal() as s:
        return fn(s)


async def _loop(name, fn, every):
    while True:
        try:
            await asyncio.to_thread(_run, fn)
        except Exception as e:  # a bug in one collector must not kill the others
            log.exception("%s failed", name)
            with db.SessionLocal() as s:
                db.mark_source(s, name, False, error=repr(e))
                s.commit()
        await asyncio.sleep(every)


@asynccontextmanager
async def lifespan(app):
    db.init_db()
    tasks = [asyncio.create_task(_loop(n, fn, every)) for n, (fn, every) in JOBS.items()] if config.SCHEDULER else []
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="GoldenPath backend", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["*"],
                   allow_headers=["Authorization", "Content-Type"])
for r in (auth.router, vehicles.router, traffic.router, weather.router):
    app.include_router(r)


@app.get("/api/health")
def health(s=Depends(db.get_db)):
    try:
        s.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Database unreachable")
    return {"status": "ok", "db": "ok"}


@app.get("/api/status")
def status(s=Depends(db.get_db)):
    now = db.utcnow()
    rows = {r.name: r for r in s.scalars(select(db.SourceStatus))}
    out = {}
    for name, (_, every) in JOBS.items():
        r = rows.get(name)
        iso = lambda t: t.isoformat() if t else None
        out[name] = {"last_success": iso(r and r.last_success), "last_attempt": iso(r and r.last_attempt),
                     "last_error": r and r.last_error, "records_last_run": r.records_last_run if r else 0,
                     "mode": r and r.mode,
                     "fresh": bool(r and r.last_success and now - r.last_success <= timedelta(seconds=3 * every))}
    return {"generated_at": now.isoformat(), "sources": out}
