import sys
from pathlib import Path
root_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root_dir))
sys.path.insert(0, str(root_dir / "apps" / "api"))

from dotenv import load_dotenv
load_dotenv(root_dir / "apps" / "api" / ".env")

import httpx
from app.core.config import get_settings

settings = get_settings()
url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:streamGenerateContent?alt=sse"
payload = {
    "contents": [{"role": "user", "parts": [{"text": "Say hello"}]}],
}

with httpx.Client(timeout=30.0) as client:
    with client.stream("POST", url, params={"key": settings.gemini_api_key}, json=payload) as resp:
        print(f"Status: {resp.status_code}")
        for line in resp.iter_lines():
            print(f"RAW LINE: {repr(line)}")
