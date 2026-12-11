"""Health/readiness endpoints."""

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health(settings: Settings = Depends(get_settings)) -> dict[str, object]:
    return {
        "status": "ok",
        "app_env": settings.app_env,
        "supabase_configured": settings.supabase_configured,
        "storage_backend": settings.storage_backend,
        "embedding_provider": settings.embedding_provider,
    }
