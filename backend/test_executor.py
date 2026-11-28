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


ROWS_PAGE = """
<html><body>
  <div class="row"><span>Apples</span> <button class="add">Add</button></div>
  <div class="row"><span>Pears</span> <button class="add">Add</button></div>
  <div class="row"><span>Plums</span> <button class="add" data-test="add-plums">Add</button></div>
  <p>Total items: <span class="badge" id="count">0</span></p>
  <p>Price: $10.00</p>
  <script>
    let n = 0;
    document.querySelectorAll('.add').forEach(b => b.onclick = () => {
      b.closest('.row').dataset.added = 'yes';
      document.getElementById('count').textContent = ++n;
    });
  </script>
</body></html>
"""


def test_scout_gives_each_duplicate_button_a_unique_selector_and_context(tmp_path):
    from page_scout import scout_page

    page = tmp_path / "rows.html"
    page.write_text(ROWS_PAGE)
    result = scout_page(page.as_uri())
    buttons = {e["context"].split()[0]: e["selector"] for e in result["elements"] if e["role"] == "submit"}

    assert buttons == {
        "Apples": ":nth-match(button.add, 1)",
        "Pears": ":nth-match(button.add, 2)",
        "Plums": '[data-test="add-plums"]',
    }
    statuses = {e["selector"] for e in result["elements"] if e["role"] == "status"}
    assert "#count" in statuses


def test_nth_match_selector_clicks_the_right_row_and_short_text_is_exact(tmp_path, executor):
    page = tmp_path / "rows.html"
    page.write_text(ROWS_PAGE)
    ok = executor.execute_test([
        {"action": "open", "target": page.as_uri()},
        {"action": "click", "target": ":nth-match(button.add, 2)", "assertions": [
            {"type": "visible", "target": ".row[data-added='yes']:has-text('Pears')"},
            {"type": "contains_text", "target": "#count", "value": "1"},
        ]},
    ])
    assert ok["status"] == "PASS", ok

    # "0" appears inside "$10.00" but no element's whole text is "0" any more.
    bad = executor.execute_test([
        {"action": "open", "target": page.as_uri()},
        {"action": "click", "target": ":nth-match(button.add, 1)", "assertions": [
            {"type": "text_visible", "value": "0"},
        ]},
    ])
    assert bad["status"] == "FAIL"
