"""Verify live Supabase connection and schema tables."""
import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv
from supabase import create_client

load_dotenv(Path("apps/api/.env"))

url = os.getenv("SUPABASE_URL")
key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

async def verify():
    print(f"Connecting to Supabase at {url}...")
    supabase = create_client(url, key)

    # Check tables
    for table in ["documents", "document_contents", "audit_logs", "ingestion_jobs"]:
        res = supabase.table(table).select("id", count="exact").limit(0).execute()
        print(f"  ✓ Table '{table}' accessible (count: {res.count})")

    print("\nSupabase connection and live schema verified successfully!")

if __name__ == "__main__":
    asyncio.run(verify())
