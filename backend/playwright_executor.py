"""
Playwright Executor - Subprocess-based approach.

Runs Playwright in a completely separate Python process to avoid
event loop conflicts with FastAPI/Uvicorn on Windows.

Includes post-login verification: checks if the login actually
succeeded by detecting URL changes and on-page error messages.
"""
import os
import sys
import json
import datetime
import subprocess
import tempfile
import time
import uuid

from assertion_generator import describe_assertion, validate_assertion


def prune_screenshots(directory: str, keep: int, max_age_hours: float = 0) -> int:
    """
    Delete old result screenshots: everything beyond the newest `keep`
    files, and anything older than `max_age_hours` (if > 0).
    Returns the number of files removed.
    """
    try:
        entries = [
            e for e in os.scandir(directory)
            if e.is_file() and e.name.startswith("result_") and e.name.endswith(".png")
        ]
    except FileNotFoundError:
        return 0

    entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
    cutoff = time.time() - max_age_hours * 3600 if max_age_hours > 0 else None
    removed = 0
    for i, entry in enumerate(entries):
        too_many = i >= max(keep, 1)  # never delete the newest (current) one
        too_old = cutoff is not None and entry.stat().st_mtime < cutoff
        if too_many or too_old:
            try:
                os.remove(entry.path)
                removed += 1
            except OSError:
                pass
    return removed


