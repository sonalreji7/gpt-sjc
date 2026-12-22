# AWS Backup Deployment Runbook

## Topology

| Role | Branch | Hosting | Notes |
|---|---|---|---|
| **Primary (live)** | `master` | Vercel (web) + Render (API) | Stays untouched until explicitly promoted |
| **Backup / high-perf** | `feat/aws-backup-rag-v2` (promote to `aws-backup`) | AWS App Runner (or EC2/Lightsail) in **`ap-south-1` (Mumbai)** | Lowest latency to Kerala; auto-scales 1–3 instances |
| **Shared data plane** | — | Supabase Postgres + Storage + Auth | Same approved corpus; migrations `005` & `007` are backward-compatible |

> **Safety rule:** `master` is untouched. Deploying the AWS backup never modifies Vercel, Render, or existing approved documents. Keep **Auto-Deploy OFF** on AWS so releases are explicit.

## Prerequisites (owner AWS account)

1. Install AWS CLI v2 (`aws --version`) and configure credentials (`aws configure`).
2. Confirm region **`ap-south-1`** (Mumbai) for lowest RTT to Kozhikode.
3. Have your production secrets ready **in your shell / AWS Secrets Manager** (never commit them):
   `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`,
   `GEMINI_API_KEY`, `ADMIN_API_TOKEN`, `ADMIN_EMAIL_ALLOWLIST`, `CORS_ORIGINS`.

## Option A — AWS App Runner + ECR (recommended, zero server maintenance)

1. **Create ECR repo & deploy CloudFormation stack** (`infra/aws/template.yaml`):
   ```bash
   aws cloudformation deploy \
     --region ap-south-1 \
     --stack-name gpt-sjc-api-backup \
     --template-file infra/aws/template.yaml \
     --capabilities CAPABILITY_IAM \
     --parameter-overrides \
       ImageTag=v1 \
       SupabaseUrl="$SUPABASE_URL" \
       SupabaseAnonKey="$SUPABASE_ANON_KEY" \
       SupabaseServiceRoleKey="$SUPABASE_SERVICE_ROLE_KEY" \
       GeminiApiKey="$GEMINI_API_KEY" \
       AdminApiToken="$ADMIN_API_TOKEN" \
       AdminEmailAllowlist="$ADMIN_EMAIL_ALLOWLIST" \
       CorsOrigins="https://gpt-sjc.vercel.app"
   ```
   *(First deploy: create the ECR repo first, push the image below, then run `deploy` so App Runner pulls a valid tag.)*

2. **Build & push the Docker image** (from repo root on branch `aws-backup` / `feat/aws-backup-rag-v2`):
   ```bash
   AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
   ECR="$AWS_ACCOUNT_ID.dkr.ecr.ap-south-1.amazonaws.com/gpt-sjc-api-backup"

   aws ecr get-login-password --region ap-south-1 | \
     docker login --username AWS --password-stdin "$AWS_ACCOUNT_ID.dkr.ecr.ap-south-1.amazonaws.com"

   docker build -f apps/api/Dockerfile -t "$ECR:v1" .
   docker push "$ECR:v1"
   ```

3. **Verify the backup API (read-only)**:
   ```bash
   API_URL=$(aws cloudformation describe-stacks \
     --region ap-south-1 \
     --stack-name gpt-sjc-api-backup \
     --query "Stacks[0].Outputs[?OutputKey=='ServiceUrl'].OutputValue" \
     --output text)

   curl -s "$API_URL/health"
   curl -s -o /dev/null -w "%{http_code}\n" "$API_URL/api/documents"   # must be 401
   ```

## Option B — Single EC2 / Lightsail VM + Docker Compose + Caddy

Useful if you prefer fixed predictable billing (~USD 5–10/mo) and full control:

```bash
# On an Ubuntu EC2/Lightsail instance in ap-south-1 with Docker installed:
git clone https://github.com/sonalreji7/gpt-sjc.git && cd gpt-sjc
git checkout aws-backup
# Place apps/api/.env.production securely on the host (never commit!)
API_DOMAIN=backup-api.yourdomain.com \
  docker compose -f infra/aws/docker-compose.yml up -d --build
```

`Caddyfile` disables proxy buffering (`flush_interval -1`) so SSE streaming works cleanly.

## Database Migrations

Before switching production traffic to the AWS backup, apply (in Supabase SQL Editor, after taking a backup):
1. [005_retrieval_enrichment.sql](../database/migrations/005_retrieval_enrichment.sql) (if not already applied — now safely drops old RPC signatures first).
2. [007_search_and_indexes.sql](../database/migrations/007_search_and_indexes.sql) (adds HNSW cosine index + dual `'english'`/`'simple'` weighted FTS columns & RPC — additive, keeps the exact `005` return signature).

## Failover Checklist (Render → AWS)

1. Confirm `GET $API_URL/health` returns `{"status":"ok", ...}`.
2. Confirm `GET $API_URL/api/documents` (without auth) returns `401`.
3. Run a read-only English + Malayalam + unanswerable `POST $API_URL/api/ask` smoke test.
4. Update `NEXT_PUBLIC_API_URL` in Vercel (or swap DNS CNAME for your custom API domain) to point at `$API_URL`, and redeploy Vercel.
5. Keep Render stopped or warm as rollback; switch back by reverting `NEXT_PUBLIC_API_URL` / CNAME.

## Cost Notes

- **App Runner (`MinSize: 1`, 1 vCPU / 2 GB)**: stays warm (no Render-style cold start) for best performance; billed hourly while running.
- **Scale-to-cheaper backup**: use **Option B** (Lightsail/EC2 `t4g.small` with AWS Free Tier credits where eligible) or raise/lower App Runner `MinSize` as needed.
- **Shared Supabase + Gemini**: no duplicate DB or embedding cost when both Render and AWS share the same Supabase project.
