import json
from langchain_core.messages import HumanMessage, SystemMessage

import config
from llm_utils import parse_json_response

llm = config.get_llm(temperature=0)

SYSTEM_PROMPT = """
You are an instruction parser for an automated web testing system.
Your task:
- Convert a natural language test case into structured test commands.
- Output ONLY valid JSON.
- Do not explain anything.
- Do not add extra keys.
Allowed actions:
- open
- fill
- click
- assert
Output format:

[
{
"action": "<action>",
"params": { ... }
}
]
"""

def llm_parse_instruction(instruction):
    """
    Instruction Parsing Function
    This function sends the system prompt and user instruction to Gemini and handles all possible response formats
    returned by the model.
    """
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=instruction)
    ]
    response = llm.invoke(messages)
    return parse_json_response(response.content)


if __name__ == "__main__":
    test_case = """
    Open the login page.
    Enter username as admin.
    Enter password as 1234.
    Click the login button.
    """

    try:
        output = llm_parse_instruction(test_case)
        print(json.dumps(output, indent=2))
    except Exception as e:
        print(f"Error: {e}")