from typing import Dict, List

from langchain_core.messages import HumanMessage

import config
from assertion_generator import ASSERTION_TYPES, validate_assertion
from llm_utils import parse_json_response


class LLMAssertionGenerator:
    """
    Uses Gemini to turn a natural-language expectation into structured
    assertions (see assertion_generator.py). The model returns JSON data,
    which is validated; its output is never executed as code.
    """

    def __init__(self):
        self.llm = config.get_llm(temperature=0)

    def generate_assertions(self, parsed_step: Dict) -> List[Dict[str, str]]:
        expected = parsed_step.get("expected")
        if not expected:
            return []

        prompt = self._build_prompt(
            parsed_step.get("action"), parsed_step.get("target"), expected
        )
        response = self.llm.invoke([HumanMessage(content=prompt)])
        data = parse_json_response(response.content, expect=list)
        return [a for a in map(validate_assertion, data) if a]

    def _build_prompt(self, action: str, target: str, expected: str) -> str:
        types = ", ".join(ASSERTION_TYPES)
        return f"""
You are a QA automation engineer. Convert the expected outcome of a browser
step into checks.

Step action: {action}
Step target: {target}
Expected outcome: {expected}

Return ONLY a JSON array (no markdown) of objects:
  {{"type": "<one of: {types}>", "target": "<css selector or empty>", "value": "<text>"}}

Type meanings:
- text_visible: "value" is visible somewhere on the page (target empty)
- visible / hidden: element "target" is visible / hidden
- contains_text: element "target" contains text "value"
- has_value: input "target" has value "value"
- url_contains: current URL contains "value" (target empty)
- title_contains: page title contains "value" (target empty)

Rules:
- Only use a CSS selector as "target" if it is the step target above or is
  stated in the expected outcome; otherwise prefer text_visible/url_contains.
- Use short, exact text fragments that will literally appear on the page.
- If the expectation is too vague to check, return [].
"""
