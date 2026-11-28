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
# GOOGLE_API_KEY is preferred; ABHAY_API_KEY is still accepted for
# backwards compatibility with existing .env files.
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY") or os.getenv("ABHAY_API_KEY")
if GOOGLE_API_KEY:
    # langchain_google_genai reads this variable implicitly.
    os.environ["GOOGLE_API_KEY"] = GOOGLE_API_KEY

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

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
    """Create a Gemini chat model using the configured model name."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=GEMINI_MODEL,
        google_api_key=require_api_key(),
        temperature=temperature,
    )
