"""
Step helpers shared by the API and the agent:

* normalising LLM-produced steps into something the executor can run,
* replacing credential placeholders so secrets never go to the LLM,
* rendering steps as a standalone Playwright script for display/export.
"""
import re
from typing import Dict, Iterable, List, Optional

SUPPORTED_ACTIONS = {"open", "fill", "click", "wait", "select", "scroll", "press"}

DEFAULT_WAIT_MS = 1000
MAX_WAIT_MS = 30000


def parse_wait_ms(value) -> int:
    """Turn '1000', 1000, '1.5s', '500ms' or junk into a bounded int of ms."""
    if isinstance(value, (int, float)):
        ms = int(value)
    else:
        match = re.search(r"(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds?)?", str(value or ""))
        if not match:
            return DEFAULT_WAIT_MS
        number, unit = float(match.group(1)), (match.group(2) or "ms")
        ms = int(number * 1000) if unit.startswith("s") else int(number)
    return max(0, min(ms, MAX_WAIT_MS))


def normalize_steps(steps: Iterable[Dict]) -> List[Dict]:
    """Keep only well-formed, supported steps with string fields."""
    normalized = []
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        action = str(step.get("action") or "").strip().lower()
        if action not in SUPPORTED_ACTIONS:
            continue
        clean = dict(step)
        clean["action"] = action
        clean["target"] = "" if step.get("target") is None else str(step["target"])
        clean["value"] = "" if step.get("value") is None else str(step["value"])
        if action == "wait":
            clean["value"] = str(parse_wait_ms(clean["value"]))
        normalized.append(clean)
    return normalized


def substitute_placeholders(steps: List[Dict], secrets: Dict[str, str]) -> List[Dict]:
    """Replace placeholder tokens such as {{PASSWORD}} with their real values."""
    if not secrets:
        return steps
    result = []
    for step in steps:
        new_step = dict(step)
        for key in ("target", "value"):
            text = new_step.get(key)
            if isinstance(text, str):
                for token, real in secrets.items():
                    text = text.replace(token, real)
                new_step[key] = text
        result.append(new_step)
    return result


def generate_playwright_python(
    steps: List[Dict],
    masked: Optional[Dict[str, str]] = None,
    func_name: str = "run_test",
) -> str:
    """
    Render steps as a runnable sync-Playwright script.

    All strings go through repr() so quotes in selectors or values can't
    break the generated code. `masked` maps values that must not appear in
    the output (e.g. a password) to the placeholder text shown instead.
    """
    masked = masked or {}

    def lit(text) -> str:
        text = "" if text is None else str(text)
        for secret, shown in masked.items():
            if secret:
                text = text.replace(secret, shown)
        return repr(text)

    lines = [
        "from playwright.sync_api import sync_playwright",
        "",
        "",
        f"def {func_name}():",
        "    with sync_playwright() as p:",
        "        browser = p.chromium.launch(headless=False)",
        "        page = browser.new_page()",
        "",
    ]

    for step in steps:
        action = step.get("action")
        target = step.get("target", "")
        value = step.get("value", "")
        desc = step.get("description")
        if desc:
            lines.append(f"        # {' '.join(str(desc).split())}")

        if action == "open":
            lines.append(f"        page.goto({lit(target)})")
        elif action == "fill":
            lines.append(f"        page.locator({lit(target)}).first.fill({lit(value)})")
        elif action == "click":
            lines.append(f"        page.locator({lit(target)}).first.click()")
        elif action == "select":
            lines.append(f"        page.locator({lit(target)}).first.select_option({lit(value)})")
        elif action == "wait":
            lines.append(f"        page.wait_for_timeout({parse_wait_ms(value)})")
        elif action == "scroll":
            delta = -300 if value == "up" else 300
            if target:
                lines.append(
                    f"        page.locator({lit(target)}).first.evaluate('el => el.scrollBy(0, {delta})')"
                )
            else:
                lines.append(f"        page.mouse.wheel(0, {delta})")
        elif action == "press":
            lines.append(f"        page.keyboard.press({lit(value or 'Enter')})")
        else:
            continue

        for assertion in step.get("assertions") or []:
            lines.append(f"        # expected: {' '.join(str(assertion).split())}")
        lines.append("")

    lines += [
        "        browser.close()",
        "",
        "",
        "if __name__ == '__main__':",
        f"    {func_name}()",
        "",
    ]
    return "\n".join(lines)
