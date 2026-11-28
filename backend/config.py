"""
Central configuration for the backend.

All settings come from environment variables (optionally loaded from
backend/.env), so nothing secret or deployment-specific is hard-coded.
"""
import os

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# --- LLM -------------------------------------------------------------------
# GOOGLE_API_KEY is preferred; GEMINI_API_KEY and ABHAY_API_KEY are also accepted for
# backwards compatibility with existing .env files.
GOOGLE_API_KEY = (
    os.getenv("GOOGLE_API_KEY")
    or os.getenv("GEMINI_API_KEY")
    or os.getenv("ABHAY_API_KEY")
)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
# Used when the main model keeps failing (e.g. 503 "high demand").
# Set to an empty string to disable.
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite")

# --- Server ----------------------------------------------------------------
# Comma-separated list of origins allowed to call the API.
ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv(
        "ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if o.strip()
]

SCREENSHOTS_DIR = os.path.join(BASE_DIR, "screenshots")
# Old screenshots are deleted automatically: keep at most this many, and
# none older than this many hours (0 disables that limit).
SCREENSHOT_KEEP = int(os.getenv("SCREENSHOT_KEEP", "100"))
SCREENSHOT_MAX_AGE_HOURS = float(os.getenv("SCREENSHOT_MAX_AGE_HOURS", "24"))

# --- Browser ---------------------------------------------------------------
HEADLESS = os.getenv("HEADLESS", "true").lower() not in ("0", "false", "no")
SLOW_MO_MS = int(os.getenv("SLOW_MO_MS", "500"))


def require_api_key() -> str:
    """Return the Gemini API key or raise a clear error if it is missing."""
    if not GOOGLE_API_KEY:
        raise RuntimeError(
            "GOOGLE_API_KEY is not set. Copy backend/.env.example to "
            "backend/.env and add your Gemini API key."
        )
    return GOOGLE_API_KEY


def get_llm(temperature: float = 0):
    """
    Create the Gemini chat model used everywhere in the app.

    Transient errors (503 overload, 429 rate limit, network blips) are
    retried with exponential backoff, and if the main model still fails
    the fallback model is tried. The result is a LangChain Runnable, so
    callers just use `.invoke(messages)`.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI

    def make(model: str):
        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=require_api_key(),
            temperature=temperature,
            max_retries=2,
        )

    llm = make(GEMINI_MODEL).with_retry(
        stop_after_attempt=3, wait_exponential_jitter=True
    )
    if GEMINI_FALLBACK_MODEL and GEMINI_FALLBACK_MODEL != GEMINI_MODEL:
        llm = llm.with_fallbacks([make(GEMINI_FALLBACK_MODEL)])
    return llm
