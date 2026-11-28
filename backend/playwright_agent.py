"""
Playwright Agent — LangGraph-based test automation pipeline.

Pipeline:  scout → parse → enrich → generate → execute

The 'scout' node navigates to the target URL first and extracts
the actual page structure (form fields, buttons, selectors).
This lets the 'parse' node provide the LLM with real selectors
instead of guessing.

All graph nodes are synchronous. The 'execute' node calls
PlaywrightExecutor.execute_test() which spawns a subprocess
(avoiding any asyncio / Windows event-loop issues).
"""
import json
from typing import List, Dict, Any, TypedDict

from langchain_core.messages import SystemMessage, HumanMessage
from langgraph.graph import StateGraph, END

import config
from llm_assertion_generator import LLMAssertionGenerator
from assertion_generator import AssertionGenerator
from playwright_executor import PlaywrightExecutor
from page_scout import scout_page
from llm_utils import parse_json_response
from codegen import (
    generate_playwright_python,
    normalize_steps,
    substitute_placeholders,
)

# ==================================================
# MODEL SETUP
# ==================================================

llm = config.get_llm(temperature=0)

assertion_gen_rule = AssertionGenerator()
assertion_gen_llm = LLMAssertionGenerator()
executor = PlaywrightExecutor(headless=config.HEADLESS, slow_mo=config.SLOW_MO_MS)

# ==================================================
# SYSTEM PROMPT
# ==================================================

SYSTEM_PROMPT = """
You are an instruction parser for an automated web testing system.
Convert the given natural language test case into structured test commands.

Output ONLY valid JSON.
No markdown.
No comments.
No explanation.

Allowed actions:
- open: { "target": "url", "value": "" }
- fill: { "target": "selector", "value": "text to type" }
- click: { "target": "selector", "value": "" }
- wait: { "target": "", "value": "milliseconds" }

Parameters:
- action: One of the allowed actions.
- target: The selector or URL.  Use EXACT CSS selectors from the page structure provided.
- value: The input text or wait time.
- expected: (Optional) Expected result description.

IMPORTANT RULES:
- Use the EXACT selectors from the page structure if provided.
- Do NOT invent selectors. Only use selectors that appear in the page elements list.
- Match fields by their "role" (username, password, email, phone, submit).
- For the submit/login button, use the selector from the element with role "submit".
- Values written like {{USERNAME}} or {{PASSWORD}} are placeholders. Copy them
  into "value" EXACTLY as written; never replace or guess them.

Output format:
[
  {
    "action": "<action>",
    "target": "<target>",
    "value": "<value>",
    "expected": "<optional expectation string>"
  }
]
"""

def parse_with_llm(instruction: str) -> List[Dict[str, Any]]:
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=instruction),
    ]
    response = llm.invoke(messages)
    return parse_json_response(response.content, expect=list)


def build_smart_instruction(user_input: str, scout_data: dict) -> str:
    """
    Combine the user's natural-language request with the actual
    page structure discovered by the scout, so the LLM uses real selectors.
    """
    if not scout_data or not scout_data.get("success"):
        # Fallback: just pass the original instruction
        return user_input

    elements = scout_data.get("elements", [])
    if not elements:
        return user_input

    # Build a structured description of the page elements
    element_descriptions = []
    for el in elements:
        role = el.get("role", "unknown")
        selector = el.get("selector", "")
        attrs = el.get("attributes", {})
        text = el.get("text", "")
        in_iframe = el.get("in_iframe", False)

        desc_parts = [f"  - Role: {role}, Selector: {selector}"]
        if text:
            desc_parts.append(f"    Text: {text}")
        if attrs.get("placeholder"):
            desc_parts.append(f"    Placeholder: {attrs['placeholder']}")
        if attrs.get("name"):
            desc_parts.append(f"    Name: {attrs['name']}")
        if in_iframe:
            desc_parts.append(f"    (Inside iframe: {el.get('frame_url', '')})")

        element_descriptions.append("\n".join(desc_parts))

    elements_block = "\n".join(element_descriptions)

    enhanced = f"""{user_input}

--- PAGE STRUCTURE (discovered by scouting the actual page) ---
Page title: {scout_data.get('page_title', '')}
Final URL: {scout_data.get('final_url', '')}

Available form elements on the page:
{elements_block}

IMPORTANT: Use the EXACT selectors listed above. Do NOT use generic selectors like #user-name unless they appear in the list above.
"""
    return enhanced

# ==================================================
# LANGGRAPH STATE
# ==================================================

class AgentState(TypedDict, total=False):
    user_input: str
    # Placeholder token -> real value (e.g. "{{PASSWORD}}" -> "s3cret").
    # Only the executor sees real values; the LLM and generated code don't.
    secrets: Dict[str, str]
    scout_data: Dict[str, Any]
    parsed_commands: List[Dict[str, Any]]
    generated_code: str
    execution_results: Dict[str, Any]

