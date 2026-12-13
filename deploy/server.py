"""Both services in one process, for one Cloud Run service: /v1/* -> prediction service, everything else -> backend.

Each app keeps its own middleware (CORS, rate limit, headers). Their startup and shutdown (database and collectors,
road graph and model) both run. The prediction service still reads traffic from the backend over HTTP: point
GP_BACKEND_URL at this same server (see Dockerfile). At first start the backend is not listening yet, so the model
trains on simulated history, as it does whenever the backend has under 3 days of data.

Run: uvicorn deploy.server:app
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.app import app as backend_app
from goldenpath.service import app as predict_app


@asynccontextmanager
async def _both(_):
    async with backend_app.router.lifespan_context(backend_app), predict_app.router.lifespan_context(predict_app):
        yield


_lifespan = FastAPI(lifespan=_both)


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        return await _lifespan(scope, receive, send)
    target = predict_app if scope.get("path", "").startswith("/v1") else backend_app
    await target(scope, receive, send)
