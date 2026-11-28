"""
Browser tests for PlaywrightExecutor, using small local HTML pages.

Run with:  cd backend && pytest test_executor.py
(needs Playwright's Chromium: `playwright install chromium`)
"""
import pytest

from playwright_executor import PlaywrightExecutor

COUNTER_PAGE = """
<html><head><title>Shop</title></head><body>
  <button id="add" onclick="n.textContent = +n.textContent + 1">Add to cart</button>
  <span id="n">0</span>
  <input id="q">
</body></html>
"""

LOGIN_PAGE = """
<html><head><title>Login</title></head><body>
<form onsubmit="event.preventDefault();
                if (pw.value === 'ok') { location = 'home.html' } else { err.style.display = 'block' }">
  <input id="user"><input id="pw" type="password"><button id="go">Log in</button>
  <div id="err" class="error" style="display:none">Invalid credentials</div>
</form></body></html>
"""

# A successful landing page that also has a generic alert (cookie banner).
HOME_PAGE = '<html><body><div role="alert">We use cookies</div><h1>Welcome</h1></body></html>'


@pytest.fixture
def site(tmp_path):
    (tmp_path / "counter.html").write_text(COUNTER_PAGE)
    (tmp_path / "login.html").write_text(LOGIN_PAGE)
    (tmp_path / "home.html").write_text(HOME_PAGE)
    return lambda name: (tmp_path / name).as_uri()


@pytest.fixture
def executor():
    return PlaywrightExecutor(headless=True, slow_mo=0, timeout=10000)


def test_click_happens_once_and_checks_pass(site, executor):
    result = executor.execute_test([
        {"action": "open", "target": site("counter.html")},
        {"action": "click", "target": "#add", "assertions": [
            {"type": "contains_text", "target": "#n", "value": "1"},
            {"type": "title_contains", "value": "Shop"},
        ]},
        {"action": "fill", "target": "#q", "value": "laptop", "assertions": [
            {"type": "has_value", "target": "#q", "value": "laptop"},
        ]},
    ])
    assert result["status"] == "PASS", result
    assert "[PASS] Check: #n contains \"1\"" in result["details"]


def test_failed_check_fails_the_test(site, executor):
    result = executor.execute_test([
        {"action": "open", "target": site("counter.html")},
        {"action": "click", "target": "#add", "assertions": [
            {"type": "text_visible", "value": "Order confirmed"},
        ]},
    ])
    assert result["status"] == "FAIL"
    assert "Order confirmed" in result["error"]
    assert '[FAIL] Check: text "Order confirmed" is visible' in result["details"]


def test_missing_element_fails_instead_of_clicking_something_else(site, executor):
    result = executor.execute_test([
        {"action": "open", "target": site("counter.html")},
        {"action": "click", "target": "#submit-login-button"},
    ])
    assert result["status"] == "FAIL"
    assert "Element not found" in result["error"]


def _login(site, executor, password):
    return executor.execute_test([
        {"action": "open", "target": site("login.html")},
        {"action": "fill", "target": "#user", "value": "alice"},
        {"action": "fill", "target": "#pw", "value": password},
        {"action": "click", "target": "#go"},
    ], login_url=site("login.html"), is_login_test=True)


def test_login_success_with_alert_banner_passes(site, executor):
    result = _login(site, executor, "ok")
    assert result["status"] == "PASS", result


def test_login_with_wrong_password_fails(site, executor):
    result = _login(site, executor, "wrong")
    assert result["status"] == "FAIL"
    assert "Invalid credentials" in result["error"]
