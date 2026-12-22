"""FastAPI application factory.

Run locally with::

    uvicorn app.main:app --app-dir apps/api --reload
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import ask, documents, health, jobs, search
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import configure_logging
from app.core.security import RateLimitMiddleware, SecurityHeadersMiddleware

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title="GPT-SJC API",
        description=(
            "Backend for GPT-SJC, a student-built multilingual college "
            "helpdesk prototype. Not an official college service."
        ),
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # security headers on every response + per-client
    # rate limiting on public ask/upload endpoints (protects free-tier
    # provider quotas; 429 + Retry-After when exceeded).
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        RateLimitMiddleware,
        ask_per_minute=settings.rate_limit_ask_per_minute,
        ask_burst=settings.rate_limit_ask_burst,
        upload_per_minute=settings.rate_limit_upload_per_minute,
        upload_burst=settings.rate_limit_upload_burst,
        trust_proxy_headers=settings.trust_proxy_headers,
    )

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    app.include_router(health.router)
    app.include_router(documents.router)
    app.include_router(jobs.router)
    app.include_router(search.router)
    app.include_router(ask.router)
    return app


app = create_app()
