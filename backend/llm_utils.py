"""Helpers for turning raw LLM responses into Python data."""
import json
import re
from typing import Any


def response_text(content: Any) -> str:
    """Flatten a LangChain message `content` (str, list of blocks, dict) to text."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return str(content.get("text", content))
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and "text" in block:
                parts.append(block["text"])
        return "".join(parts)
    return str(content)


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def parse_json_response(content: Any, expect: type = None) -> Any:
    """
    Parse JSON from an LLM response, tolerating markdown fences and
    surrounding prose. `expect` may be `list` or `dict` to require a type.
    """
    text = _FENCE_RE.sub("", response_text(content).strip()).strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
        # Fall back to the outermost [...] or {...} block.
        brackets = [("[", "]"), ("{", "}")]
        if expect is dict:
            brackets.reverse()
        for open_ch, close_ch in brackets:
            start, end = text.find(open_ch), text.rfind(close_ch)
            if start != -1 and end > start:
                try:
                    data = json.loads(text[start:end + 1])
                    break
                except json.JSONDecodeError:
                    continue
        if data is None:
            raise ValueError(f"LLM did not return valid JSON: {text[:200]!r}")

    if expect is not None and not isinstance(data, expect):
        raise ValueError(
            f"Expected JSON {expect.__name__}, got {type(data).__name__}"
        )
    return data
