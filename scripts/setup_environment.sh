#!/bin/bash
# GPT-Sjc Environment Setup Skeleton
# This script sets up the development environment for GPT-Sjc
#
# IMPORTANT: Never commit actual secrets. This script uses placeholder values.
# Real environment variables must be configured per deployment context.

set -e

echo "=== GPT-Sjc Environment Setup ==="
echo ""

# 1. Install uv (Python package manager)
echo "Step 1: Installing uv..."
which uv || {
    if [[ "$OSTYPE" == "linux-gnu"* ]]; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    elif [[ "$OSTYPE" == "darwin"* ]]; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    fi
}
export PATH="$HOME/.local/bin:$PATH"

# 2. Create Python virtual environment
echo "Step 2: Creating Python virtual environment..."
if [ ! -d "venv" ]; then
    uv venv
fi
source venv/bin/activate

# 3. Install Python dependencies (skeleton)
echo "Step 3: Installing Python dependencies..."
uv pip install fastapi "uvicorn[standard]" pyredis supabase pymupdf

# 4. Install Node.js dependencies (skeleton)
echo "Step 4: Installing Node.js dependencies..."
if [ -f "package.json" ]; then
    npm install
else
    echo "No package.json found — skipping Node install"
fi

# 5. Create .env.example with placeholders
echo "Step 5: Creating .env.example..."
if [ ! -f ".env.example" ]; then
    cat > .env.example << 'ENVEOF'
# GPT-Sjc Environment Variables (PLACEHOLDERS)
#
# Never commit actual secrets to the repository.
# Copy this file to .env and fill in real values for local development.
# For production, use your platform's secret management.

# Supabase
SUPABASE_URL=your-supabase-project-url.supabase.co
SUPABASE_ANON_KEY=your-anon-key-here
SUPABASE_SERVICE_ROLE_KEY=your-service-role-key-never-this-in-frontend

# AI Providers
AI_PROVIDER=gemini
GEMINI_API_KEY=your-gemini-api-key-here

# Embedding
EMBEDDING_PROVIDER=openai-e5
OPENAI_EMBEDDING_KEY=your-openai-embedding-key-here

# Application
NEXT_PUBLIC_APP_URL=http://localhost:3000
PORT=8000
ENVEOF
    echo "Created .env.example with placeholder values"
fi

# 6. Verify Supabase project setup
echo "Step 6: Supabase project verification..."
echo "Please ensure your Supabase project is created at:"
echo "  URL: $SUPABASE_URL"
echo "  Enable pgvector extension in the Supabase dashboard"
echo "  Set up Storage buckets for PDF uploads"
echo "  Configure Auth users for administrator access"

echo ""
echo "=== GPT-Sjc Environment Setup Complete ==="
echo "Next steps:"
echo "  1. Review .env.example and fill in real values (never commit secrets!)"
echo "  2. Create Supabase project and enable pgvector"
echo "  3. Obtain Gemini API key"
echo "  4. Run: uv run dev"