class PlaywrightExecutor:
    """
    Executes Playwright tests by spawning a separate subprocess.
    This avoids all asyncio event loop conflicts on Windows.
    """
    def __init__(self, headless: bool = True, slow_mo: int = 0, timeout: int = 30000):
        self.headless = headless
        self.slow_mo = slow_mo
        self.default_timeout = timeout

    def execute_test(self, test_steps: list, login_url: str = "", is_login_test: bool = False) -> dict:
        """
        Execute test steps by writing them to a temp file and running
        a subprocess with the sync Playwright API.

        Args:
            test_steps: List of step dicts with action/target/value.
            login_url:  The original login URL to compare against after login.
            is_login_test: If True, run post-login verification checks.
        """
        results = {
            "status": "PASS",
            "steps_executed": 0,
            "error": None,
            "screenshot": None,
            "details": []
        }

        # Create screenshots directory
        screenshots_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screenshots")
        os.makedirs(screenshots_dir, exist_ok=True)

        # Unique name so concurrent runs never overwrite each other's screenshots.
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshot_path = os.path.join(
            screenshots_dir, f"result_{timestamp}_{uuid.uuid4().hex[:8]}.png"
        )

        # Validate assertions and give each a readable label for the report.
        prepared = []
        for step in test_steps:
            step = dict(step)
            checks = []
            for raw in step.get("assertions") or []:
                a = validate_assertion(raw)
                if a:
                    a["label"] = describe_assertion(a)
                    checks.append(a)
            step["assertions"] = checks
            prepared.append(step)
        test_steps = prepared

        # Build and write the runner script to a temp file
        runner_code = self._build_runner_script(test_steps, screenshot_path, login_url, is_login_test)

        tmp_script = None
        try:
            tmp_script = tempfile.NamedTemporaryFile(
                mode='w', suffix='.py', delete=False,
                encoding='utf-8'
            )
            tmp_script.write(runner_code)
            tmp_script.close()

            python_exe = sys.executable
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"

            proc = subprocess.run(
                [python_exe, tmp_script.name],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=self.default_timeout // 1000 + 30,
                cwd=os.path.dirname(os.path.abspath(__file__)),
                env=env
            )

            stdout = proc.stdout.strip()
            stderr = proc.stderr.strip()

            if proc.returncode == 0 and stdout:
                for line in reversed(stdout.splitlines()):
                    line = line.strip()
                    if line.startswith("{"):
                        try:
                            results = json.loads(line)
                            break
                        except json.JSONDecodeError:
                            continue
                else:
                    results["status"] = "FAIL"
                    results["error"] = "Could not parse runner output"
                    results["details"].append(f"stdout: {stdout[-500:]}")
            else:
                results["status"] = "FAIL"
                error_msg = stderr if stderr else stdout if stdout else "Unknown subprocess error"
                results["error"] = error_msg[-1000:]
                results["details"].append("[FAIL] Subprocess failed")

        except subprocess.TimeoutExpired:
            results["status"] = "FAIL"
            results["error"] = f"Test timed out after {self.default_timeout // 1000 + 30} seconds"
            results["details"].append("[FAIL] Timeout")
        except Exception as e:
            results["status"] = "FAIL"
            results["error"] = f"{type(e).__name__}: {str(e)}"
            results["details"].append(f"[FAIL] Error: {str(e)}")
        finally:
            if tmp_script and os.path.exists(tmp_script.name):
                try:
                    os.unlink(tmp_script.name)
                except Exception:
                    pass

        return results

    def _build_runner_script(self, test_steps: list, screenshot_path: str, login_url: str, is_login_test: bool = False) -> str:
        """Build a standalone Python script that runs the Playwright test."""
        steps_json = json.dumps(test_steps)
        script = f'''# -*- coding: utf-8 -*-
import json
import sys
import os
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# Common selectors for error messages on login pages
ERROR_SELECTORS = [
    "[data-test='error']",
    ".error-message-container",
    ".error-message",
    ".error",
    ".alert-danger",
    ".alert-error",
    ".login-error",
    ".form-error",
    ".notification-error",
    ".flash-error",
    "#flash-messages .error",
    ".flash.error",
    "[role='alert']",
    ".invalid-feedback:visible",
    ".field-error",
    ".auth-error",
]

def find_error_on_page(page):
    """
    Scan the page for visible error messages after login attempt.
    Returns the error text if found, or None.
    """
    for selector in ERROR_SELECTORS:
        try:
            el = page.query_selector(selector)
            if el and el.is_visible():
                text = el.inner_text().strip()
                if text:
                    return text
        except Exception:
            continue
    return None

ASSERT_TIMEOUT_MS = 5000

def check_assertion(page, a):
    """Run one structured assertion; raises AssertionError if it does not hold."""
    from playwright.sync_api import expect
    import re as _re
    t, target, value = a["type"], a.get("target", ""), a.get("value", "")
    opts = {{"timeout": ASSERT_TIMEOUT_MS}}
    if t == "text_visible":
        # Short values ("1", "OK") must match an element's whole text,
        # otherwise "1" would also match "10" or "$19.99".
        exact = len(value) <= 3 or value.replace(".", "").isdigit()
        expect(page.get_by_text(value, exact=exact).first).to_be_visible(**opts)
    elif t == "visible":
        expect(page.locator(target).first).to_be_visible(**opts)
    elif t == "hidden":
        expect(page.locator(target).first).to_be_hidden(**opts)
    elif t == "contains_text":
        expect(page.locator(target).first).to_contain_text(value, **opts)
    elif t == "has_value":
        expect(page.locator(target).first).to_have_value(value, **opts)
    elif t == "url_contains":
        expect(page).to_have_url(_re.compile(_re.escape(value)), **opts)
    elif t == "title_contains":
        expect(page).to_have_title(_re.compile(_re.escape(value)), **opts)
    else:
        raise AssertionError(f"Unknown assertion type: {{t}}")

def run_test():
    from playwright.sync_api import sync_playwright

    test_steps = json.loads({repr(steps_json)})
    screenshot_path = {repr(screenshot_path)}
    original_login_url = {repr(login_url)}

    results = {{
        "status": "PASS",
        "steps_executed": 0,
        "error": None,
        "screenshot": None,
        "details": []
    }}

    browser = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless={str(self.headless)}, slow_mo={self.slow_mo})
            context = browser.new_context(viewport={{"width": 1280, "height": 720}})
            page = context.new_page()
            page.set_default_timeout({self.default_timeout})

            url_before_login = ""

            def smart_locator(page, selector, timeout=15000):
                """Try multiple strategies to find an element."""
                # Try locator first (works for CSS selectors and text= selectors)
                try:
                    loc = page.locator(selector)
                    if loc.count() > 0:
                        loc.nth(0).wait_for(state="visible", timeout=timeout)
                        return loc.nth(0)
                except Exception:
                    pass

                # If selector looks like a CSS selector, try wait_for_selector
                try:
                    page.wait_for_selector(selector, state="visible", timeout=timeout)
                    loc = page.locator(selector)
                    if loc.count() > 0:
                        return loc.nth(0)
                except Exception:
                    pass

                # Try placeholder match
                try:
                    # extract quoted text if selector contains placeholder='text'
                    text_sel = selector
                    if "placeholder" in selector:
                        for quote in ["'", '"']:
                            if quote in selector:
                                parts = selector.split(quote)
                                if len(parts) >= 2:
                                    text_sel = parts[1]
                                    break
                    loc = page.get_by_placeholder(text_sel, exact=False)
                    if loc.count() > 0:
                        loc.nth(0).wait_for(state="visible", timeout=timeout)
                        return loc.nth(0)
                except Exception:
                    pass

                # Try label match
                try:
                    loc = page.get_by_label(selector, exact=False)
                    if loc.count() > 0:
                        loc.nth(0).wait_for(state="visible", timeout=timeout)
                        return loc.nth(0)
                except Exception:
                    pass

                # Try text match
                try:
                    loc = page.get_by_text(selector, exact=False)
                    if loc.count() > 0:
                        loc.nth(0).wait_for(state="visible", timeout=timeout)
                        return loc.nth(0)
                except Exception:
                    pass

                # NOTE: there is deliberately no "click any button" fallback.
                # Guessing a different element can turn a real failure into a
                # false PASS, so an element that can't be found fails the step.
                raise Exception(f"Element not found on the page: {{selector}} (tried CSS, placeholder, label and visible text)")

            for idx, step in enumerate(test_steps):
                action = step.get("action")
                target = step.get("target")
                value = step.get("value", "")
                if action == "wait":
                    step_label = f"Step {{idx + 1}}: wait {{value}} ms"
                elif action == "press":
                    step_label = f"Step {{idx + 1}}: press {{value or 'Enter'}}"
                else:
                    step_label = f"Step {{idx + 1}}: {{action}} {{target or ''}}".rstrip()

                # Guard: empty selector for actions that need one
                if action in ("click", "fill") and not target:
                    raise Exception(f"Empty selector for '{{action}}' action at step {{idx + 1}}. The page scout could not identify a valid CSS selector for this element.")

                try:
                    if action == "open":
                        page.goto(target, wait_until="domcontentloaded")
                        try:
                            page.wait_for_load_state("networkidle", timeout=15000)
                        except Exception:
                            pass
                        # Close any popups/overlays that might appear
                        page.wait_for_timeout(2000)
                        # Try to dismiss common popups
                        for dismiss_sel in ["button[aria-label='Close']", ".close-btn", "[data-dismiss]", "button:has-text('✕')", "button:has-text('Close')", "button:has-text('Not now')"]:
                            try:
                                dismiss = page.locator(dismiss_sel)
                                if dismiss.count() > 0 and dismiss.first.is_visible():
                                    dismiss.first.click(timeout=2000)
                                    page.wait_for_timeout(500)
                            except Exception:
                                pass
                        url_before_login = page.url

                    elif action == "click":
                        loc = smart_locator(page, target)
                        url_before_login = page.url
                        # Click exactly once. If the click opens a new tab/window,
                        # follow it. (Previously a click that did not open a new
                        # page was retried, so every button was clicked twice.)
                        pages_before = len(context.pages)
                        loc.click()
                        page.wait_for_timeout(1500)
                        if len(context.pages) > pages_before:
                            page = context.pages[-1]
                            try:
                                page.wait_for_load_state("domcontentloaded", timeout=10000)
                            except Exception:
                                pass

                    elif action == "fill":
                        loc = smart_locator(page, target)
                        loc.fill(value)
                        page.wait_for_timeout(300)

                    elif action == "select":
                        loc = smart_locator(page, target)
                        loc.select_option(value)
                        page.wait_for_timeout(300)

                    elif action == "scroll":
                        direction = -300 if value == "up" else 300
                        if target:
                            page.locator(target).first.evaluate(f"el => el.scrollBy(0, {{direction}})")
                        else:
                            page.evaluate(f"window.scrollBy(0, {{direction}})")
                        page.wait_for_timeout(300)

                    elif action == "wait":
                        try:
                            wait_ms = min(max(int(float(value)), 0), 30000)
                        except (TypeError, ValueError):
                            wait_ms = 1000
                        page.wait_for_timeout(wait_ms)

                    elif action == "press":
                        page.keyboard.press(value or "Enter")
                        page.wait_for_timeout(500)

                    results["steps_executed"] += 1
                    results["details"].append(f"[PASS] {{step_label}}")

                    for a in step.get("assertions") or []:
                        try:
                            check_assertion(page, a)
                        except AssertionError as check_err:
                            first_line = str(check_err).strip().splitlines()[0] if str(check_err).strip() else ""
                            results["details"].append(f"[FAIL] Check: {{a['label']}}")
                            raise AssertionError(f"Check failed after step {{idx + 1}}: {{a['label']}}. {{first_line}}")
                        results["details"].append(f"[PASS] Check: {{a['label']}}")

                except AssertionError:
                    raise
                except Exception as step_err:
                    results["details"].append(f"[FAIL] {{step_label}} - {{str(step_err)}}")
                    raise

            # ============================================
            # POST-LOGIN VERIFICATION (only for login tests)
            # ============================================
            is_login = {str(is_login_test)}

            if is_login:
                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass

                page.wait_for_timeout(500)
                url_after_login = page.url

                # Signals: an on-page error, whether the URL changed, and
                # whether a password field is still visible.
                error_text = find_error_on_page(page)
                norm_before = (url_before_login or "").split("#")[0].rstrip("/")
                norm_after = (url_after_login or "").split("#")[0].rstrip("/")
                url_changed = bool(norm_before) and norm_before != norm_after
                password_visible = False
                try:
                    pw = page.locator("input[type='password']")
                    password_visible = any(
                        pw.nth(i).is_visible() for i in range(min(pw.count(), 5))
                    )
                except Exception:
                    pass
                still_on_login = password_visible and not url_changed

                if error_text and password_visible:
                    results["status"] = "FAIL"
                    results["error"] = f"Login failed: {{error_text}}"
                    results["details"].append("[FAIL] Login verification: error message detected on page")
                    results["details"].append(f"[INFO] Error message: {{error_text}}")
                elif still_on_login:
                    results["status"] = "FAIL"
                    results["error"] = "Login failed: still on the login page after submission. Credentials may be incorrect."
                    results["details"].append("[FAIL] Login verification: login form still visible and URL unchanged")
                elif url_changed:
                    results["details"].append(f"[PASS] Login verification: redirected to {{url_after_login}}")
                else:
                    results["details"].append("[PASS] Login verification: login form no longer visible")
            else:
                # For non-login tests, just wait for page to settle
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                page.wait_for_timeout(500)

            # Take screenshot (always, regardless of pass/fail)
            page.screenshot(path=screenshot_path)
            results["screenshot"] = screenshot_path
            results["details"].append("[PASS] Screenshot captured")

    except Exception as e:
        results["status"] = "FAIL"
        results["error"] = str(e) if isinstance(e, AssertionError) else f"{{type(e).__name__}}: {{str(e)}}"
        try:
            if "page" in dir() and page:
                page.screenshot(path=screenshot_path)
                results["screenshot"] = screenshot_path
        except Exception:
            pass
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass

    return results

if __name__ == "__main__":
    result = run_test()
    print(json.dumps(result, ensure_ascii=True))
'''
        return script
