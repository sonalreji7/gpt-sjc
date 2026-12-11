"""End-to-end ingestion pipeline tests (service level)."""

import pytest
from ingestion.embeddings.provider import FakeEmbeddingProvider
from ingestion.parsers.validation import PdfValidationError

from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.db.models import DocumentStatus
from app.db.repositories import InMemoryRepository
from app.services.ingestion import IngestionService
from app.services.storage import MemoryStorage
from tests.fixtures.make_pdf import SAMPLE_PAGE_1, make_pdf


@pytest.fixture()
def service(
    repo: InMemoryRepository, storage: MemoryStorage, settings: Settings
) -> IngestionService:
    return IngestionService(
        settings=settings,
        repository=repo,
        storage=storage,
        embedding_provider=FakeEmbeddingProvider(dim=settings.embedding_dim),
    )


def test_ingest_creates_pending_document_with_chunks(service, repo):
    data = make_pdf([SAMPLE_PAGE_1])
    result = service.ingest_pdf(data=data, filename="admission.pdf", title="Admission notice")
    doc = result.document
    assert doc.status == DocumentStatus.PENDING  # never searchable yet
    assert doc.content_hash
    assert result.chunk_count >= 1
    chunks = repo.list_contents(doc.id)
    assert len(chunks) == result.chunk_count
    assert all(c.page_number == 1 for c in chunks)
    # M4: every chunk is embedded at ingest time.
    assert all(c.embedding is not None and len(c.embedding) == 1024 for c in chunks)


def test_duplicate_bytes_rejected(service):
    data = make_pdf([SAMPLE_PAGE_1])
    service.ingest_pdf(data=data, filename="a.pdf", title="First")
    with pytest.raises(ConflictError):
        service.ingest_pdf(data=data, filename="a-copy.pdf", title="Duplicate")


def test_invalid_pdf_rejected(service):
    with pytest.raises(PdfValidationError):
        service.ingest_pdf(data=b"not a pdf", filename="bad.pdf", title="Bad")


def test_job_recorded_and_audit_logged(service, repo):
    service.ingest_pdf(data=make_pdf([SAMPLE_PAGE_1]), filename="n.pdf", title="Notice")
    jobs = repo.list_jobs()
    assert jobs and jobs[0].status.value == "succeeded"
    logs = repo.list_audit_logs()
    assert logs and logs[0].action == "document.ingested"
