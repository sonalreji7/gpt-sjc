"""Ingestion job observability endpoints (admin-only)."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import get_repository, require_admin
from app.db.models import JobStatus, JobType
from app.db.repositories import Repository

router = APIRouter(
    prefix="/api/jobs",
    tags=["jobs"],
    dependencies=[Depends(require_admin)],
)


class JobOut(BaseModel):
    id: uuid.UUID
    job_type: JobType
    status: JobStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_message: str | None = None
    created_at: datetime


@router.get("", response_model=list[JobOut])
def list_jobs(
    status: JobStatus | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    repo: Repository = Depends(get_repository),
) -> list[JobOut]:
    return [JobOut(**j.model_dump()) for j in repo.list_jobs(status=status, limit=limit)]


@router.get("/{job_id}", response_model=JobOut)
def get_job(
    job_id: uuid.UUID,
    repo: Repository = Depends(get_repository),
) -> JobOut:
    job = repo.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return JobOut(**job.model_dump())
