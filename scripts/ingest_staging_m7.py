#!/usr/bin/env python3
"""M7 staging corpus ingestion CLI (operator tool, local only).

Defaults to a **dry-run**: loads the verified M5 artifacts, maps them,
diffs against the target's current state, and writes a JSON manifest —
no database writes.

Execution requires ALL of:
- ``--execute`` flag, and
- a target env file (default ``apps/api/.env.staging``, git-ignored)
  whose ``SUPABASE_URL`` names the target project **and** whose
  service-role key's JWT ``ref`` claim matches that project.

The production-sensitive project ref is hard-denied in
``ingestion.staging.adapter`` unless ``--production`` is passed
explicitly. That flag is the documented opt-in for ingesting straight
into the live project (``fwxgbkwwzplslopdotpq``) — used because no
third Supabase project is available; every other validation check
(``APP_ENV=local``, URL/key pairing, genuine service-role key) still
applies. There is no implicit inference: the flag must be requested.

Configuration is resolved once (``resolve_staging_config``) and shared
by dry-run and execute. Shell variables that conflict with the
selected env file abort the run.

Usage:
  .venv/bin/python scripts/ingest_staging_m7.py                 # dry-run vs fake (empty)
  .venv/bin/python scripts/ingest_staging_m7.py --staging-env apps/api/.env.staging
  .venv/bin/python scripts/ingest_staging_m7.py --execute --staging-env apps/api/.env.staging
  .venv/bin/python scripts/ingest_staging_m7.py --production --execute \\
      --staging-env apps/api/.env.production
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "apps" / "api"))

from ingestion.staging.adapter import (  # noqa: E402
    FakeStagingAdapter,
    StagingTargetError,
    SupabaseStagingAdapter,
    resolve_staging_config,
)
from ingestion.staging.loader import (  # noqa: E402
    ArtifactIntegrityError,
    load_corpus,
    run_loader,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--staging-dir",
        default=str(REPO / "corpus-staging"),
        help="Directory holding the four M5 artifacts (default: corpus-staging/)",
    )
    parser.add_argument(
        "--staging-env",
        default=str(REPO / "apps" / "api" / ".env.staging"),
        help=(
            "Target env file with SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY "
            "(default: apps/api/.env.staging)"
        ),
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Perform insert-only writes. Without this flag the run is a dry-run.",
    )
    parser.add_argument(
        "--production",
        action="store_true",
        help=(
            "Ingest directly into the production project (fwxgbkwwzplslopdotpq). "
            "Explicit opt-in: the production-sensitive guard is bypassed, but "
            "every other validation check still applies."
        ),
    )
    parser.add_argument(
        "--manifest-out",
        default=str(REPO / "corpus-staging" / "m7_ingestion_manifest.json"),
        help="Where to write the JSON ingestion manifest",
    )
    parser.add_argument(
        "--no-verify-checksums",
        action="store_true",
        help="Skip pinned SHA-256 verification (tests/fixtures only)",
    )
    args = parser.parse_args(argv)

    try:
        inputs = load_corpus(
            Path(args.staging_dir), verify_checksums=not args.no_verify_checksums
        )
    except ArtifactIntegrityError as exc:
        print(f"ABORT (integrity): {exc}", file=sys.stderr)
        return 2

    env_path = Path(args.staging_env)
    # One resolution path for dry-run AND execute: the exact same
    # validated config (or the in-memory fake) either way.
    if args.execute and not env_path.is_file():
        print(
            f"ABORT: --execute requires a target env file at {env_path} "
            "(copy .env.staging.example and fill in the target's credentials).",
            file=sys.stderr,
        )
        return 2

    if env_path.is_file():
        try:
            config = resolve_staging_config(str(env_path))
            adapter = SupabaseStagingAdapter.from_config(
                config, allow_production=args.production
            )
        except StagingTargetError as exc:
            print(f"ABORT (staging target): {exc}", file=sys.stderr)
            return 2
        verb = "execute" if args.execute else "dry-run vs"
        target = "PRODUCTION" if args.production else "staging"
        mode = f"{verb} {target} project ({adapter.project_ref[:8]}…)"
    else:
        adapter = FakeStagingAdapter()
        mode = "dry-run vs empty in-memory fake (no target env configured)"

    print(f"Mode: {mode}")
    manifest = run_loader(inputs, adapter, execute=args.execute)
    out = Path(args.manifest_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest.to_dict(), indent=2), "utf-8")
    print(
        f"documents: total={manifest.documents_total} "
        f"insert={manifest.documents_inserted} existing={manifest.documents_existing} "
        f"quarantined={manifest.documents_quarantined}"
    )
    print(
        f"chunks: total={manifest.chunks_total} "
        f"insert={manifest.chunks_inserted} existing={manifest.chunks_existing} "
        f"skipped={manifest.chunks_skipped} failed={manifest.failed}"
    )
    print(
        f"eligible (must be 0/0): documents={manifest.eligible_documents} "
        f"chunks={manifest.eligible_chunks}"
    )
    if manifest.conflicts:
        print(f"conflicts: {len(manifest.conflicts)} (see manifest)")
    print(f"manifest → {out}")
    return 1 if manifest.failed or manifest.conflicts else 0


if __name__ == "__main__":
    raise SystemExit(main())
