# GPT-Sjc — `run/` : pull, install & launch scripts

One-command helpers to get GPT-Sjc running on any machine.
Pick your OS — every script does the same four things:

```mermaid
flowchart LR
    A["git pull<br/>(or clone)"] --> B["Python venv +<br/>API deps (uv / pip)"]
    B --> C["npm install<br/>(web deps)"]
    C --> D["env files created<br/>if missing<br/>(never overwritten)"]
    D --> E["run_all<br/>API :8000 + Web :3000"]
```

## Scripts

| Script | OS | What it does |
|---|---|---|
| [`pull_and_install.sh`](pull_and_install.sh) | Linux · macOS · WSL2 | Pull latest code, create `.venv` (Python 3.12 via uv), install API deps, `npm install`, create env files from examples |
| [`pull_and_install.ps1`](pull_and_install.ps1) | Windows (native) | Same, via `py -3.12 -m venv` + pip |
| [`run_all.sh`](run_all.sh) / [`run_all.ps1`](run_all.ps1) | any | Start API (`:8000`) + web (`:3000`) together; Ctrl+C stops both |
| [`run_api.sh`](run_api.sh) / [`run_api.ps1`](run_api.ps1) | any | Start only the FastAPI backend |
| [`run_web.sh`](run_web.sh) / [`run_web.ps1`](run_web.ps1) | any | Start only the Next.js frontend |
| [`verify.sh`](verify.sh) / [`verify.ps1`](verify.ps1) | any | Offline checks: pytest · ruff · migration invariants · eslint · tsc |

## Quick start

### Linux / macOS / WSL2

```bash
# 0. prerequisites: git, Node 20+, (uv auto-installed by the script)
git clone https://github.com/sonalreji7/gpt-sjc.git && cd gpt-sjc
bash run/pull_and_install.sh

# 1. fill REAL values in apps/api/.env (Supabase keys, GEMINI_API_KEY, ADMIN_API_TOKEN)
#    and NEXT_PUBLIC_* in apps/web/.env.local
# 2. apply database/migrations 001 → 002 → 003 in the Supabase SQL Editor
#    and create the private `documents` storage bucket (docs/deployment.md)

bash run/run_all.sh        # chat http://localhost:3000 · admin /admin · api /health
bash run/verify.sh         # anytime: run the offline checks
```

### Windows (native)

```powershell
git clone https://github.com/sonalreji7/gpt-sjc.git; cd gpt-sjc
powershell -ExecutionPolicy Bypass -File run\pull_and_install.ps1
# fill env files as above, then:
powershell -ExecutionPolicy Bypass -File run\run_all.ps1
```

> **Windows tip:** WSL2 + Ubuntu is the smoothest path (`wsl --install -d Ubuntu`,
> then use the `.sh` scripts). Native Windows works, but paths differ
> (`.venv\Scripts\python.exe`) — the `.ps1` scripts handle that for you.

## Env files — the only thing that doesn't travel with git

| File | Template | Fill in |
|---|---|---|
| `apps/api/.env` | [`.env.example`](../.env.example) | `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, `ADMIN_API_TOKEN` |
| `apps/web/.env.local` | [`apps/web/.env.example`](../apps/web/.env.example) | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` |

- The install scripts **never overwrite** an existing env file.
- No keys yet? The app still runs fully offline (in-memory store + fake AI) —
  great for code evaluation and CI.
- **Never commit a real env file.** `.gitignore` already blocks them.

## First-run checklist

1. ☐ `bash run/pull_and_install.sh` (or `.ps1`)
2. ☐ Fill `apps/api/.env` + `apps/web/.env.local`
3. ☐ Supabase: apply migrations `001 → 002 → 003`, create private `documents` bucket
4. ☐ `bash run/run_all.sh` → open http://localhost:3000
5. ☐ `/admin`: sign in with `ADMIN_API_TOKEN`, upload a PDF, approve it
6. ☐ Ask about it in chat — answer arrives with `[n]` citations + page numbers
7. ☐ `bash run/verify.sh` — all checks green

Full project documentation: [../README.md](../README.md) ·
Deployment: [../docs/deployment.md](../docs/deployment.md)
