"""
Instruction Processor — Parses natural language commands into
structured Playwright test steps using LLM.

Handles intent detection (add to cart, remove, navigate, fill, click, etc.),
entity extraction (product names, quantities, selectors), and maps
commands to executable Playwright actions.
"""
from typing import Dict, Any

from langchain_core.messages import SystemMessage, HumanMessage

import config
from llm_utils import parse_json_response
from codegen import normalize_steps

llm = config.get_llm(temperature=0)

# ==================================================
# SYSTEM PROMPT FOR INSTRUCTION PARSING
# ==================================================

INSTRUCTION_SYSTEM_PROMPT = """
You are an intelligent instruction parser for an automated web testing and interaction system.
Your job is to convert natural language commands into structured Playwright test steps.

You will receive:
1. A natural language instruction from the user (e.g., "Add 2 iPhones to cart")
2. The target website URL
3. Page structure data (form elements, buttons, links discovered by scouting the page)

Output ONLY valid JSON. No markdown. No comments. No explanation.

Allowed actions:
- open: Navigate to a URL. { "action": "open", "target": "<url>", "value": "" }
- click: Click an element. { "action": "click", "target": "<css-selector>", "value": "" }
- fill: Type into an input. { "action": "fill", "target": "<css-selector>", "value": "<text>" }
- wait: Wait for a duration. { "action": "wait", "target": "", "value": "<milliseconds>" }
- select: Select from dropdown. { "action": "select", "target": "<css-selector>", "value": "<option-value>" }
- scroll: Scroll the page. { "action": "scroll", "target": "<css-selector or empty>", "value": "<up|down>" }
- press: Press a keyboard key. { "action": "press", "target": "", "value": "<key-name like Enter, Tab, Escape>" }

IMPORTANT RULES:
1. Use EXACT selectors from the page structure if provided.
2. Do NOT invent selectors — only use selectors from the page elements list.
3. If a selector is not available, use descriptive text-based selectors like:
   - text="Button Text" (for clicking elements by their visible text)
   - [aria-label="description"] (for accessible elements)
4. For "add to cart" type actions, look for buttons containing text like "Add to Cart", "Buy", "Add".
5. If a quantity needs to be set, look for quantity input fields and fill them.
6. For product searches, look for search inputs and fill them, then submit.
7. Always include a wait step (500-1000ms) after navigation or important clicks.
8. Think step-by-step: navigate → find product → set quantity → add to cart.

VERIFICATION:
If the user asks to verify/check/confirm/ensure something (or the outcome of a
step is obvious and important, e.g. an item appears in the cart), add an
"assertions" array to the step after which it should hold:
  "assertions": [{"type": "<type>", "target": "<css selector or empty>", "value": "<text>"}]
Types: text_visible (value visible anywhere on the page), visible, hidden,
contains_text (target contains value), has_value (input target has value),
url_contains, title_contains. Use exact text that will literally appear.
- When the check is about a specific element (a cart badge, a counter, a
  message), prefer contains_text with that element's selector from the list.
- Only use text_visible for distinctive text. A bare number or a single short
  word is matched EXACTLY (the whole element text), so "1" will not match "10".

CHOOSING ELEMENTS:
- Several elements can share the same text (e.g. many "Add to cart" buttons).
  Use the "Near" text to pick the one for the product/row the user named and
  use THAT element's selector. Never use text="Add to cart" when it is ambiguous.

ALSO include an "intent" field in your response describing the detected intent.
Valid intents: navigate, search, add_to_cart, remove_from_cart, update_quantity,
clear_cart, fill_form, click_element, login, checkout, custom

Output format:
{
  "intent": "<detected_intent>",
  "description": "<human-readable description of what will be done>",
  "entities": {
    "product": "<product name if applicable>",
    "quantity": <quantity if applicable>,
    "action_type": "<specific action type>"
  },
  "steps": [
    {
      "action": "<action>",
      "target": "<target>",
      "value": "<value>",
      "description": "<human-readable step description>",
      "assertions": []
    }
  ]
}
"""


def parse_instruction(instruction: str, url: str, scout_data: dict = None) -> Dict[str, Any]:
    """
    Parse a natural language instruction into structured test steps.

    Args:
        instruction: Natural language command (e.g., "Add 2 iPhones to cart")
        url: Target website URL
        scout_data: Optional page structure data from scouting

    Returns:
        Dict with intent, description, entities, and steps
    """
    # Build context message with page structure
    context_parts = [
        f"Target URL: {url}",
        f"User instruction: {instruction}",
    ]

    if scout_data and scout_data.get("success"):
        elements = scout_data.get("elements", [])
        if elements:
            element_descriptions = []
            for el in elements:
                role = el.get("role", "unknown")
                selector = el.get("selector", "")
                text = el.get("text", "")
                attrs = el.get("attributes", {})
                desc = f"  - Role: {role}, Selector: {selector}"
                if text:
                    desc += f", Text: {text}"
                if attrs.get("placeholder"):
                    desc += f", Placeholder: {attrs['placeholder']}"
                if el.get("context"):
                    desc += f", Near: {el['context']}"
                element_descriptions.append(desc)

            context_parts.append(
                "\n--- PAGE STRUCTURE (discovered by scouting) ---\n"
                f"Page title: {scout_data.get('page_title', '')}\n"
                f"Elements:\n" + "\n".join(element_descriptions)
            )
    else:
        context_parts.append(
            "\nNote: No page structure data available. Use general web selectors "
            "and text-based selectors where possible."
        )

    user_message = "\n\n".join(context_parts)

    messages = [
        SystemMessage(content=INSTRUCTION_SYSTEM_PROMPT),
        HumanMessage(content=user_message),
    ]

    try:
        response = llm.invoke(messages)
        parsed = parse_json_response(response.content, expect=dict)

        # Validate structure
        if "steps" not in parsed:
            raise ValueError("LLM response missing 'steps' field")

        return {
            "success": True,
            "intent": parsed.get("intent", "custom"),
            "description": parsed.get("description", "Executing instruction"),
            "entities": parsed.get("entities", {}),
            "steps": normalize_steps(parsed.get("steps", [])),
        }

    except Exception as e:
        return {
            "success": False,
            "intent": "error",
            "description": f"Failed to parse instruction: {str(e)}",
            "entities": {},
            "steps": [],
            "error": str(e),
        }


def validate_instruction(instruction: str) -> dict:
    """
    Quick validation of user instruction before processing.

    Returns:
        Dict with is_valid flag and optional error message.
    """
    if not instruction or not instruction.strip():
        return {
            "is_valid": False,
            "error": "Instruction cannot be empty."
        }

    if len(instruction.strip()) < 5:
        return {
            "is_valid": False,
            "error": "Instruction is too short. Please provide more detail."
        }

    if len(instruction) > 2000:
        return {
            "is_valid": False,
            "error": "Instruction is too long. Please keep it under 2000 characters."
        }

    return {"is_valid": True}


# Kept here for backwards compatibility; the list lives in examples.py.
from examples import EXAMPLE_COMMANDS  # noqa: E402,F401
