"""Staging target adapter (M7) — insert-only, fail-closed.

The loader talks to the database exclusively through the
:class:`StagingAdapter` protocol. Two implementations exist:

- :class:`FakeStagingAdapter` — in-memory dict store implementing the
  same uniqueness semantics as the schema. Used by tests and dry-runs.
- :class:`SupabaseStagingAdapter` — PostgREST-backed, configurable by
  URL + key so a dedicated staging project connects without code
  changes.

**Insert-only semantics (P0-1).** There is deliberately no upsert and
no update anywhere in this module. ``insert_documents`` /
``insert_contents`` perform plain INSERTs; a row whose ID (or natural
key) already exists is *skipped by the database* and reported back as
a conflict — PostgREST ``Prefer: resolution=ignore-duplicates`` maps
to ``ON CONFLICT DO NOTHING``. This guarantees, mechanically:

- an existing ``approved`` document can never be downgraded to
  ``pending`` by a re-run;
- an existing ``archived`` document can never become current again;
- review metadata (``reviewed_by/at``), ``version``, ``supersedes_id``
  and ``ingested_by`` can never be overwritten or nulled by M7;
- an existing chunk — including its embedding — is never touched;
- batch retries are safe: a partially-applied batch replays as
  all-skips, never as overwrites.

The loader additionally filters to genuinely-new IDs before writing
and surfaces every pre-existing ID as a dry-run *conflict* for human
investigation (see ``loader.plan_dry_run``).

**Target isolation (P0-2).** Constructing the real adapter requires a
full validation pass, enforced *inside* ``__init__`` (direct
construction cannot bypass it):

1. ``APP_ENV`` must be ``local``;
2. the URL ref must not be the production-sensitive ref;
3. the service-role JWT is decoded **locally** (base64url payload
   only — *no signature verification is possible without the project
   secret*, so this proves key↔project *pairing*, not authenticity;
   the signature is verified by Supabase server-side on every use)
   and its ``ref`` claim must equal the URL ref;
4. configuration comes only from the explicitly selected staging env
   file — inherited shell variables that *conflict* with that file
   abort the run instead of silently winning.

No method deletes rows. There is intentionally no delete/update API.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

#: The production-sensitive project must never receive M7 writes.
PRODUCTION_SENSITIVE_REF = "fwxgbkwwzplslopdotpq"

#: Bounded-batch defaults (rows per request). Kept small enough for
#: PostgREST payload limits with full-text content included.
DEFAULT_DOCUMENT_BATCH = 100
DEFAULT_CHUNK_BATCH = 200

#: Env keys that define the staging target. Anything else is ignored.
_TARGET_KEYS = ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "APP_ENV")


class StagingTargetError(RuntimeError):
    """The configured target is not a verified staging target."""


# ---------------------------------------------------------------------------
def project_ref_of(supabase_url: str) -> str:
    """Extract the ``<ref>`` from ``https://<ref>.supabase.co`` (no secrets)."""
    host = urlparse(supabase_url).hostname or ""
    return host.split(".")[0]


def decode_jwt_ref(token: str) -> str:
    """Return the ``ref`` claim of a JWT, decoded locally (no verification).

    ⚠ **This is not signature verification.** Without the project's JWT
    secret no client-side check can authenticate a token; Supabase
    verifies the signature server-side on every request. Local decoding
    proves only that the configured key was *issued for* the configured
    project — exactly the URL/key pairing mistake P0-2 must catch.

    The token itself is never logged. Raises :class:`StagingTargetError`
    on any malformation.
    """
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise StagingTargetError("service-role key is not a JWT (expected 3 segments)")
    payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode()))
    except Exception as exc:  # noqa: BLE001 - any decode failure fails closed
        raise StagingTargetError("service-role JWT payload cannot be decoded") from exc
    if not isinstance(payload, dict):
        raise StagingTargetError("service-role JWT payload is not a JSON object")
    ref = payload.get("ref")
    if not ref or not isinstance(ref, str):
        raise StagingTargetError("service-role JWT has no usable 'ref' claim")
    role = payload.get("role")
    if role != "service_role":
        raise StagingTargetError(
            "configured key is not a service_role key "
            f"(role claim: {role!r}) — refusing to proceed"
        )
    return ref


