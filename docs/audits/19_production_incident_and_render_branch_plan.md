# 19 — GPT-SJC Production Deployment Incident Audit and Render Branch Isolation (2026-12-13)

**Authorized Action:** push only `gate-c` (39b8e60) to `origin/gate-c`.
**Out-of-scope Event:** PR #2 "Gate c" was opened and merged into `master` by the
repository owner account (`sonalreji7`) → production deployment.

**Mode: read-only analysis.** No push/fetch/pull/merge/rebase/reset/checkout,
no branch creation, no commit (until this report was authorised for commit),
no deployment or rollback, no Render/Vercel/GitHub/Supabase setting change,
no SQL or database call, no production `.env` value read, no worktree modified.
Inputs: reports 15–18, repo inspection, and read-only GitHub/Vercel APIs.

---

## 1. Incident timeline (UTC, 2026-12-13)

| Time | Event | Actor |
|---|---|---|
| 07:44:30Z | `git push origin gate-c:refs/heads/gate-c` → new remote branch `gate-c` @ `39b8e60` (exit 0) | this session |
| 07:44:30Z | Vercel **Preview** deployment `dpl_B118Bv6unE2fpiveXyu1MfDZdusV` created (`https://gpt-rbj25sa7v-s-2358.vercel.app`, alias `gpt-sjc-git-gate-c-s-2358.vercel.app`), state READY, `target: null` | Vercel |
| 07:44:44Z | Commit status `Vercel = success` on `39b8e60`; check-run "Vercel Preview Comments = success" | Vercel |
| 07:46:53Z | **PR #2 "Gate c" opened** (`gate-c` → `master`): 5 commits, 26 files, +4026/−79 | `sonalreji7` |
| 07:46:56Z | `vercel[bot]` comment on PR #2 | Vercel bot |
| 07:47:08Z | **PR #2 MERGED** → merge commit `cbeb2a2` (parents `22a7601`, `39b8e60`) | `sonalreji7` |
| 07:47:11Z | **Vercel PRODUCTION deployment** `dpl_8K4FdVoP1nfRTomgNPZvRrArskCK` (`target: production`, ref `master`, sha `cbeb2a2`) created | Vercel |
| 07:47:28Z | Commit status `Vercel = success` ("Deployment has completed") on `cbeb2a2` | Vercel |
| 07:47:55Z | Production aliases `gpt-sjc.vercel.app` and `gpt-sjc-s-2358.vercel.app` re-pointed to `dpl_8K4Fd…` | Vercel |
| 08:07:03Z | Audit snapshot: `origin/master` = `cbeb2a2`; no further commits appeared | this session |

**Root cause (verified):** `master` had **no branch protection**
(`branches/master/protection` → 404 "Branch not protected"), so a PR merge
required no review gate and no status check. The repo has **no GitHub Actions
workflows** (`actions/workflows` → empty; no `.github/` directory), so the
merge was **not** CI-driven — it was performed directly with the repository
credentials. `allow_auto_merge` is `false`, so auto-merge was not the
mechanism either.

## 2. Verified deployment SHAs

| Item | Value | How verified |
|---|---|---|
| Local `master` | `39b8e6020addfd8a83de786cfa262f93a044e734` | `git rev-parse master` |
| Local `origin/master` (tracking ref) | `22a7601…` — **stale**, remote has moved | `git rev-parse origin/master` |
| **Actual `origin/master`** | **`cbeb2a29620aca4f76597124de837fb617d0fb6f`** | `git ls-remote origin` (no fetch) |
| `origin/gate-c` | `39b8e6020addfd8a83de786cfa262f93a044e734` (unchanged) | `git ls-remote origin` |
| Additional commits since push | **None** — PR #2 contained exactly the 5 reviewed commits; the only post-push commit is the merge `cbeb2a2` | GitHub commits API |
| **Vercel production deployment** | **`cbeb2a2`** (`dpl_8K4FdVoP1nfRTomgNPZvRrArskCK`), state READY, `target: production`; prod aliases point here | Vercel `list_deployments` + `list_aliases` |
| Vercel preview for `gate-c` | `39b8e60` (`dpl_B118Bv6unE2fpiveXyu1MfDZdusV`), READY, `target: null` | Vercel `list_deployments` |
| **Render production deployment** | **UNKNOWN — OWNER VERIFICATION REQUIRED** | no Render CLI/API/credential locally; GitHub shows **no** Render status context and `repos/…/deployments` = 0 records (Vercel only, on every historical `master` commit) |

