"""
Fast unit tests: no browser, no network, no real API key.

Run with:  cd backend && pytest test_core.py
"""
import ast
import os

import pytest

# A dummy key lets the LLM modules import; every LLM call is faked below.
os.environ.setdefault("GOOGLE_API_KEY", "test-key")

from fastapi.testclient import TestClient  # noqa: E402

import codegen  # noqa: E402
import main  # noqa: E402
from llm_utils import parse_json_response  # noqa: E402


# ---------------------------------------------------------------- llm_utils

def test_parse_json_handles_fences_and_prose():
    assert parse_json_response('```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert parse_json_response('Sure! Here you go: {"steps": []} hope it helps', expect=dict) == {"steps": []}
    assert parse_json_response([{"type": "text", "text": '[1, 2]'}]) == [1, 2]


def test_parse_json_rejects_wrong_type_and_garbage():
    with pytest.raises(ValueError):
        parse_json_response('{"a": 1}', expect=list)
    with pytest.raises(ValueError):
        parse_json_response("no json here")


# ------------------------------------------------------------------ codegen

@pytest.mark.parametrize("raw, expected", [
    ("1000", 1000), (500, 500), ("2s", 2000), ("1.5 seconds", 1500),
    ("300ms", 300), ("soon", codegen.DEFAULT_WAIT_MS), ("999999", codegen.MAX_WAIT_MS),
])
def test_parse_wait_ms(raw, expected):
    assert codegen.parse_wait_ms(raw) == expected


def test_normalize_steps_drops_unknown_and_fixes_types():
    steps = codegen.normalize_steps([
        {"action": "CLICK", "target": "#go"},
        {"action": "hover", "target": "#x"},
        {"action": "wait", "value": "2s"},
        "not a dict",
        {"action": "fill", "target": "#q", "value": None},
    ])
    assert [s["action"] for s in steps] == ["click", "wait", "fill"]
    assert steps[1]["value"] == "2000"
    assert steps[2]["value"] == ""


def test_generated_code_is_valid_python_even_with_quotes():
    steps = [
        {"action": "open", "target": "https://example.com/?q='x'"},
        {"action": "fill", "target": "input[name='user']", "value": "O'Brien \"Bob\""},
        {"action": "click", "target": "text=\"Log in\""},
        {"action": "select", "target": "#size", "value": "L"},
        {"action": "scroll", "target": "", "value": "down"},
        {"action": "press", "target": "", "value": "Enter"},
        {"action": "wait", "target": "", "value": "oops"},
    ]
    code = codegen.generate_playwright_python(steps)
    tree = ast.parse(code)  # raises SyntaxError if quoting is broken
    literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)}
    assert "O'Brien \"Bob\"" in literals
    assert "input[name='user']" in literals


def test_generated_code_masks_secrets():
    steps = [{"action": "fill", "target": "#pw", "value": "hunter2"}]
    code = codegen.generate_playwright_python(steps, masked={"hunter2": "<PASSWORD>"})
    assert "hunter2" not in code
    assert "<PASSWORD>" in code


def test_substitute_placeholders():
    steps = [{"action": "fill", "target": "#u", "value": "{{USERNAME}}"}]
    out = codegen.substitute_placeholders(steps, {"{{USERNAME}}": "alice"})
    assert out[0]["value"] == "alice"
    assert steps[0]["value"] == "{{USERNAME}}"  # input not mutated


# ---------------------------------------------------------------------- API

client = TestClient(main.app)


def test_health():
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["api_key_configured"] is True


def test_example_commands_do_not_need_llm():
    assert client.get("/api/example-commands").json()["commands"]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "example.com", ""])
def test_rejects_non_http_urls(url):
    r = client.post("/api/run-test", json={"url": url, "username": "u", "password": "p"})
    assert r.status_code == 422
    r = client.post("/api/run-instruction", json={"url": url, "instruction": "click the button"})
    assert r.status_code == 422


