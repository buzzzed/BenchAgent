"""Find a Nemotron model on Nebius Token Factory that supports tool calling.

    python check_model.py              # list model ids containing "nemotron"
    python check_model.py <model-id>   # test whether that model returns tool_calls
"""
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
from openai import APIError, OpenAI

load_dotenv(Path(__file__).resolve().parent / ".env")
client = OpenAI(base_url="https://api.tokenfactory.nebius.com/v1/", api_key=os.environ["NEBIUS_API_KEY"])

GET_TEMP = {
    "type": "function",
    "function": {
        "name": "get_temp",
        "description": "Get the current temperature.",
        "parameters": {"type": "object", "properties": {}},
    },
}

if len(sys.argv) < 2:
    for model in client.models.list():
        if "nemotron" in model.id.lower():
            print(model.id)
else:
    model_id = sys.argv[1]
    try:
        response = client.chat.completions.create(
            model=model_id,
            messages=[{"role": "user", "content": "What's the temperature?"}],
            tools=[GET_TEMP],
        )
    except APIError as e:  # some models reject the tools parameter outright
        print(f"{model_id}: ERROR {e}")
        sys.exit(1)

    message = response.choices[0].message
    if message.tool_calls:
        print(f"{model_id}: TOOL CALLS OK ({message.tool_calls[0].function.name})")
    else:
        print(f"{model_id}: no tool calls. Replied: {message.content!r}")