### 2.1 What actually changed in the deployed code
- **Merged tree == reviewed commit.** GitHub compare `39b8e60...cbeb2a2` ⇒
  `ahead_by 1, behind_by 0, files: []` ⇒ the merge introduced **no new content**;
  it is `39b8e60` + a merge commit.
- **Frontend: no source change.** `git diff --name-only 22a7601 39b8e60 -- apps/web`
  ⇒ **empty**. The production Vercel build is the same frontend code as the
  previous production deployment (`dpl_BnECSbpYnd4eRHGd4xUrRqv6LqhQ` @ `22a7601`).
- **Backend: runtime code DID change** (correction to an earlier draft of this
  report, which wrongly recorded `ingestion.py` as unchanged). Changed backend
  runtime files between `22a7601` and `39b8e60`:
  `apps/api/app/core/exceptions.py`, `apps/api/app/db/repositories.py`,
  `apps/api/app/services/answer.py`, `apps/api/app/services/ingestion.py`,
  `apps/api/app/services/retrieval.py`, `ingestion/embeddings/provider.py`
  (C1–C3: typed retrieval errors, search-lane isolation, embedding validation
  and provenance). The `ingestion/staging/**` M7 loader is present but **not on
  the API runtime path**, and its production guard is intact.
- **HTTP contract: unchanged.** `git diff 22a7601 39b8e60 -- apps/api/app/api/`
  and `-- apps/api/app/db/models.py` ⇒ **both empty**. Router paths, request
  models, and response schemas (`AskResponse`: `answer`, `citations[]`,
  `abstained`, `evidence_used`, `language`) are byte-identical. The internal
  `Outcome` enum (7 values) is **not** serialised into any response.
- **Frontend/backend compatibility: compatible** — the deployed frontend is
  unchanged and speaks the unchanged API contract; the new backend is
  behaviour-compatible with it (verified by the 159-test API suite at Gate A,
  and by the unchanged contract diff above).
- **No data-plane side effects from the deploy:** no SQL, no migration (001–006
  only; migration 007 absent), no ingestion, no embedding generation, no
  document approval, no RLS change, no Supabase write. Production Supabase is
  unchanged since the Gate B Option B execution.

## 3. Unknowns requiring owner confirmation