def test_login_flow_never_sends_password_to_llm(monkeypatch):
    import playwright_agent

    seen_by_llm = []

    class FakeLLM:
        def invoke(self, messages):
            seen_by_llm.append("\n".join(m.content for m in messages))

            class R:
                content = (
                    '[{"action": "open", "target": "https://site.test/login", "value": ""},'
                    ' {"action": "fill", "target": "#user", "value": "{{USERNAME}}"},'
                    ' {"action": "fill", "target": "#pass", "value": "{{PASSWORD}}"},'
                    ' {"action": "click", "target": "#login", "value": ""}]'
                )
            return R()

    executed = {}

    def fake_execute(steps, login_url="", is_login_test=False):
        executed["steps"] = steps
        return {"status": "PASS", "error": None, "screenshot": None, "details": ["[PASS] ok"]}

    monkeypatch.setattr(playwright_agent, "llm", FakeLLM())
    monkeypatch.setattr(playwright_agent, "scout_page", lambda url: {"success": False})
    monkeypatch.setattr(playwright_agent.executor, "execute_test", fake_execute)

    r = client.post("/api/run-test", json={
        "url": "https://site.test/login", "username": "alice", "password": "S3cr3t!pw",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "PASS"

    # The LLM and the code shown to the user only ever see placeholders...
    assert all("S3cr3t!pw" not in text for text in seen_by_llm)
    assert "S3cr3t!pw" not in body["generated_code"]
    # ...while the browser receives the real values.
    values = [s["value"] for s in executed["steps"]]
    assert "alice" in values and "S3cr3t!pw" in values


def test_parse_failure_is_reported_not_executed(monkeypatch):
    import playwright_agent

    class BadLLM:
        def invoke(self, messages):
            class R:
                content = "I cannot help with that."
            return R()

    called = []
    monkeypatch.setattr(playwright_agent, "llm", BadLLM())
    monkeypatch.setattr(playwright_agent, "scout_page", lambda url: {"success": False})
    monkeypatch.setattr(playwright_agent.executor, "execute_test",
                        lambda *a, **k: called.append(1) or {})

    body = client.post("/api/run-test", json={
        "url": "https://site.test/login", "username": "u", "password": "p",
    }).json()
    assert body["status"] == "FAIL"
    assert "parse" in body["error"].lower()
    assert not called


# --------------------------------------------------------------- assertions

from assertion_generator import (  # noqa: E402
    AssertionGenerator, enrich_steps, validate_assertion,
)


def test_validate_assertion():
    assert validate_assertion({"type": "visible", "target": "#a"}) == {"type": "visible", "target": "#a", "value": ""}
    assert validate_assertion({"type": "visible"}) is None            # needs target
    assert validate_assertion({"type": "url_contains"}) is None       # needs value
    assert validate_assertion({"type": "exec", "value": "x"}) is None  # unknown type
    assert validate_assertion("expect(page).to_be_ok()") is None      # code strings rejected


@pytest.mark.parametrize("expected, assertion", [
    ("The page shows 'Products'", {"type": "text_visible", "target": "", "value": "Products"}),
    ("Redirected to a URL containing '/inventory'", {"type": "url_contains", "target": "", "value": "/inventory"}),
    ('Title should be "Dashboard"', {"type": "title_contains", "target": "", "value": "Dashboard"}),
])
def test_rule_based_assertions(expected, assertion):
    assert AssertionGenerator().generate_assertions({"expected": expected}) == [assertion]


def test_rule_based_ignores_vague_expectations():
    assert AssertionGenerator().generate_assertions({"expected": "login works"}) == []


def test_enrich_prefers_parser_assertions_and_falls_back_to_llm():
    class FakeLLMGen:
        def generate_assertions(self, step):
            return [{"type": "visible", "target": "#cart"}, {"type": "bogus"}]

    steps = enrich_steps([
        {"action": "click", "assertions": [{"type": "url_contains", "value": "/cart"}, {"type": "nope"}]},
        {"action": "click", "expected": "cart is shown"},
        {"action": "click"},
    ], llm_gen=FakeLLMGen())
    assert steps[0]["assertions"] == [{"type": "url_contains", "target": "", "value": "/cart"}]
    assert steps[1]["assertions"] == [{"type": "visible", "target": "#cart", "value": ""}]
    assert steps[2]["assertions"] == []


def test_generated_code_contains_real_expect_lines():
    code = codegen.generate_playwright_python([{
        "action": "click", "target": "#go", "value": "",
        "assertions": [
            {"type": "text_visible", "value": "It's done"},
            {"type": "url_contains", "value": "/home"},
            {"type": "contains_text", "target": "#n", "value": "1"},
        ],
    }])
    ast.parse(code)
    assert "expect(page.get_by_text(\"It's done\").first).to_be_visible()" in code
    assert "to_have_url(re.compile(re.escape('/home')))" in code


# -------------------------------------------------------------- screenshots

def test_prune_screenshots(tmp_path):
    import time
    from playwright_executor import prune_screenshots

    now = time.time()
    for i in range(5):
        f = tmp_path / f"result_{i}.png"
        f.write_bytes(b"x")
        os.utime(f, (now - i * 60, now - i * 60))   # result_0 is newest
    old = tmp_path / "result_old.png"
    old.write_bytes(b"x")
    os.utime(old, (now - 3 * 3600, now - 3 * 3600))
    (tmp_path / "keep_me.txt").write_text("not a screenshot")

    removed = prune_screenshots(str(tmp_path), keep=3, max_age_hours=1)
    assert removed == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "keep_me.txt", "result_0.png", "result_1.png", "result_2.png",
    ]
    # keep=0 still never deletes the newest file
    prune_screenshots(str(tmp_path), keep=0)
    assert (tmp_path / "result_0.png").exists()


def test_instruction_flow_passes_checks_to_executor(monkeypatch):
    import instruction_processor
    import page_scout
    import playwright_executor

    monkeypatch.setattr(page_scout, "scout_page", lambda url: {"success": False})
    monkeypatch.setattr(instruction_processor, "parse_instruction", lambda *a, **k: {
        "success": True, "intent": "add_to_cart", "description": "Add item", "entities": {},
        "steps": [{
            "action": "click", "target": "#add", "value": "",
            "assertions": [
                {"type": "contains_text", "target": ".badge", "value": "1"},
                {"type": "run_python", "value": "import os"},   # must be dropped
            ],
        }],
    })
    captured = {}

    def fake_execute(self, steps, login_url="", is_login_test=False):
        captured["steps"] = steps
        return {"status": "PASS", "error": None, "screenshot": None, "details": []}

    monkeypatch.setattr(playwright_executor.PlaywrightExecutor, "execute_test", fake_execute)

    body = client.post("/api/run-instruction", json={
        "url": "https://shop.test", "instruction": "add an item and verify the badge shows 1",
    }).json()
    assert body["status"] == "PASS"
    click = captured["steps"][1]  # step 0 is the auto-inserted "open"
    assert click["assertions"] == [{"type": "contains_text", "target": ".badge", "value": "1"}]
    assert "to_contain_text('1')" in body["generated_code"]
