"""
Assertions: what must be true after a step runs.

Assertions are plain data (never code), so they can be checked safely by the
executor and rendered as `expect(...)` lines in the generated script:

    {"type": "<type>", "target": "<css selector or ''>", "value": "<text>"}

Types:
    text_visible    -- `value` is visible somewhere on the page (values of
                       3 chars or less, or plain numbers, must match an
                       element's whole text)
    visible         -- element `target` is visible
    hidden          -- element `target` is hidden or absent
    contains_text   -- element `target` contains text `value`
    has_value       -- input `target` has value `value`
    url_contains    -- current URL contains `value`
    title_contains  -- page title contains `value`
"""
import re
from typing import Dict, List, Optional

ASSERTION_TYPES = {
    "text_visible": {"target": False, "value": True},
    "visible": {"target": True, "value": False},
    "hidden": {"target": True, "value": False},
    "contains_text": {"target": True, "value": True},
    "has_value": {"target": True, "value": True},
    "url_contains": {"target": False, "value": True},
    "title_contains": {"target": False, "value": True},
}


def validate_assertion(raw) -> Optional[Dict[str, str]]:
    """Return a clean assertion dict, or None if `raw` is not a valid one."""
    if not isinstance(raw, dict):
        return None
    a_type = str(raw.get("type") or "").strip().lower()
    spec = ASSERTION_TYPES.get(a_type)
    if not spec:
        return None
    target = str(raw.get("target") or "").strip()
    value = str(raw.get("value") if raw.get("value") is not None else "").strip()
    if spec["target"] and not target:
        return None
    if spec["value"] and not value:
        return None
    return {"type": a_type, "target": target if spec["target"] else "", "value": value}


def describe_assertion(a: Dict[str, str]) -> str:
    t, target, value = a["type"], a.get("target", ""), a.get("value", "")
    return {
        "text_visible": f'text "{value}" is visible',
        "visible": f"{target} is visible",
        "hidden": f"{target} is hidden",
        "contains_text": f'{target} contains "{value}"',
        "has_value": f'{target} has value "{value}"',
        "url_contains": f'URL contains "{value}"',
        "title_contains": f'title contains "{value}"',
    }.get(t, t)


_QUOTED = re.compile(r"""["'“‘]([^"'”’]+)["'”’]""")


class AssertionGenerator:
    """
    Conservative rule-based assertions from a step's natural-language
    `expected` field. It only produces an assertion when the expectation
    quotes the exact text to look for, e.g.:

        "The page shows 'Products'"        -> text_visible "Products"
        "Redirected to a URL with '/home'" -> url_contains "/home"
        "Title should be 'Dashboard'"      -> title_contains "Dashboard"

    Anything vaguer is left to the LLM generator.
    """

    def generate_assertions(self, parsed_step: Dict) -> List[Dict[str, str]]:
        expected = parsed_step.get("expected")
        if not expected or not isinstance(expected, str):
            return []

        quoted = _QUOTED.findall(expected)
        if not quoted:
            return []
        text = quoted[-1].strip()
        lower = expected.lower()

        if "url" in lower or "redirect" in lower:
            a = {"type": "url_contains", "value": text}
        elif "title" in lower:
            a = {"type": "title_contains", "value": text}
        else:
            a = {"type": "text_visible", "value": text}
        valid = validate_assertion(a)
        return [valid] if valid else []


def enrich_steps(steps: List[Dict], rule_gen=None, llm_gen=None) -> List[Dict]:
    """
    Attach validated assertions to each step: keep any the parser already
    produced, otherwise try the rule-based generator, then the LLM one.
    """
    rule_gen = rule_gen or AssertionGenerator()
    enriched = []
    for step in steps:
        new_step = dict(step)
        assertions = [a for a in map(validate_assertion, step.get("assertions") or []) if a]

        if not assertions and step.get("expected"):
            try:
                assertions = rule_gen.generate_assertions(new_step)
            except Exception as e:
                print(f"   Rule-based assertion error: {e}")
        if not assertions and step.get("expected") and llm_gen is not None:
            try:
                assertions = [a for a in map(validate_assertion, llm_gen.generate_assertions(new_step)) if a]
            except Exception as e:
                print(f"   LLM assertion error: {e}")

        new_step["assertions"] = assertions
        enriched.append(new_step)
    return enriched
