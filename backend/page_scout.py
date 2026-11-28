"""
Page Scout — navigates to a URL in a subprocess and extracts
the login form structure (inputs, buttons, links) so the LLM
can determine the correct selectors for any website.
"""
import os
import sys
import json
import subprocess
import tempfile


def scout_page(url: str, timeout: int = 30000) -> dict:
    """
    Navigate to a URL and extract all form-related elements.

    Returns a dict with:
      - success: bool
      - html_snippet: str  (relevant form HTML)
      - elements: list     (structured input/button data)
      - page_title: str
      - final_url: str
      - error: str | None
    """
    script = _build_scout_script(url, timeout)

    tmp_script = None
    try:
        tmp_script = tempfile.NamedTemporaryFile(
            mode='w', suffix='.py', delete=False,
            encoding='utf-8'
        )
        tmp_script.write(script)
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
            timeout=timeout // 1000 + 20,
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env
        )

        stdout = proc.stdout.strip()

        if proc.returncode == 0 and stdout:
            for line in reversed(stdout.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        return json.loads(line)
                    except json.JSONDecodeError:
                        continue

        return {
            "success": False,
            "error": proc.stderr.strip() or "Scout failed to produce output",
            "html_snippet": "",
            "elements": [],
            "page_title": "",
            "final_url": url
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"Scout timed out after {timeout // 1000 + 20}s",
            "html_snippet": "",
            "elements": [],
            "page_title": "",
            "final_url": url
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "html_snippet": "",
            "elements": [],
            "page_title": "",
            "final_url": url
        }
    finally:
        if tmp_script and os.path.exists(tmp_script.name):
            try:
                os.unlink(tmp_script.name)
            except Exception:
                pass


def _build_scout_script(url: str, timeout: int) -> str:
    return f'''# -*- coding: utf-8 -*-
import json
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

def scout():
    from playwright.sync_api import sync_playwright

    url = {repr(url)}
    result = {{
        "success": False,
        "html_snippet": "",
        "elements": [],
        "page_title": "",
        "final_url": url,
        "error": None
    }}

    browser = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={{"width": 1280, "height": 720}})
            page = context.new_page()
            page.set_default_timeout({timeout})

            page.goto(url, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            page.wait_for_timeout(2000)

            result["page_title"] = page.title()
            result["final_url"] = page.url

            # ---- Try to find elements in main page first ----
            elements = extract_form_elements(page)

            # ---- If nothing found, check iframes ----
            if not elements:
                for frame in page.frames:
                    if frame == page.main_frame:
                        continue
                    try:
                        frame_elements = extract_form_elements(frame)
                        if frame_elements:
                            elements = frame_elements
                            # Mark that these are inside an iframe
                            for el in elements:
                                el["in_iframe"] = True
                                el["frame_url"] = frame.url
                            break
                    except Exception:
                        continue

            result["elements"] = elements

            # Build a concise HTML snippet for the LLM
            snippet_parts = []
            for el in elements:
                attrs = " ".join(f'{{k}}="{{v}}"' for k, v in el.get("attributes", {{}}).items() if v)
                tag = el.get("tag", "input")
                snippet_parts.append(f"<{{tag}} {{attrs}} />")

            result["html_snippet"] = "\\n".join(snippet_parts)
            result["success"] = len(elements) > 0

    except Exception as e:
        result["error"] = f"{{type(e).__name__}}: {{str(e)}}"
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass

    return result


def extract_form_elements(page_or_frame):
    """Extract all input, button, and submit elements from a page or frame."""
    elements = []

    # Collect input fields (including search)
    inputs = page_or_frame.query_selector_all(
        "input[type='text'], input[type='email'], input[type='password'], "
        "input[type='tel'], input[type='number'], input[type='submit'], "
        "input[type='search'], input:not([type]), textarea, "
        "[role='searchbox'], [role='textbox'], [contenteditable='true']"
    )
    for el in inputs:
        try:
            if not el.is_visible():
                continue
            attrs = {{}}
            for attr in ["id", "name", "type", "placeholder", "class", "aria-label", "autocomplete", "role", "title"] + TEST_ATTRS:
                val = el.get_attribute(attr)
                if val:
                    attrs[attr] = val
            input_type = attrs.get("type", "text")
            elements.append({{
                "tag": "input",
                "role": classify_input(attrs),
                "attributes": attrs,
                "selector": unique_selector(page_or_frame, el, build_selector(el, attrs)),
                "input_type": input_type
            }})
        except Exception:
            continue

    # Collect buttons (expanded selectors)
    buttons = page_or_frame.query_selector_all(
        "button, input[type='submit'], [role='button'], a.btn, a.login-btn, "
        "a[href*='login'], a[href*='signin'], a[href*='cart'], "
        "[type='submit'], button[type='submit'], "
        "a[href*='checkout'], [data-action]"
    )
    for el in buttons:
        try:
            if not el.is_visible():
                continue
            attrs = {{}}
            for attr in ["id", "name", "type", "class", "aria-label", "value", "title", "href"] + TEST_ATTRS:
                val = el.get_attribute(attr)
                if val:
                    attrs[attr] = val
            text = el.inner_text().strip()[:50]
            tag_name = el.evaluate("el => el.tagName.toLowerCase()")
            elements.append({{
                "tag": tag_name,
                "role": "submit",
                "attributes": attrs,
                "text": text,
                "context": nearby_text(el),
                "selector": unique_selector(page_or_frame, el, build_selector(el, attrs, is_button=True, tag=tag_name)),
                "input_type": "button"
            }})
        except Exception:
            continue

    # Collect select dropdowns
    selects = page_or_frame.query_selector_all("select")
    for el in selects:
        try:
            if not el.is_visible():
                continue
            attrs = {{}}
            for attr in ["id", "name", "class", "aria-label"] + TEST_ATTRS:
                val = el.get_attribute(attr)
                if val:
                    attrs[attr] = val
            elements.append({{
                "tag": "select",
                "role": "dropdown",
                "attributes": attrs,
                "selector": build_selector(el, attrs),
                "input_type": "select"
            }})
        except Exception:
            continue

    # Collect important links (navigation)
    links = page_or_frame.query_selector_all(
        "a[href*='cart'], a[href*='account'], a[href*='profile'], "
        "a[href*='wishlist'], a[href*='order']"
    )
    for el in links:
        try:
            if not el.is_visible():
                continue
            attrs = {{}}
            for attr in ["id", "href", "class", "aria-label", "title"] + TEST_ATTRS:
                val = el.get_attribute(attr)
                if val:
                    attrs[attr] = val
            text = el.inner_text().strip()[:50]
            elements.append({{
                "tag": "a",
                "role": "link",
                "attributes": attrs,
                "text": text,
                "context": nearby_text(el),
                "selector": unique_selector(page_or_frame, el, build_selector(el, attrs)),
                "input_type": "link"
            }})
        except Exception:
            continue

    # Collect status/info elements that checks may target (cart badges,
    # messages, totals, headings). Kept short so the LLM prompt stays small.
    status_nodes = page_or_frame.query_selector_all(
        "h1, h2, [role='status'], [role='alert'], [class*='badge'], [class*='count'], "
        "[class*='total'], [class*='message'], [class*='alert'], [class*='error'], "
        "[class*='success'], [class*='title'], [id*='message'], [id*='flash']"
    )
    status_count = 0
    for el in status_nodes:
        if status_count >= 25:
            break
        try:
            if not el.is_visible():
                continue
            tag_name = el.evaluate("el => el.tagName.toLowerCase()")
            if tag_name in ("input", "button", "select", "textarea", "a", "form", "body", "html"):
                continue
            text = " ".join(el.inner_text().split())
            if not text or len(text) > 80:
                continue
            attrs = {{}}
            for attr in ["id", "class", "role"] + TEST_ATTRS:
                val = el.get_attribute(attr)
                if val:
                    attrs[attr] = val
            selector = build_selector(el, attrs, tag=tag_name)
            if not selector:
                continue
            elements.append({{
                "tag": tag_name,
                "role": "status",
                "attributes": attrs,
                "text": text,
                "selector": unique_selector(page_or_frame, el, selector),
                "input_type": "text"
            }})
            status_count += 1
        except Exception:
            continue

    # Drop duplicates (e.g. input[type=submit] matches both inputs and buttons).
    seen, unique = set(), []
    for item in elements:
        key = (item.get("selector"), item.get("role") == "status")
        if item.get("selector") and key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


TEST_ATTRS = ["data-testid", "data-test", "data-test-id", "data-qa", "data-cy"]


def nearby_text(el):
    """Text of the closest ancestor that says more than the element itself
    (e.g. the product name next to an "Add to cart" button)."""
    try:
        return el.evaluate(
            """el => {{
                const own = (el.innerText || el.value || "").trim();
                let node = el.parentElement;
                for (let i = 0; node && i < 4; i++, node = node.parentElement) {{
                    const t = (node.innerText || "").replace(/\\s+/g, " ").trim();
                    if (t.length > own.length + 2) return t.slice(0, 100);
                }}
                return "";
            }}"""
        )
    except Exception:
        return ""


def unique_selector(page_or_frame, el, selector):
    """If `selector` matches several elements, return a Playwright
    :nth-match() selector that picks exactly this one."""
    if not selector:
        return selector
    try:
        matches = page_or_frame.query_selector_all(selector)
        if len(matches) <= 1 or len(matches) > 50:
            return selector
        for i, other in enumerate(matches):
            if el.evaluate("(a, b) => a === b", other):
                return f":nth-match({{selector}}, {{i + 1}})"
    except Exception:
        pass
    return selector


def classify_input(attrs):
    """Guess if an input is for username, password, email, phone, or search."""
    input_type = (attrs.get("type") or "").lower()
    name = (attrs.get("name") or "").lower()
    placeholder = (attrs.get("placeholder") or "").lower()
    autocomplete = (attrs.get("autocomplete") or "").lower()
    aria_label = (attrs.get("aria-label") or "").lower()
    role = (attrs.get("role") or "").lower()
    title = (attrs.get("title") or "").lower()
    all_text = f"{{name}} {{placeholder}} {{autocomplete}} {{aria_label}} {{role}} {{title}}"

    if input_type == "password":
        return "password"
    if input_type == "search" or role == "searchbox" or any(kw in all_text for kw in ["search", "find", "query", "lookup"]):
        return "search"
    if any(kw in all_text for kw in ["email", "e-mail", "mail"]):
        return "email"
    if any(kw in all_text for kw in ["phone", "mobile", "tel", "cell"]):
        return "phone"
    if any(kw in all_text for kw in ["user", "login", "account", "id", "name"]):
        return "username"
    if input_type == "text" or input_type == "":
        return "text"    # generic text field
    return "unknown"


import re

_SIMPLE_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def _q(value):
    """Quote a value for use inside a CSS attribute selector."""
    return json.dumps(str(value), ensure_ascii=False)


def build_selector(el, attrs, is_button=False, tag=None):
    """Build the best CSS selector for an element."""
    # Prefer ID (fall back to [id=...] for IDs that aren't valid CSS identifiers)
    if attrs.get("id"):
        el_id = attrs["id"]
        return f"#{{el_id}}" if _SIMPLE_ID.match(el_id) else f"[id={{_q(el_id)}}]"
    # Then test attributes (data-testid, data-test, data-qa, data-cy, ...)
    for test_attr in TEST_ATTRS:
        if attrs.get(test_attr):
            return f"[{{test_attr}}={{_q(attrs[test_attr])}}]"
    # Then name
    if attrs.get("name"):
        tag = "input" if not is_button else "*"
        return f"{{tag}}[name={{_q(attrs['name'])}}]"
    # Then type + placeholder
    if attrs.get("placeholder"):
        return f"input[placeholder={{_q(attrs['placeholder'])}}]"
    # Fallback: try aria-label
    if attrs.get("aria-label"):
        return f"[aria-label={{_q(attrs['aria-label'])}}]"
    # Fallback: for buttons/submit inputs, use value attribute
    if attrs.get("value") and is_button:
        return f"input[value={{_q(attrs['value'])}}]"
    # Fallback: for submit inputs, use type
    if attrs.get("type") == "submit":
        return "input[type='submit']"
    # Fallback: first valid class name, qualified by tag
    if attrs.get("class"):
        classes = [c for c in attrs["class"].split() if _SIMPLE_ID.match(c)]
        if classes:
            return f"{{tag or ('button' if is_button else 'input')}}.{{classes[0]}}"
    return ""


if __name__ == "__main__":
    res = scout()
    print(json.dumps(res, ensure_ascii=True))
'''
