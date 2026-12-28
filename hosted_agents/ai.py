"""Asks an AI model. Any of the three keys is enough. With more keys, the next service steps in when one is over its limit."""
import json
import os
import time
import urllib.error
import urllib.request

SERVICES = (("GROQ_API_KEY", "https://api.groq.com/openai/v1", ("openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"), "max_completion_tokens", 3500),
            ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai", ("gemini-3.5-flash-lite", "gemini-3.6-flash"), "max_tokens", 8000),
            ("NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1", ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b"), "max_tokens", 8000))
PATIENCE = 100  # seconds for one answer. The network waits for two minutes


class NoAnswer(Exception):
    """No AI could answer right now."""


def choose(model: str, rules: str, request: str, actions: list[dict]) -> tuple[str, dict]:
    """The AI picks one action. Returns its name and what it filled in."""
    routes = [(os.environ[key].strip(), url, name, limit, most) for key, url, names, limit, most in SERVICES if os.environ.get(key, "").strip() for name in names]
    routes.sort(key=lambda route: route[2] != model)
    fields = {one["function"]["name"]: one["function"]["parameters"]["required"] for one in actions}
    end = time.time() + PATIENCE
    for key, url, name, limit, most in routes * 2:
        left = end - time.time()
        if left < 3:
            break
        strict = "groq" in url
        tools = actions if strict else [one | {"function": one["function"] | {"parameters": {k: v for k, v in one["function"]["parameters"].items() if k != "additionalProperties"}}} for one in actions]
        body = {"model": name, "temperature": 0.2, limit: most, "messages": [{"role": "system", "content": rules}, {"role": "user", "content": request}], "tools": tools, "tool_choice": "required"}
        try:
            asked = urllib.request.Request(f"{url}/chat/completions", json.dumps(body).encode(),
                                           {"Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": "hosted-agents"})
            with urllib.request.urlopen(asked, timeout=min(45, left)) as reply:
                call = json.load(reply)["choices"][0]["message"]["tool_calls"][0]["function"]
            given = json.loads(call["arguments"])
            if call["name"] in fields and all(isinstance(given.get(field), str) and given[field].strip() for field in fields[call["name"]]):
                return call["name"], {field: given[field] for field in fields[call["name"]]}
            print(f"{name} gave no usable answer", flush=True)
        except urllib.error.HTTPError as error:  # Over its limit, or it did not like the request. The next one may answer.
            print(f"{name} answered with error {error.code}", flush=True)
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as problem:
            print(f"{name} gave no usable answer: {type(problem).__name__}", flush=True)
    raise NoAnswer