# ==================================================
# LANGGRAPH NODES  (all synchronous; each returns a partial state update)
# ==================================================

def scout_node(state: AgentState) -> dict:
    """Navigate to the target URL and extract form elements."""
    print("-> Scouting target page for form elements...")
    scout_data = {}

    url = ""
    for word in state["user_input"].split():
        if word.startswith(("http://", "https://")):
            url = word.rstrip(".,;!?")
            break

    if url:
        print(f"   Scouting URL: {url}")
        scout_data = scout_page(url)
        if scout_data.get("success"):
            print(f"   Found {len(scout_data.get('elements', []))} form element(s) on the page")
            for el in scout_data.get("elements", []):
                print(f"     - {el.get('role', '?'):10s} -> {el.get('selector', '?')}")
        else:
            print(f"   Scout warning: {scout_data.get('error', 'No elements found')}")
    else:
        print("   Could not extract URL from user input")

    return {"scout_data": scout_data}


def parse_node(state: AgentState) -> dict:
    """Parse user input + scout data into structured commands via LLM."""
    print("-> Parsing user input with page context...")
    try:
        enhanced_input = build_smart_instruction(
            state["user_input"], state.get("scout_data", {})
        )
        commands = normalize_steps(parse_with_llm(enhanced_input))
        error = None
    except Exception as e:
        print(f"   Parsing error: {e}")
        commands, error = [], f"Could not parse test steps: {e}"

    update = {"parsed_commands": commands}
    if error:
        update["execution_results"] = {
            "status": "FAIL", "error": error, "details": [f"[FAIL] {error}"],
        }
    return update


def enrich_node(state: AgentState) -> dict:
    print("-> Enriching commands with assertions...")
    enriched = []
    for cmd in state["parsed_commands"]:
        new_cmd = cmd.copy()
        assertions = []
        try:
            assertions = assertion_gen_rule.generate_assertions(new_cmd)
        except Exception as e:
            print(f"   Rule-Based Assertion Error: {e}")

        if not assertions and new_cmd.get("expected"):
            print(f"   Using LLM for expectation: {new_cmd.get('expected')}")
            try:
                assertions = assertion_gen_llm.generate_assertions(new_cmd)
            except Exception as e:
                print(f"   LLM Assertion Error: {e}")

        new_cmd["assertions"] = assertions
        enriched.append(new_cmd)
    return {"parsed_commands": enriched}


def generate_node(state: AgentState) -> dict:
    print("-> Generating Playwright code...")
    # Steps still hold placeholders here, so no secrets reach the code.
    return {"generated_code": generate_playwright_python(state["parsed_commands"])}


def execute_node(state: AgentState) -> dict:
    """Run Playwright via subprocess (no asyncio conflict)."""
    if not state["parsed_commands"]:
        return {}

    print("-> Executing test in browser (subprocess)...")
    try:
        steps = substitute_placeholders(
            state["parsed_commands"], state.get("secrets") or {}
        )
        login_url = next(
            (c.get("target", "") for c in steps if c.get("action") == "open"), ""
        )
        results = executor.execute_test(steps, login_url=login_url, is_login_test=True)
        print(f"   Execution Status: {results.get('status', 'UNKNOWN')}")
        if results.get("error"):
            print(f"   Error: {results['error']}")
    except Exception as e:
        print(f"   Execution Layer Error: {e}")
        results = {"status": "FAIL", "error": str(e), "details": [f"[FAIL] {e}"]}

    return {"execution_results": results}

# ==================================================
# GRAPH DEFINITION
# ==================================================

graph = StateGraph(AgentState)

graph.add_node("scout", scout_node)
graph.add_node("parse", parse_node)
graph.add_node("enrich", enrich_node)
graph.add_node("generate", generate_node)
graph.add_node("execute", execute_node)

graph.set_entry_point("scout")
graph.add_edge("scout", "parse")
graph.add_edge("parse", "enrich")
graph.add_edge("enrich", "generate")
graph.add_edge("generate", "execute")
graph.add_edge("execute", END)

app = graph.compile()

# ==================================================
# MAIN  (standalone usage)
# ==================================================

if __name__ == "__main__":
    test_case = """
    Open the login page at https://www.saucedemo.com/.
    Enter username as {{USERNAME}}.
    Enter password as {{PASSWORD}}.
    Click the login button.
    """

    print("Starting Agent...")
    result = app.invoke({
        "user_input": test_case,
        "secrets": {"{{USERNAME}}": "standard_user", "{{PASSWORD}}": "secret_sauce"},
        "scout_data": {},
        "parsed_commands": [],
        "generated_code": "",
        "execution_results": {},
    })

    print("\n============= GENERATED PLAYWRIGHT CODE ==============\n")
    print(result["generated_code"])
    print("\n============= EXECUTION RESULTS ==============\n")
    print(json.dumps(result["execution_results"], indent=2))
