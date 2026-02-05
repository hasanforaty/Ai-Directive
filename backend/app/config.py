"""Runtime configuration, loaded from .env (with sane local-first defaults)."""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load backend/.env if present. Real env vars always win over the file.
BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

# Where conversations/messages/settings live. One file, zero setup.
DB_PATH = BACKEND_DIR / "data" / "app.db"

# Default Ollama host. Stored settings (see db.get_setting) override this at
# runtime so you can re-point at your PC from the UI without editing files.
DEFAULT_OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# How big a context window we ask Ollama for. Ollama's default is tiny (2048)
# and it SILENTLY drops old tokens past it — the cause of local models
# "forgetting". We set this explicitly; the context manager budgets to it.
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))

# Tokens we hold back from the window for the model's reply + prompt overhead.
RESPONSE_RESERVE_TOKENS = int(os.getenv("RESPONSE_RESERVE_TOKENS", "1200"))

ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173").split(",")
    if o.strip()
]


def cloud_api_keys() -> dict[str, str | None]:
    """The cloud keys we currently know about, by provider."""
    return {
        "openai": os.getenv("OPENAI_API_KEY") or None,
        "anthropic": os.getenv("ANTHROPIC_API_KEY") or None,
        "gemini": os.getenv("GEMINI_API_KEY") or None,
    }
