"""Probe: why 'What documents are required at admission?' abstains.

Runs ONE question through the real pipeline (same deps as the API server)
and prints each stage. Deletes nothing, writes nothing.
"""
from dotenv import load_dotenv
from pathlib import Path
import sys
load_dotenv(Path("apps/api/.env"))
sys.path.insert(0, "apps/api")
sys.path.insert(0, ".")

from app.core.config import get_settings
from app.db.repositories import build_repository
from ingestion.embeddings.provider import build_embedding_provider
from app.services.retrieval import RetrievalService
from app.services.answer import AnswerService, _evidence_documents, _filter_by_semantic_floor

Q = "What documents are required at admission?"

settings = get_settings()
print(f"provider={settings.embedding_provider} dim={settings.embedding_dim} floor={settings.min_semantic_score}")
print(f"supabase_configured={settings.supabase_configured} url={settings.supabase_url[:40]}")

repo = build_repository(settings)
emb = build_embedding_provider(settings)

# Stage 1: document inventory (status matters most)
docs = repo.list_documents(limit=200)
from collections import Counter
print(f"\ndocuments total={len(docs)} by status={Counter(str(d.status) for d in docs)}")
for d in docs[:200]:
    print(f"  status={d.status} current={d.is_current} cat={d.category} title={(d.title or '')[:60]!r} url={d.source_url}")

# Stage 2: semantic lane alone
qv = emb.embed_texts([Q])[0]
print(f"\nquery vector len={len(qv)}")
sem = repo.search_similar(qv, top_k=10)
print(f"semantic hits={len(sem)}")
for h in sem:
    print(f"  score={h.semantic_score} title={h.document_title!r} content={h.content[:120]!r}")

# Stage 3: keyword lane alone
kw = repo.search_keyword(Q, top_k=10)
print(f"\nkeyword hits={len(kw)}")
for h in kw:
    print(f"  kw={h.keyword_score} title={h.document_title!r} content={h.content[:120]!r}")

# Stage 4: full service
rs = RetrievalService(repository=repo, embedding_provider=emb)
hits = rs.search(Q, top_k=5)
ev = _filter_by_semantic_floor(_evidence_documents(hits), settings.min_semantic_score)
print(f"\nfused hits={len(hits)} after floor={len(ev)}")
for h in hits:
    print(f"  sem={h.semantic_score} fused={h.fusion_score} title={h.document_title!r}")
