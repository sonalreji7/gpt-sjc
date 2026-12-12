"""Run the official-site crawl (admin/operator tool, not a web route).

Reads CRAWL_* settings from apps/api/.env. Refuses to run when no allowed
hosts are configured (safe default — set the college's verified official
domain only after confirming it with the institution).

Crawled PDFs land as `pending` through the normal ingestion pipeline;
approve them in the admin dashboard before students can see them.

Usage (from repo root, keyed env in apps/api/.env):
    .venv/bin/python scripts/run_crawl.py [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="fetch + traverse only; do not ingest PDFs",
    )
    args = ap.parse_args()

    os.chdir(REPO_ROOT / "apps" / "api")  # Settings env_file=".env" is cwd-relative
    from app.core.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()

    hosts = [h.strip().lower() for h in settings.crawl_allowed_hosts.split(",") if h.strip()]
    if not hosts:
        print(
            "ERROR: CRAWL_ALLOWED_HOSTS is empty — crawler disabled by design.\n"
            "Set it to the college's verified official domain(s) in apps/api/.env\n"
            "(confirm the domain with the institution first; never guess).",
            file=sys.stderr,
        )
        return 2
    seeds = [s.strip() for s in settings.crawl_seeds.split(",") if s.strip()]
    if not seeds:
        seeds = [f"https://{hosts[0]}/"]
    prefixes = tuple(
        p.strip() for p in settings.crawl_path_prefixes.split(",") if p.strip()
    ) or ("/",)

    print(f"Allowlist hosts: {hosts}")
    print(f"Seeds: {seeds}")
    print(f"Path prefixes: {prefixes}")
    print(f"max_pages={settings.crawl_max_pages} max_depth={settings.crawl_max_depth} "
          f"delay={settings.crawl_delay_seconds}s dry_run={args.dry_run}")

    from ingestion.crawler.allowlist import CrawlPolicy
    from ingestion.crawler.fetcher import Fetcher
    from ingestion.crawler.robots import RobotsCache
    from ingestion.workers.pipeline import CrawlConfig, run_crawl

    policy = CrawlPolicy(
        allowed_hosts=frozenset(hosts),
        allowed_path_prefixes=prefixes,
        allow_subdomains=False,
    )
    fetcher = Fetcher(
        policy,
        timeout=settings.crawl_timeout_seconds,
        retries=settings.crawl_retries,
    )
    robots = RobotsCache(
        fetch_text=_http_get_text,
        user_agent="GPT-SJC-Crawler/0.1 (+student helpdesk prototype; respects robots.txt)",
        strict=True,
    )

    ingest_pdf = None
    ingest_html = None
    job_sink = None
    if not args.dry_run:
        from app.db.models import IngestionJob, JobStatus, JobType, SourceType
        from app.db.repositories import build_repository
        from app.services.ingestion import IngestionService
        from app.services.storage import build_storage

        from ingestion.embeddings.provider import build_embedding_provider

        repo = build_repository(settings)
        service = IngestionService(
            settings=settings,
            repository=repo,
            storage=build_storage(settings),
            embedding_provider=build_embedding_provider(settings),
        )

        def ingest_pdf(*, data: bytes, filename: str, title: str, source_url: str | None):
            return service.ingest_pdf(
                data=data,
                filename=filename,
                title=title,
                source_type=SourceType.CRAWL,
                source_url=source_url,
            )

        def ingest_html(*, data: bytes, url: str):
            return service.ingest_html(data=data, url=url)

        def job_sink(result) -> str | None:
            """Persist crawl history (§12): one ingestion_jobs row per run."""
            status = (
                JobStatus.FAILED
                if result.failed and not (
                    result.pdfs_ingested or result.html_ingested or result.pages_visited
                )
                else JobStatus.SUCCEEDED
            )
            job = repo.create_job(
                IngestionJob(
                    job_type=JobType.CRAWL,
                    status=status,
                    details={
                        "seeds": result.seeds,
                        "pages_visited": result.pages_visited,
                        "pdfs_ingested": result.pdfs_ingested,
                        "html_ingested": result.html_ingested,
                        "unchanged": result.unchanged,
                        "blocked_by_robots": result.blocked_by_robots,
                        "sitemap_urls_discovered": result.sitemap_urls_discovered,
                        "error_kinds": result.error_kinds,
                        "errors": result.errors[:50],
                        "ingested_document_ids": result.ingested_document_ids,
                    },
                    error_message="; ".join(result.errors[:3]) or None,
                )
            )
            return str(job.id)

    result = run_crawl(
        seeds=seeds,
        policy=policy,
        fetcher=fetcher,
        robots=robots,
        ingest_pdf=ingest_pdf,
        ingest_html=ingest_html,
        config=CrawlConfig(
            max_pages=settings.crawl_max_pages,
            max_depth=settings.crawl_max_depth,
            delay_seconds=settings.crawl_delay_seconds,
            use_sitemap=settings.crawl_use_sitemap,
            ingest_html_pages=settings.crawl_ingest_html,
        ),
        job_sink=job_sink,
        fetch_text=_http_get_text,
    )
    print(json.dumps(result.__dict__, indent=2, default=str))
    ingested_total = result.pdfs_ingested + result.html_ingested
    if not args.dry_run and ingested_total:
        print(f"\n{ingested_total} document(s) ingested as PENDING "
              f"({result.pdfs_ingested} PDF, {result.html_ingested} HTML; "
              f"{result.unchanged} unchanged) — review and approve them in "
              "the admin dashboard (/admin).")
    return 0


def _http_get_text(url: str) -> str | None:
    import httpx

    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.get(
                url,
                headers={"User-Agent": "GPT-SJC-Crawler/0.1 (+student helpdesk prototype; respects robots.txt)"},
            )
            if response.status_code >= 400:
                return None
            return response.text
    except Exception:  # noqa: BLE001 - robots fetch failure handled by strict mode
        return None


if __name__ == "__main__":
    raise SystemExit(main())
