import os
import sys
from typing import Optional
from urllib.parse import urlparse

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

# Allow `python main.py` from any working directory.
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402  (loads backend/.env)
from codegen import generate_playwright_python  # noqa: E402

# Placeholder tokens sent to the LLM instead of the real credentials.
USERNAME_TOKEN = "{{USERNAME}}"
PASSWORD_TOKEN = "{{PASSWORD}}"

app = FastAPI(
    title="Automated Website Testing",
    description="AI-powered website login testing with Playwright",
    version="3.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

os.makedirs(config.SCREENSHOTS_DIR, exist_ok=True)


def cleanup_screenshots():
    from playwright_executor import prune_screenshots
    prune_screenshots(
        config.SCREENSHOTS_DIR, config.SCREENSHOT_KEEP, config.SCREENSHOT_MAX_AGE_HOURS
    )


cleanup_screenshots()
app.mount("/screenshots", StaticFiles(directory=config.SCREENSHOTS_DIR), name="screenshots")


def _validate_http_url(value: str) -> str:
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must be a full http:// or https:// address")
    return value


class TestRequest(BaseModel):
    url: str
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class InstructionRequest(BaseModel):
    url: str
    instruction: str

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


# --------------------------------------------------------------------------
# Lazy-loaded LLM components, so the server can start (and /api/health can
# report the problem) even if the API key is missing.
# --------------------------------------------------------------------------
_agent_app = None
_load_error: Optional[str] = None


def get_agent():
    global _agent_app, _load_error
    if _agent_app is None:
        try:
            from playwright_agent import app as agent_app
            _agent_app, _load_error = agent_app, None
        except Exception as e:  # missing key, missing package, ...
            _load_error = str(e)
            raise HTTPException(status_code=503, detail=f"Agent not available: {e}")
    return _agent_app


def get_instruction_processor():
    try:
        import instruction_processor
        return instruction_processor
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Instruction parser not available: {e}")


def screenshot_url(path: Optional[str]) -> Optional[str]:
    """Return a URL (relative to the API server) for a saved screenshot."""
    if path and os.path.isfile(path):
        return f"/screenshots/{os.path.basename(path)}"
    return None


def fail_response(error: str, **extra) -> dict:
    return {
        "status": "FAIL",
        "error": error,
        "details": [f"[FAIL] {error}"],
        "screenshot_url": None,
        "generated_code": None,
        **extra,
    }


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------

@app.post("/api/run-test")
def run_test(req: TestRequest):
    """
    Run a login test against the given URL.

    Pipeline: scout -> parse (LLM) -> enrich -> generate -> execute.
    The real credentials are never sent to the LLM; it only sees the
    placeholders, which are substituted right before execution.
    """
    agent = get_agent()

    user_input = f"""
    Open the login page at {req.url}
    Enter username as {USERNAME_TOKEN} in the username field.
    Enter password as {PASSWORD_TOKEN} in the password field.
    Click the login/sign-in button.
    """

    try:
        result = agent.invoke({
            "user_input": user_input,
            "secrets": {USERNAME_TOKEN: req.username, PASSWORD_TOKEN: req.password},
            "scout_data": {},
            "parsed_commands": [],
            "generated_code": "",
            "execution_results": {},
        })
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    cleanup_screenshots()
    exec_results = result.get("execution_results") or {}
    if not exec_results:
        exec_results = {"status": "FAIL", "error": "No test steps were produced."}

    return {
        "status": exec_results.get("status", "UNKNOWN"),
        "error": exec_results.get("error"),
        "screenshot_url": screenshot_url(exec_results.get("screenshot")),
        "generated_code": result.get("generated_code"),
        "details": exec_results.get("details", []),
    }


@app.post("/api/run-instruction")
def run_instruction(req: InstructionRequest):
    """
    Execute a natural language instruction against the given URL.

    Pipeline: validate -> scout page -> parse with LLM -> execute.
    """
    processor = get_instruction_processor()
    from page_scout import scout_page
    from playwright_executor import PlaywrightExecutor

    base_fields = {"intent": "error", "description": "", "entities": {}, "steps_parsed": []}

    validation = processor.validate_instruction(req.instruction)
    if not validation["is_valid"]:
        return fail_response(validation["error"], **{**base_fields, "description": "Validation failed"})

    print(f"-> Scouting page: {req.url}")
    scout_data = scout_page(req.url)
    if scout_data.get("success"):
        print(f"   Found {len(scout_data.get('elements', []))} element(s) on page")
    else:
        print(f"   Scout warning: {scout_data.get('error', 'No elements found')}")

    print(f"-> Parsing instruction: {req.instruction}")
    parsed = processor.parse_instruction(req.instruction, req.url, scout_data)
    if not parsed.get("success"):
        return fail_response(
            parsed.get("error", "Failed to parse instruction"),
            **{**base_fields, "description": parsed.get("description", "")},
        )

    steps = parsed.get("steps", [])
    if not steps:
        return fail_response(
            "The instruction did not produce any executable steps.",
            **{**base_fields, "intent": parsed.get("intent", "custom"),
               "description": parsed.get("description", "")},
        )
    print(f"   Intent: {parsed.get('intent')}  Steps: {len(steps)}")

    if steps[0].get("action") != "open":
        steps.insert(0, {
            "action": "open",
            "target": req.url,
            "value": "",
            "description": f"Navigate to {req.url}",
        })

    print("-> Executing instruction steps in browser...")
    executor = PlaywrightExecutor(headless=config.HEADLESS, slow_mo=config.SLOW_MO_MS)
    from assertion_generator import enrich_steps
    steps = enrich_steps(steps)  # validates parser-provided assertions
    exec_steps = [
        {
            "action": s["action"],
            "target": s.get("target", ""),
            "value": s.get("value", ""),
            "assertions": s.get("assertions", []),
        }
        for s in steps
    ]
    exec_results = executor.execute_test(exec_steps, login_url=req.url, is_login_test=False)
    cleanup_screenshots()

    return {
        "status": exec_results.get("status", "UNKNOWN"),
        "error": exec_results.get("error"),
        "intent": parsed.get("intent", "custom"),
        "description": parsed.get("description", ""),
        "entities": parsed.get("entities", {}),
        "steps_parsed": [
            s.get("description") or f"{s.get('action')} {s.get('target', '')}".strip()
            for s in steps
        ],
        "details": exec_results.get("details", []),
        "screenshot_url": screenshot_url(exec_results.get("screenshot")),
        "generated_code": generate_playwright_python(steps, func_name="run_instruction"),
    }


@app.get("/api/example-commands")
def get_example_commands():
    """Return example commands for the instruction box UI."""
    from examples import EXAMPLE_COMMANDS
    return {"commands": EXAMPLE_COMMANDS}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "api_key_configured": bool(config.GOOGLE_API_KEY),
        "model": config.GEMINI_MODEL,
        "agent_loaded": _agent_app is not None,
        "agent_error": _load_error,
    }


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=True,
        reload_excludes=["tmp*", "*.tmp", "screenshots/*"],
    )