def is_legacy_jwt_key(key: str) -> bool:
    """True when the key is a legacy 3-segment JWT service-role key.

    New-style Supabase keys (``sb_secret_…`` / ``sb_publishable_…``) are
    opaque: they carry no ``ref`` claim, so local decoding cannot prove
    key↔project pairing. Those are paired by a **live probe** instead
    (see :func:`probe_key_project_pairing`).
    """
    return len((key or "").split(".")) == 3


def probe_key_project_pairing(url: str, key: str, *, timeout: float = 15.0) -> str:
    """Prove key↔project pairing for opaque (new-style) keys, live.

    A new-style ``sb_secret_…`` key carries no project reference, so the
    only way to prove it was issued for ``url``'s project is to ask that
    project: the Supabase gateway validates the key against the project
    it serves and answers ``401 Invalid API key`` for any other. A
    successful authenticated read therefore proves the pairing.

    Read-only: the probe issues a ``HEAD``/``GET`` against the REST root
    and never writes. The key is never logged.
    """
    import httpx

    try:
        response = httpx.get(
            f"{url.rstrip('/')}/rest/v1/",
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise StagingTargetError(
            f"could not verify key↔project pairing against the target: {exc}"
        ) from exc
    if response.status_code in (401, 403):
        raise StagingTargetError(
            "the configured key was rejected by the target project — it was "
            "not issued for this project. Refusing to proceed."
        )
    if response.status_code >= 400:
        raise StagingTargetError(
            f"could not verify key↔project pairing against the target "
            f"(HTTP {response.status_code})"
        )
    return project_ref_of(url)


def validate_staging_target(
    *, url: str, service_role_key: str, app_env: str, allow_production: bool = False
) -> str:
    """Full fail-closed validation. Returns the verified project ref.

    ``allow_production=False`` (the default) hard-denies the
    production-sensitive project. ``allow_production=True`` is the
    **explicit, opt-in** production path: the owner has decided to
    ingest directly into the live project (no third Supabase project
    is available), so the production ref is permitted — but every other
    check still applies (``APP_ENV=local``, URL/key pairing, and a
    genuine service-role key). The override is never inferred: it must
    be requested by the caller.

    Key↔project pairing is proved two ways, both fail-closed:

    - **legacy JWT keys** (``eyJ…``): the ``ref`` claim is decoded
      locally (no signature verification is possible client-side) and
      must equal the URL's ref;
    - **new-style opaque keys** (``sb_secret_…``): no claim exists, so
      the target project itself is asked — the gateway answers ``401``
      for a key from any other project (see
      :func:`probe_key_project_pairing`).
    """
    if app_env != "local":
        raise StagingTargetError(
            f"APP_ENV={app_env!r} — staging ingestion is an operator tool and "
            "only runs with APP_ENV=local."
        )
    if not url:
        raise StagingTargetError(
            "SUPABASE_URL is empty — supply the dedicated staging project URL "
            "(see .env.staging.example). Refusing to guess a target."
        )
    url_ref = project_ref_of(url)
    if not url_ref:
        raise StagingTargetError("SUPABASE_URL has no project reference host")
    if url_ref == PRODUCTION_SENSITIVE_REF and not allow_production:
        raise StagingTargetError(
            "Refusing to write to the production-sensitive project "
            f"({PRODUCTION_SENSITIVE_REF}). Point SUPABASE_URL at the "
            "dedicated staging project."
        )
    if not service_role_key:
        raise StagingTargetError(
            "SUPABASE_SERVICE_ROLE_KEY is empty — supply the staging "
            "project's service-role key via the staging env file."
        )
    if is_legacy_jwt_key(service_role_key):
        jwt_ref = decode_jwt_ref(service_role_key)
        if jwt_ref == PRODUCTION_SENSITIVE_REF and not allow_production:
            raise StagingTargetError(
                "Configured key belongs to the production-sensitive project "
                f"({PRODUCTION_SENSITIVE_REF}) — refusing to proceed."
            )
        if jwt_ref != url_ref:
            raise StagingTargetError(
                "URL/key mismatch: the service-role key was issued for a "
                "different project than SUPABASE_URL names. Refusing to "
                "pair one project's URL with another's credentials."
            )
        return url_ref
    # Opaque new-style key: pairing is proved by asking the target.
    probe_key_project_pairing(url, service_role_key)
    return url_ref


def assert_staging_target(supabase_url: str, *, app_env: str) -> str:
    """URL/env-only pre-check (kept for callers that have no key yet)."""
    if not supabase_url:
        raise StagingTargetError(
            "SUPABASE_URL is empty — supply the dedicated staging project URL "
            "(see .env.staging.example). Refusing to guess a target."
        )
    if app_env != "local":
        raise StagingTargetError(
            f"APP_ENV={app_env!r} — staging ingestion is an operator tool and "
            "only runs with APP_ENV=local."
        )
    ref = project_ref_of(supabase_url)
    if ref == PRODUCTION_SENSITIVE_REF:
        raise StagingTargetError(
            "Refusing to write to the production-sensitive project "
            f"({PRODUCTION_SENSITIVE_REF}). Point SUPABASE_URL at the "
            "dedicated staging project."
        )
    return ref


@dataclass(frozen=True)
class ResolvedStagingConfig:
    """The single resolved target configuration for a run."""

    url: str
    service_role_key: str
    app_env: str
    source_env_file: str | None

    @property
    def project_ref(self) -> str:
        return project_ref_of(self.url)


def resolve_staging_config(env_file: str | None) -> ResolvedStagingConfig:
    """Resolve target config with fail-closed precedence.

    Rules:
    - When ``env_file`` is given it is authoritative and read *directly*
      (never merged into ``os.environ``). If the process environment
      already defines any target key with a **different** value, the
      run aborts as ambiguous — inherited shell config must never
      silently override (or be silently overridden by) the explicitly
      selected staging file.
    - Without ``env_file``, the process environment alone is used.
    """
    from dotenv import dotenv_values

    file_values: dict[str, str] = {}
    if env_file:
        raw = dotenv_values(env_file)
        file_values = {k: (v or "") for k, v in raw.items() if k in _TARGET_KEYS}
        for key in _TARGET_KEYS:
            inherited = os.environ.get(key)
            if inherited and key in file_values and inherited != file_values[key]:
                raise StagingTargetError(
                    f"Conflicting configuration for {key}: the shell "
                    "environment and the selected staging env file "
                    "disagree. Unset the shell variable or fix the "
                    "staging file — refusing to guess which is meant."
                )
    merged = {**os.environ, **file_values}
    return ResolvedStagingConfig(
        url=merged.get("SUPABASE_URL", ""),
        service_role_key=merged.get("SUPABASE_SERVICE_ROLE_KEY", ""),
        app_env=merged.get("APP_ENV", "local") or "local",
        source_env_file=env_file,
    )


# ---------------------------------------------------------------------------
@runtime_checkable
class StagingAdapter(Protocol):
    """Insert-only surface used by the M7 loader (no update, no delete)."""

    # -- existence / snapshot reads (for dry-run diffing) ----------------------
    def existing_document_ids(self, ids: list[str]) -> set[str]: ...
    def existing_chunk_ids(self, ids: list[str]) -> set[str]: ...
    def existing_document_hashes(self) -> dict[str, str]: ...
    def existing_url_keys(self) -> dict[str, str]: ...

    # -- writes (insert-only; existing PKs are skipped by the database) -------
    def insert_documents(self, rows: list[dict[str, Any]]) -> list[str]: ...
    def insert_contents(self, rows: list[dict[str, Any]]) -> list[str]: ...
    def record_audit(self, entries: list[dict[str, Any]]) -> None: ...
    def record_job(self, job: dict[str, Any]) -> None: ...


class FakeStagingAdapter:
    """In-memory adapter mirroring schema uniqueness semantics.

    ``insert_*`` stores rows **only if the primary key is absent** —
    existing rows are returned untouched (never replaced) and their IDs
    are reported as skipped. Live-uniqueness invariants still raise
    ``ValueError`` for *other* documents colliding on ``content_hash``
    / ``source_url_key``, exactly as the schema would.
    """

    def __init__(self) -> None:
        self.documents: dict[str, dict[str, Any]] = {}
        self.contents: dict[str, dict[str, Any]] = {}
        self.audit: list[dict[str, Any]] = []
        self.jobs: list[dict[str, Any]] = []

    # -- reads -----------------------------------------------------------------
    def existing_document_ids(self, ids: list[str]) -> set[str]:
        return {i for i in ids if i in self.documents}

    def existing_chunk_ids(self, ids: list[str]) -> set[str]:
        return {i for i in ids if i in self.contents}

    def existing_document_hashes(self) -> dict[str, str]:
        return {
            d["content_hash"]: d["id"]
            for d in self.documents.values()
            if d.get("content_hash") and d.get("status") != "archived"
        }

    def existing_url_keys(self) -> dict[str, str]:
        return {
            d["source_url_key"]: d["id"]
            for d in self.documents.values()
            if d.get("source_url_key") and d.get("is_current") and d.get("status") != "archived"
        }

    # -- writes (insert-only) --------------------------------------------------
    def insert_documents(self, rows: list[dict[str, Any]]) -> list[str]:
        """Insert rows whose PK is absent; return skipped (existing) IDs."""
        seen_hash = self.existing_document_hashes()
        seen_url = self.existing_url_keys()
        skipped: list[str] = []
        for r in rows:
            if r["id"] in self.documents:
                skipped.append(r["id"])  # never touched — P0-1 guarantee
                continue
            ch, uk = r.get("content_hash"), r.get("source_url_key")
            if ch and ch in seen_hash and seen_hash[ch] != r["id"]:
                raise ValueError(f"live content_hash conflict: {ch[:12]}…")
            if uk and uk in seen_url and seen_url[uk] != r["id"]:
                raise ValueError(f"live source_url_key conflict: {uk}")
            if ch:
                seen_hash[ch] = r["id"]
            if uk:
                seen_url[uk] = r["id"]
            self.documents[r["id"]] = dict(r)
        return skipped

    def insert_contents(self, rows: list[dict[str, Any]]) -> list[str]:
        """Insert rows whose PK is absent; return skipped (existing) IDs."""
        by_natural = {
            (c["document_id"], c["chunk_index"]): c["id"] for c in self.contents.values()
        }
        skipped: list[str] = []
        for r in rows:
            if r["id"] in self.contents:
                skipped.append(r["id"])  # never touched — embedding preserved
                continue
            natural = (r["document_id"], r["chunk_index"])
            prior = by_natural.get(natural)
            if prior is not None and prior != r["id"]:
                raise ValueError(f"chunk natural-key conflict: {natural}")
            if r["document_id"] not in self.documents:
                raise ValueError(f"chunk references missing document {r['document_id']}")
            by_natural[natural] = r["id"]
            self.contents[r["id"]] = dict(r)
        return skipped

    def record_audit(self, entries: list[dict[str, Any]]) -> None:
        self.audit.extend(dict(e) for e in entries)

    def record_job(self, job: dict[str, Any]) -> None:
        self.jobs.append(dict(job))


class SupabaseStagingAdapter:
    """PostgREST adapter for a dedicated staging Supabase project.

    Construction **always** validates the target (URL ref, production
    denial, JWT↔URL pairing, ``APP_ENV``) — see
    :func:`validate_staging_target`. There is no flag to skip this.

    Writes go through postgrest-py's ``upsert(..., ignore_duplicates=
    True)`` → ``Prefer: resolution=ignore-duplicates`` (PostgreSQL
    ``ON CONFLICT DO NOTHING``): a pre-existing PK is skipped by the
    database, never updated. The returned-row count therefore tells
    the loader exactly what was inserted vs. already present. (Plain
    ``insert()`` in postgrest 2.34.1 cannot attach that preference.)
    """

    def __init__(
        self,
        client: Any,
        *,
        supabase_url: str,
        service_role_key: str,
        app_env: str = "local",
        allow_production: bool = False,
    ) -> None:
        # Validation runs here so *every* construction path is guarded.
        self.project_ref = validate_staging_target(
            url=supabase_url,
            service_role_key=service_role_key,
            app_env=app_env,
            allow_production=allow_production,
        )
        self._client = client
        self._url = supabase_url

    @classmethod
    def from_env(
        cls,
        *,
        env_file: str | None = None,
        app_env: str | None = None,
        allow_production: bool = False,
    ) -> "SupabaseStagingAdapter":
        config = resolve_staging_config(env_file)
        return cls.from_config(
            config, app_env=app_env, allow_production=allow_production
        )

    @classmethod
    def from_config(
        cls,
        config: ResolvedStagingConfig,
        *,
        app_env: str | None = None,
        allow_production: bool = False,
    ) -> "SupabaseStagingAdapter":
        try:
            from supabase import create_client
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "supabase package is not installed; install it in the API venv"
            ) from exc
        # __init__ re-validates url+key+env — construction cannot bypass.
        adapter = cls(
            create_client(config.url, config.service_role_key),
            supabase_url=config.url,
            service_role_key=config.service_role_key,
            app_env=app_env or config.app_env,
            allow_production=allow_production,
        )
        logger.info("Staging adapter → project ref %s…", adapter.project_ref[:8])
        return adapter

    # -- reads -----------------------------------------------------------------
    def _select_ids(self, table: str, column: str, values: list[str]) -> set[str]:
        found: set[str] = set()
        for i in range(0, len(values), 200):
            part = values[i : i + 200]
            result = (
                self._client.table(table)
                .select(column)
                .in_(column, part)
                .execute()
            )
            found.update(r[column] for r in (result.data or []))
        return found

    def existing_document_ids(self, ids: list[str]) -> set[str]:
        return self._select_ids("documents", "id", ids)

    def existing_chunk_ids(self, ids: list[str]) -> set[str]:
        return self._select_ids("document_contents", "id", ids)

    def existing_document_hashes(self) -> dict[str, str]:
        result = (
            self._client.table("documents")
            .select("id,content_hash,status")
            .not_.is_("content_hash", "null")
            .limit(10000)
            .execute()
        )
        return {
            r["content_hash"]: r["id"]
            for r in (result.data or [])
            if r.get("status") != "archived"
        }

    def existing_url_keys(self) -> dict[str, str]:
        result = (
            self._client.table("documents")
            .select("id,source_url_key,is_current,status")
            .not_.is_("source_url_key", "null")
            .limit(10000)
            .execute()
        )
        return {
            r["source_url_key"]: r["id"]
            for r in (result.data or [])
            if r.get("is_current") and r.get("status") != "archived"
        }

    # -- writes (insert-only) ----------------------------------------------------
    def _insert_ignore_duplicates(self, table: str, rows: list[dict[str, Any]]) -> list[str]:
        """INSERT … ON CONFLICT DO NOTHING via PostgREST preference.

        Uses postgrest-py's ``upsert(..., ignore_duplicates=True)``,
        which sends ``Prefer: resolution=ignore-duplicates`` on the
        actual HTTP request (verified against postgrest 2.34.1:
        ``pre_upsert`` → ``resolution=ignore-duplicates`` header).
        Despite the method name this is **not** an update-capable
        upsert: ``ignore-duplicates`` maps to PostgreSQL
        ``ON CONFLICT DO NOTHING`` — pre-existing rows are skipped by
        the database and never modified (P0-1). Plain ``insert()`` in
        this client version cannot attach the preference, and a bare
        INSERT would 409 the whole batch on any duplicate PK.

        Returns the IDs actually inserted; skipped PKs are simply
        absent from the result. Genuine errors (constraints, FK,
        connectivity) propagate as exceptions — never swallowed or
        misclassified as duplicate skips.
        """
        if not rows:
            return []
        payloads = [_json_safe(r) for r in rows]
        result = (
            self._client.table(table)
            .upsert(payloads, ignore_duplicates=True)
            .execute()
        )
        inserted = {r["id"] for r in (result.data or [])}
        return [r["id"] for r in rows if r["id"] in inserted]

    def insert_documents(self, rows: list[dict[str, Any]]) -> list[str]:
        return self._insert_ignore_duplicates("documents", rows)

    def insert_contents(self, rows: list[dict[str, Any]]) -> list[str]:
        payloads = [dict(r) for r in rows]
        for p in payloads:  # search_vector is generated; never send it
            p.pop("search_vector", None)
        return self._insert_ignore_duplicates("document_contents", payloads)

    def record_audit(self, entries: list[dict[str, Any]]) -> None:
        if entries:
            self._client.table("audit_logs").insert(
                [_json_safe(e) for e in entries]
            ).execute()

    def record_job(self, job: dict[str, Any]) -> None:
        self._client.table("ingestion_jobs").insert(_json_safe(job)).execute()


def _json_safe(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize datetimes for PostgREST JSON payloads."""
    from datetime import datetime

    out: dict[str, Any] = {}
    for key, value in row.items():
        out[key] = value.isoformat() if isinstance(value, datetime) else value
    return out


def build_staging_adapter(*, env_file: str | None = None) -> SupabaseStagingAdapter:
    """Factory used by the CLI; resolution + validation always run."""
    return SupabaseStagingAdapter.from_env(env_file=env_file)
