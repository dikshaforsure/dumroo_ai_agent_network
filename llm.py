"""Ask an AI model. If there is no AI right now, say so clearly, so that every program and page can show why.

The network's judge and the agents use this in the same way, but each asks for itself with its own prompt and model.
Any of the keys below is enough. With more keys, the next provider steps in when one is over its free limit.
"""
import copy
import json
import math
import os
import re
import sys
import threading
import time
from dataclasses import dataclass

import httpx

MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b")


@dataclass(frozen=True)
class Provider:
    key_name: str
    url: str
    models: tuple[str, ...]
    limit: tuple[str, int]  # what it calls the most tokens an answer may have, and the most it allows
    strict: bool = False    # can hold an answer to a JSON schema
    thinks: tuple[str, ...] = ()  # models that know `reasoning_effort`


PROVIDERS = (
    Provider("GROQ_API_KEY", "https://api.groq.com/openai/v1", MODELS, ("max_completion_tokens", 3500), True, MODELS[:2]),
    Provider("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai", ("gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
             ("max_tokens", 8000), thinks=("gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")),
    Provider("NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1", ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b"), ("max_tokens", 8000)),
)
STRONG = (MODELS[0], "gemini-3.6-flash", "nvidia/nemotron-3.5-super-vl-120b-a12b")  # the others are smaller and quicker
NO_KEY = "No AI is connected. Set a free key as GROQ_API_KEY, GEMINI_API_KEY or NVIDIA_API_KEY and start again"
USED_UP = "The AI has used up its free limit"
AWAY = "The AI service cannot be reached. Check the internet connection"
WRONG_KEY = "The AI service refused the key. Check"
USELESS = "The AI gave no usable answer"
BUSY = 20       # seconds until a model that was too busy is asked again
PATIENCE = 180  # seconds that one question may take, with all waiting


class NoAnswer(Exception):
    """The AI could not answer, with a reason."""


def is_missing(reason: str) -> bool:
    """Whether something ended because there was no AI, and not because of the work."""
    return any(words in reason for words in (NO_KEY, USED_UP, AWAY, WRONG_KEY, USELESS))


def for_people(text: str) -> str:
    """What a normal user reads. Which service, key or limit it was is only for the terminal and the admin."""
    if text == "The network was restarted":
        return "The app was restarted. Send your task again"
    if not is_missing(text):
        return text
    minutes = re.search(r"back in about (\d+) min", text)
    return "The AI is not available right now. Please try again " + (f"in about {minutes[1]} minute{'s' * (minutes[1] != '1')}" if minutes else "later")


class Llm:
    def __init__(self):
        self.slow: dict = {}  # until when a model that did not answer in time comes last
        self.last = threading.local()  # several judges share one of these
        self.keys = {p: key for p in PROVIDERS if (key := os.environ.get(p.key_name, "").strip())}
        self.waits: dict[tuple[Provider, str], float] = {}  # when a model that is over its limit may be asked again
        self.reason, self.back = ("", 0.0) if self.keys else (NO_KEY, math.inf)  # why there is no AI, and until when

    @property
    def answered(self) -> str:
        """The model behind the last answer in this thread."""
        return getattr(self.last, "model", "")

    def problem(self) -> str:
        """Why the AI cannot be used right now, or an empty text."""
        left = self.back - time.time()
        if left <= 0:
            return ""
        return self.reason + (f". It is back in about {math.ceil(left / 60)} min" if left < math.inf else "")

    def answer(self, model: str, messages: list[dict], schema: dict, avoid: str = "") -> dict:
        """An answer in a fixed form. The model to `avoid` may not step in when the wanted one has no time."""
        def body(provider):
            if provider.strict:
                return {"response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}}
            tool = {"type": "function", "function": {"name": "answer", "description": "Give your complete answer", "parameters": schema}}
            return {"tools": [tool], "tool_choice": "required"}

        def read(message):
            found = json.loads(message["tool_calls"][0]["function"]["arguments"] if message.get("tool_calls") else message["content"])
            if not _fits(found, schema):
                raise ValueError("not the wanted form")
            return found
        return self._ask(model, messages, body, "medium", read, avoid)

    def act(self, model: str, messages: list[dict], tools: list[dict]) -> dict:
        """The AI chooses one tool. Returns its name and arguments."""
        def read(message):
            call = message["tool_calls"][0]["function"]
            arguments = json.loads(call["arguments"] or "{}")
            if not isinstance(call["name"], str) or not isinstance(arguments, dict):
                raise ValueError("not a usable tool call")
            clean = json.dumps(arguments, ensure_ascii=False, allow_nan=False).encode("utf-8", "replace").decode()  # broken characters would stop the next request
            return {"name": call["name"], "arguments": json.loads(clean)}
        return self._ask(model, messages, lambda _: {"tools": tools, "tool_choice": "required"}, "low", read)

    def _ask(self, model: str, messages: list[dict], extra, effort: str, read, avoid: str = "") -> dict:
        """Ask the wanted model first. If it is over its limit or keeps failing, ask one of similar strength instead of waiting."""
        if not self.keys:
            raise NoAnswer(NO_KEY)
        routes = [(p, name) for p in self.keys for name in p.models if name != avoid]
        strong = model in STRONG or bool(avoid)  # A second opinion needs a strong model too.
        routes.sort(key=lambda route: (self.slow.get(route, 0) > time.time(), route[1] != model, (route[1] in STRONG) != strong))
        tries, end, reason = dict.fromkeys(routes, 0), time.time() + PATIENCE, USED_UP
        while time.time() < end:
            left = [route for route in routes if tries[route] < 3]
            free = [route for route in left if self.waits.get(route, 0) <= time.time()]
            if not free:
                soon = min((self.waits[route] for route in left), default=0)
                if not time.time() < soon <= min(end, time.time() + 90):
                    break  # Every model is over its daily limit or keeps failing.
                print(f"[AI] No model has time right now. Waiting {soon - time.time():.0f} seconds.", flush=True)
                time.sleep(max(0, soon - time.time()))
                continue
            route = provider, name = free[0]
            body = {"model": name, "temperature": 0.2, "stream": False, provider.limit[0]: provider.limit[1]} | _fit(provider, {"messages": messages} | extra(provider))
            if name in provider.thinks:
                body["reasoning_effort"] = effort
            tries[route] += 1
            try:
                reply = httpx.post(f"{provider.url}/chat/completions", timeout=40, headers={"Authorization": f"Bearer {self.keys[provider]}"}, json=body)
                if reply.status_code == 429:
                    tries[route] -= 1  # Waiting is not failing.
                    self.waits[route], reason = time.time() + _seconds(reply), USED_UP
                    continue
                if reply.status_code >= 400:
                    print(f"[AI] {name} refused the request ({reply.status_code}): {reply.text[:200]}", flush=True)
                    if reply.status_code == 404 or reply.status_code >= 500:  # This account cannot use this model, or it is too busy.
                        self.waits[route] = time.time() + (3600 if reply.status_code == 404 else BUSY)
                    if reply.status_code in (401, 403) or "API key" in reply.text:
                        reason = f"{WRONG_KEY} {provider.key_name}"
                        tries |= {r: 3 for r in routes if r[0] == provider}
                    else:
                        reason = USELESS
                    continue
                answer = read(reply.json()["choices"][0]["message"])
                self.last.model, self.back = name, 0.0
                return answer
            except httpx.TimeoutException:
                self.waits[route], self.slow[route], reason = time.time() + 60, time.time() + 600, AWAY  # Too busy. Ask the others first for a while.
            except httpx.HTTPError:
                reason = AWAY
            except (ValueError, KeyError, IndexError, TypeError):
                reason = USELESS
        later = [until for route, until in self.waits.items() if route in tries and until > time.time()]
        if not avoid:  # Another model may still be there for everybody else.
            self.reason, self.back = reason, min(later) if later else time.time() + 60
        raise NoAnswer(reason)


def _fit(provider: Provider, body: dict) -> dict:
    """Leave out what a provider does not know, and add what it insists on."""
    if provider.strict:
        return body
    body = copy.deepcopy(body)
    for tool in body.get("tools", []):
        _simplify(tool["function"]["parameters"])
    if "gemini" in provider.models[0]:  # It wants its own mark on every earlier tool call. This is the documented one for calls by other models.
        for call in (call for message in body["messages"] for call in message.get("tool_calls", [])):
            call["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
    return body


def _fits(value, schema: dict) -> bool:
    """Only some providers hold an answer to its form, so check it here. A wrong one is asked for again."""
    kinds = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int}
    if type(value) is not kinds[schema["type"]] or value not in schema.get("enum", [value]):
        return False
    if isinstance(value, dict):
        return all(name in value and _fits(value[name], inner) for name, inner in schema["properties"].items())
    return not isinstance(value, list) or all(_fits(item, schema["items"]) for item in value)


def _simplify(schema: dict) -> None:
    """Not every provider knows closed objects or lists of allowed numbers. The judge checks its numbers anyway."""
    schema.pop("additionalProperties", None)
    if schema.get("type") == "integer":
        schema.pop("enum", None)
    for inner in [*schema.get("properties", {}).values(), *([schema["items"]] if "items" in schema else [])]:
        _simplify(inner)


def _seconds(reply: httpx.Response) -> float:
    """How long to wait after a refusal. Most providers say it in a header, Gemini says it in its text."""
    header, text = reply.headers.get("retry-after", ""), reply.text
    if "PerDay" in text:
        return 3600
    found = re.fullmatch(r"\d+(\.\d+)?", header) or re.search(r'(?<="retryDelay": ")\d+(\.\d+)?', text)
    return float(found[0]) + 0.5 if found else 60


# AI text can contain characters that some Windows consoles cannot show. Printing them must never stop a program.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(errors="replace")