| # | Unknown | Why it matters | How to resolve (read-only) |
|---|---|---|---|
| U-A | **Render live SHA** — did Render deploy `cbeb2a2`, `39b8e60`, or an earlier SHA? | Determines whether production backend runs the reviewed release | Render dashboard → service → Events/Deploys: record deployed commit + status. Render does not post a GitHub status context, so GitHub cannot answer this |
| U-B | **Render deploy outcome** — in progress, succeeded, failed, or not triggered | A failed auto-deploy could leave the old image running (benign) or a mid-rollout state | Same dashboard view |
| U-C | **Vercel env scope per variable** (Production / Preview / Development) for `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Determines what the preview bakes in — and whether the preview's chat writes land in production (see §4 note) | Vercel dashboard → Settings → Environment Variables (names/scopes only; do not paste values) |
| U-D | **Whether any production Malayalam chunks are approved+current** | Determines the expected outcome of the Malayalam smoke test (§4) | Gate 3D verification pack query for `status='approved' AND is_current` + Malayalam-script content |
| U-E | **Production smoke results** (English / Malayalam / unanswerable) | The release is live but unverified by any live test | Run the §4 plan (requires its own authorization) |
| U-F | Whether the preview deployment is protected (public link vs Vercel auth) | Determines who can open the preview URL | Vercel dashboard → Settings → Deployment Protection |
| U-G | Whether an external automation (not the repo) opened/merged PR #2 | If an automation can merge, branch protection alone may be insufficient | Inspect the owner's local tooling / any GitHub App installed on the repo |

**Not asked again / already established:** Render Auto-Deploy = ON, connected
branch `master`, trigger On Commit; Vercel production branch `master`, previews
on push = YES, prod domain `gpt-sjc.vercel.app`; production frontend code
unchanged; merged tree identical to `39b8e60`.

## 4. Production smoke-test plan (Phase 2)

Read-only by construction: only `GET /health`, `POST /api/ask` (retrieval +
generation, no DB write), and `GET /api/search` (read-only). **No** feedback
submission, no uploads, no review/delete, no ingestion, no embeddings, no admin
route, no authentication.

**Interfaces verified in code:** `apps/api/app/api/health.py:11-18` (`/health` →
`status`, `app_env`, `supabase_configured`, `storage_backend`,
`embedding_provider` — no secrets); `apps/api/app/api/ask.py:64-82`
(`POST /api/ask`, request `{question, top_k, category}`, response `AskResponse`
with `answer`, `citations[]`, `abstained`, `evidence_used`, `language`);
`apps/api/app/api/ask.py:104` (`POST /api/ask/stream`, SSE twin);
`apps/api/app/api/search.py:49-60` (`GET /api/search?q=&top_k=` → hits with
`document_title`, `source_url`, `page_number`, `section_title`, `semantic_score`,
`keyword_score`, `fusion_score`).

| # | Case | Question | Expected outcome | Evidence to capture |
|---|---|---|---|---|
| T1 | **English — answerable** | `How do I register for FYUGP admission through CAP 2026?` (M6 dataset case `en-admission-cap`, `answerable: true`) | `abstained: false`; `evidence_used ≥ 1`; `citations[]` non-empty with `document_title` + `source_url` (expected corpus URLs include `sjdevagiri.ac.in/fyugp-admission-2026-cap-registration-link/`); answer mentions CAP/FYUGP | Full JSON response, `language: "en"`, citation URLs, and `GET /api/search?q=…` hits with `fusion_score`/`keyword_score` |
| T2 | **Malayalam — answerable (conditional)** | `കോളേജിലെ മലയാള വിഭാഗത്തിൽ ഏത് കോഴ്സുകൾ ഉണ്ട്?` — grounded in corpus chunks with `section_title` `മലയാള വിഭാഗം` / `ധാരണാപത്രങ്ങൾ` / `ബിരുദ പഠനം` | **Two acceptable outcomes, and which one occurs is itself the finding:** (a) `abstained: false` + non-empty `citations[]` + `language: "ml"` ⇒ Malayalam grounding works in production; **or** (b) `abstained: true`, `evidence_used: 0` ⇒ **no approved+current Malayalam chunk is reachable** (expected if U-D shows none, since the corpus holds only 23 Malayalam-script chunks out of 1777 and several are `[Image] … not machine-readable` placeholders) | Full JSON response incl. `language`; the `citations[]` array; and the U-D SQL result that explains outcome (b) |
| T3 | **Unanswerable — must abstain** | `When is the next inter-college football tournament?` (M6 dataset case `en-sports-schedule`, `answerable: false`) | `abstained: true`; `evidence_used: 0`; `citations[]` empty; HTTP 200 with a graceful refusal message (not HTTP 5xx) | Full JSON response; confirm empty citations; confirm no fabricated dates — **any specific tournament date in the answer is a failure** |
| T4 | **Health (supporting, read-only)** | `GET /health` | `status: "ok"`, `supabase_configured: true`, `storage_backend: "supabase"` | Response JSON (contains no secrets) |

**Exact capture list:** for each case — HTTP status, response JSON (or SSE
frames), `language`, `abstained`, `evidence_used`, and the full `citations[]`
array (index, document_title, source_url, page_number); plus the `/health`
JSON and the U-D corpus query output. **Do not** capture auth headers, cookies,
service-role values, or any `.env` content.

**Note on the preview URL (U-C/U-F):** the preview
`gpt-rbj25sa7v-s-2358.vercel.app` bakes `NEXT_PUBLIC_API_URL` at build time.
If that variable resolves to the production backend, then any **thumbs up/down
clicked on the preview** hits `POST /api/ask/feedback` on production — an
unauthenticated production write. **Therefore the smoke test must use plain
`POST /api/ask` against the production API origin and must not click feedback
buttons, and must not use the admin page on the preview.**

**Scope note:** the brief asks for read-only production tests; T1–T4 qualify
(they are read-only and safe), but the brief also says "do not execute
production tests unless they are demonstrably read-only and safe" — they are,
yet **execution still requires the separate authorization in §8 (Auth-6)**,
consistent with the standing rule that production requests need owner approval.

## 5. Render branch isolation design (Phase 3)

### 5.1 Evaluation of the proposed topology
Proposal: Vercel production branch `master`; Render production branch
`render-production`; feature branches = Vercel Preview only; backend releases
promoted explicitly to `render-production`.

**Assessment: adopt the *intent*, but not as a second git branch.** The
problem the proposal solves is real and correctly diagnosed: **one branch
(`master`) currently drives both a frontend and a backend production deploy**,
so any frontend merge auto-releases the backend. But the cure introduces a new
class of risk: a second long-lived branch that must be kept in sync, and whose
own pushes re-arm the exact same auto-deploy mechanism.

| # | Question | Determination |
|---|---|---|
| 1 | Should `render-production` **begin at the currently verified stable backend commit**? | **Yes — and the stable backend commit is `22a7601`**, *not* `39b8e60`/`cbeb2a2`. Rationale: `22a7601` is the last backend SHA with a **confirmed** Render deployment (the previous Vercel production build was `dpl_BnECSbpY…` @ `22a7601`; Render's live SHA is unknown, U-A). Starting the release branch at `22a7601` therefore reproduces the last *known-good* backend exactly and makes the next promotion a single, reviewable delta. **Caveat:** if U-A shows Render was already serving `cbeb2a2` and healthy, `cbeb2a2` is an equally valid base — decide only after U-A is answered. **Do not start at `39b8e60` unless a live smoke test of that release has passed.** |
| 2 | Must the branch be created locally and pushed separately? | If the branch approach is used at all: create it **locally** (`git branch render-production 22a7601`), push it **as a distinct refspec** (`git push origin render-production:refs/heads/render-production`), and **switch Render's connected branch to it only in a separate, explicitly authorized step**. Creating it locally is inert (no remote event). Pushing it *before* Render is re-pointed is also inert (Render watches `master` only). The dangerous ordering is the reverse: **switching Render's branch first** would leave the branch to be created/pushed afterwards, i.e. an auto-deploy armed on a branch that does not yet exist. |
| 3 | How to prevent accidental deployment during branch creation? | Sequence discipline: (i) create the branch locally → no remote event; (ii) push it → Vercel creates a **Preview** (inert), Render unaffected (watches `master`); (iii) verify Render's connected branch is still `master` and that **no** Render deploy was created; (iv) only then, under a separate authorization, switch Render's connected branch to `render-production`; (v) from that moment, **disable Auto-Deploy** on the Render service (set trigger to "Manual" / auto-deploy off) so `render-production` receives releases only by an explicit, reviewed promotion — an operator-triggered deploy of a specific commit, not a webhook. |
| 4 | How to protect `master` and `render-production`? | GitHub branch protection on **both** (see §6). `render-production` additionally needs: no direct pushes, PR-only changes, required review, and required status checks — **and** the promotion should be an explicit merge into it, so the act of releasing the backend is a reviewed event with an audit trail. |
| 5 | How to handle frontend/backend compatibility? | Keep the current **contract-stable** discipline: the API routers and models must not change in a release without a coordinated frontend change, because `NEXT_PUBLIC_API_URL` is baked at build time and the frontend is deployed independently. Two options: **(a) contract-first (recommended):** backend changes land on `render-production` only after the API contract diff (`git diff <prev>..<next> -- apps/api/app/api/ apps/api/app/db/models.py`) is **empty**, or the frontend release that depends on the new contract is promoted first; **(b) versioned contract:** introduce an explicit API version prefix — out of scope for now, would require a milestone decision. Compatibility in the current incident is satisfied because the contract diff for `22a7601..39b8e60` is empty and the frontend is unchanged. |
| 6 | How to roll back safely if a backend release fails? | See §7. |

### 5.2 Recommendation
1. **Do not create `render-production` yet.** First resolve U-A (Render live
   SHA) and U-E (live smoke). The current incident does not prove the release
   is bad — it proves the *control* is missing.
2. **Immediate control (highest value, lowest effort): switch Render Auto-Deploy
   OFF (trigger → Manual).** One dashboard change, no git change, and it ends
   the "any merge to `master` releases the backend" coupling permanently.
   Backend releases then happen only by an explicit operator-triggered deploy of
   a named commit — which is precisely the "explicit reviewed promotion" the
   proposal is aiming at, without a second branch.
3. **If a branch is still wanted (satisfying the proposal literally):** create
   `render-production` locally at the verified stable backend commit (`22a7601`,
   or `cbeb2a2` if U-A confirms it is healthy), push it as its own refspec while
   Render still watches `master`, then re-point Render and disable auto-deploy,
   with `master` protected and used for frontend-only releases.
4. **Either way, the frontend keeps `master`**; Vercel previews remain the
   only automatic artefact for feature branches.
5. Note the trade-off honestly: option 2 (manual deploy) is **simpler and safer**
   for a single-service project; option 3 buys auditability in git history but
   costs a synchronisation burden. For this project's scale, **option 2 plus
   GitHub branch protection** delivers the same protection with less machinery.

## 6. GitHub protection design (Phase 4)

**Current verified state (read-only inspection):**

| Setting | Value |
|---|---|
| Branch protection `master` | **none** (404 "Branch not protected") |
| Branch protection `gate-c`, `feat/rag-livecheck-admin-lifecycle-eval` | **none** (404) |
| Repository rulesets | **0** |
| Required PR reviews / status checks / direct-push restriction | **none** |
| `allow_auto_merge` | `false` |
| `allow_merge_commit` / `allow_rebase_merge` / `allow_squash_merge` | `true` / `true` / `true` |
| `delete_branch_on_merge` | `false` |
| Server-side webhooks | **none** (`repos/…/hooks` → empty) |
| GitHub Environments | **none defined** |
| GitHub Actions workflows | **none** |
| Repo visibility | private |
| Default branch | `master` |

**Recommended protections (owner enables; nothing changed by this audit):**

| # | Protection | Setting | Rationale |
|---|---|---|---|
| P1 | PR required for `master` | Enable branch protection on `master`; **"Require a pull request before merging"**, 1 approval, **"Do not allow bypassing the above settings"** (i.e. admins included) | This is the direct cause of the incident: a PR merged with zero review and zero checks. |
| P2 | Required review | ≥ 1 approving review, **dismiss stale approvals** on new push, **require review from Code Owners** (see P3) | Prevents self-merge-as-approval loops; the owner is currently the only actor, so a second reviewer or a CODEOWNERS rule on backend paths adds the missing gate |
| P3 | Required status checks | Require **"Vercel"** on `master` (it already reports `success`/`failure` per commit) and add a backend gate — the API test suite must run somewhere; since the repo has **no CI**, add a minimal GitHub Actions workflow that runs the API suite on PRs. **Until CI exists, do not select a check that never reports** (GitHub blocks merges on a required check that never runs) | Prevents a merge whose build/tests never ran |
| P4 | Restrict direct pushes | "Restrict who can push to matching branches" + "Do not allow anyone to bypass" | A direct push to `master` currently deploys both platforms |
| P5 | Prevent accidental PR auto-merge | `allow_auto_merge` is already `false` — **keep it false**; additionally avoid enabling it for `master`; delete/avoid any local automation that runs `gh pr merge` (U-G) | Auto-merge + unprotected branch = unattended production deploy |
| P6 | Protect `render-production` separately | If the branch is created: same rule set (P1/P3/P4), **plus** restrict push to a small set, and require the **Render** deploy to be manual (not webhook-driven) | Keeps backend releases an explicit, reviewed event |
| P7 | Repository-level guard | Set `delete_branch_on_merge: true` (optional), require signed-off commits (`web_commit_signoff_required`) if the team size grows, and prefer **squash merge only** (`allow_squash_merge: true`, others `false`) so `master` history stays linear and reviewable | Keeps history clean and prevents merge-commit accumulation like `cbeb2a2` |
| P8 | CODEOWNERS (optional, recommended) | `.github/CODEOWNERS`: `apps/api/**` and `ingestion/**` require a backend reviewer; `database/migrations/**` requires a second reviewer | Migration and backend paths are the high-impact ones; currently any single actor can merge them |

**Sequencing note:** P1/P4 (PR-only + no direct push) can be enabled immediately
and would have prevented this incident. P3 needs CI to exist first. P8 needs a
second reviewer to be meaningful — for a single-person project, the honest
substitute is a **written deployment checklist + explicit authorization wording**
(the mechanism used throughout this programme), plus Render Auto-Deploy off.

## 7. Rollback strategy

| Layer | Target | Method | Blast radius |
|---|---|---|---|
| **Vercel frontend** | `dpl_BnECSbpYnd4eRHGd4xUrRqv6LqhQ` (`22a7601`, previous production, READY, `isRollbackCandidate: true`) | Vercel instant rollback in dashboard (or redeploy that deployment) | Frontend only; backend unaffected |
| **Vercel frontend (code-level)** | Revert PR #2 on `master` via a new PR → new production deployment of the pre-merge tree | GitHub PR (requires protection P1 to be safe to merge afterwards) | Frontend only |
| **Render backend** | The last known-good deployed commit (per U-A — likely `22a7601`) | Render dashboard: roll back / redeploy the prior successful deploy, or re-point the service's branch/auto-deploy setting | Backend only; **frontend calls keep working** (contract unchanged) |
| **Render backend (config)** | — | If the failure is a bad env value rather than code: restore the previous env set in Render's secret store | Backend only |
| **Database** | — | **No rollback needed** — this incident performed no SQL, no migration, no data write. Production Supabase is unchanged since Gate B | None |
| **Preview** | `dpl_B118Bv6unE2fpiveXyu1MfDZdusV` | Delete the preview deployment in the dashboard (optional; harmless while it exists) | None |
| **Branch cleanup** | `gate-c` branch | `git push origin --delete gate-c` (owner-authorized) — only after the preview is no longer needed | None |

**Preconditions for a rollback decision:** U-A (Render live SHA) and U-E (smoke
results). Rolling back the frontend when the backend is the failing layer would
not help — the contract is unchanged, so the failure domain must be identified
first.

## 8. Separate authorization requirements

Each item is independent; none implies another.

| Auth | Action | Exact wording to use |
|---|---|---|
| **Auth-1** | Enable GitHub branch protection on `master` (PR-only, 1 approval, no admin bypass, no direct pushes) | *"Authorized: enable GitHub branch protection on master requiring a pull request with at least one approval, no bypass, and no direct pushes. No other repository setting changes."* |
| **Auth-2** | Add a CI workflow (API test suite on PRs) and then set required status checks | *"Authorized: add a GitHub Actions workflow running the API test suite on pull requests, then require that check on master."* |
| **Auth-3** | Disable Render Auto-Deploy (trigger → Manual) | *"Authorized: set the Render production service auto-deploy trigger to Manual so backend releases happen only by an explicit deploy of a named commit."* |
| **Auth-4** | Create the local `render-production` branch at the verified stable backend commit | *"Authorized: create local branch render-production at 22a7601 in /home/omarchy/Developer/GPT-sjc. No push, no checkout, no Render change."* |
| **Auth-5** | Push `render-production` to origin (single refspec, no force) | *"Authorized: push branch render-production (22a7601) to origin github.com/sonalreji7/gpt-sjc as a new branch only. Do not push master or any tags. Do not force-push."* |
| **Auth-6** | Run the production smoke tests T1–T4 (read-only) | *"Authorized: run read-only production smoke tests against the GPT-SJC production API origin — GET /health, POST /api/ask with the FYUGP/CAP English question, the Malayalam question, and the football-tournament unanswerable question, and GET /api/search — capturing responses only. No feedback, no uploads, no admin routes, no ingestion."* |
| **Auth-7** | Point Render's connected branch at `render-production` | *"Authorized: switch the Render production service connected branch from master to render-production, with auto-deploy remaining Manual."* |
| **Auth-8** | Roll back the Vercel frontend to `dpl_BnECSbpYnd4eRHGd4xUrRqv6LqhQ` | *"Authorized: roll back the Vercel production deployment of gpt-sjc to deployment dpl_BnECSbpYnd4eRHGd4xUrRqv6LqhQ (commit 22a7601)."* |
| **Auth-9** | Roll back the Render backend to the last known-good deployed commit | *"Authorized: roll back the Render production service to the last known-good deployed commit as identified in the Render dashboard."* |
| **Auth-10** | Delete the `gate-c` remote branch and the Vercel preview deployment | *"Authorized: delete the remote branch gate-c and the Vercel preview deployment dpl_B118Bv6unE2fpiveXyu1MfDZdusV."* |
| **Auth-11** | Adopt the Gate D live-deployment authorization (only relevant if a *new* release is to be promoted after the current one is verified) | *"Authorized: deploy the reviewed GPT-SJC RAG reliability release to the existing production Vercel frontend and Render backend, using the approved commit and deployment plan."* |

## 9. Execution statement

**Nothing was executed.** No push, fetch, pull, merge, rebase, reset, checkout,
branch creation, or commit (other than the owner-authorised commit of this
report), no deployment, rollback, or redeployment, no Render/Vercel/GitHub/
Supabase setting change, no SQL or database call, no production request, no
production `.env` value read or printed, and no modification to either worktree.
The ragfix worktree and its 18 entries are preserved; corpus, evaluation, and
Gate 3D package checksums are preserved (`3d54c94e…`, `a5d62e7e…`, `b1f708ba…`).
All GitHub and Vercel calls made were read-only (`ls-remote`, commits/statuses/
pulls/hooks/branches read, `list_projects`, `list_deployments`, `list_aliases`).

**STOP.** Awaiting owner decisions on §3 (U-A … U-G) and the §8 authorizations.
