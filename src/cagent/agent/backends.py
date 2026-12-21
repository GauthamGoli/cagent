"""Model backends for the CA agent.

A backend makes one model call over the conversation so far and reports what came back in a
neutral shape (text, tool calls, why it stopped). It also owns the message format of its provider,
so the conversation stored in a case is in that provider's format.

- OpenRouterBackend: any model on OpenRouter through its OpenAI-compatible API (default
  google/gemini-4-neon). Needs OPENROUTER_API_KEY.
- ClaudeBackend: Claude through the Anthropic SDK. Needs ANTHROPIC_API_KEY or `ant auth login`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

from cagent.agent.tools import TOOLS


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: str = "end"  # end | tool | length | refusal
    message: dict = field(default_factory=dict)  # the assistant turn to store, in provider format


class BackendError(Exception):
    """A problem worth showing to the client as is."""


# A call yields text deltas as it goes and returns the Reply.
Call = Generator[str, None, Reply]


class OpenRouterBackend:
    name = "openrouter"
    URL = "https://openrouter.ai/api/v1/chat/completions"
    DEFAULT_MODEL = "google/gemini-4-neon"

    def __init__(self, model: str | None = None, api_key: str | None = None, http=None) -> None:
        self.model = model or os.environ.get("CAGENT_MODEL") or self.DEFAULT_MODEL
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        self._http = http

    @property
    def http(self):
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=httpx.Timeout(300, connect=15))
        return self._http

    def user_message(self, text: str, attachments: list[dict]) -> dict:
        parts: list[dict] = []
        for a in attachments:
            if a["kind"] == "pdf":
                parts.append({"type": "file", "file": {
                    "filename": a["name"], "file_data": f"data:application/pdf;base64,{a['data']}"}})
            elif a["kind"] == "image":
                parts.append({"type": "image_url", "image_url": {"url": f"data:{a['media_type']};base64,{a['data']}"}})
            else:
                parts.append({"type": "text", "text": f"Attached file {a['name']}:\n\n{a['data']}"})
        parts.append({"type": "text", "text": text or "(see attached)"})
        return {"role": "user", "content": parts}

    def tool_results(self, results: list[tuple[ToolCall, dict, bool]]) -> list[dict]:
        return [{"role": "tool", "tool_call_id": c.id, "content": json.dumps(out, default=str)}
                for c, out, _ in results]

    def call(self, system: str, messages: list[dict]) -> Call:
        if not self.api_key:
            raise BackendError(
                "I can't reach the model yet. Create a key at openrouter.ai/keys, then in the terminal run "
                "`export OPENROUTER_API_KEY=...` and restart `cagent ui`."
            )
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "tools": [{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                for t in TOOLS],
            "max_tokens": 16000,
            "reasoning": {"effort": "medium"},
        }
        r = self.http.post(self.URL, json=body, headers={
            "Authorization": f"Bearer {self.api_key}",
            "X-Title": "CAgent",
        })
        if r.status_code != 200:
            raise BackendError(_openrouter_error(r))
        data = r.json()
        if "error" in data:
            raise BackendError(f"OpenRouter error: {data['error'].get('message', data['error'])}")
        choice = data["choices"][0]
        msg = choice["message"]
        text = msg.get("content") or ""
        if text:
            yield text
        calls = []
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_unparseable": tc["function"].get("arguments")}
            calls.append(ToolCall(tc["id"], tc["function"]["name"], args if isinstance(args, dict) else {}))
        finish = choice.get("finish_reason")
        stop = {"length": "length", "content_filter": "refusal"}.get(finish, "tool" if calls else "end")
        # Keep the assistant turn as returned, including reasoning_details, which some models
        # (Gemini among them) need back to continue after a tool call.
        stored = {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls", "reasoning_details")}
        stored.setdefault("role", "assistant")
        if stored.get("content") is None:
            stored["content"] = ""
        return Reply(text, calls, stop, stored)


def _openrouter_error(r) -> str:
    try:
        detail = r.json().get("error", {}).get("message", "")
    except ValueError:
        detail = r.text[:200]
    if r.status_code == 401:
        return "OpenRouter didn't accept the API key. Check OPENROUTER_API_KEY and restart `cagent ui`."
    if r.status_code == 402:
        return "Your OpenRouter account is out of credit. Top it up at openrouter.ai/credits and try again."
    if r.status_code in (429, 502, 503):
        return "The model is busy right now. Please try again in a minute."
    return f"OpenRouter returned an error ({r.status_code}): {detail}"


class ClaudeBackend:
    name = "claude"
    DEFAULT_MODEL = "claude-opus-5-5"

    def __init__(self, model: str | None = None, client=None) -> None:
        self.model = model or os.environ.get("CAGENT_MODEL") or self.DEFAULT_MODEL
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def user_message(self, text: str, attachments: list[dict]) -> dict:
        blocks: list[dict] = []
        for a in attachments:
            if a["kind"] == "pdf":
                blocks.append({"type": "document", "title": a["name"],
                               "source": {"type": "base64", "media_type": "application/pdf", "data": a["data"]}})
            elif a["kind"] == "image":
                blocks.append({"type": "image",
                               "source": {"type": "base64", "media_type": a["media_type"], "data": a["data"]}})
            else:
                blocks.append({"type": "document", "title": a["name"],
                               "source": {"type": "text", "media_type": "text/plain", "data": a["data"]}})
        blocks.append({"type": "text", "text": text or "(see attached)"})
        return {"role": "user", "content": blocks}

    def tool_results(self, results: list[tuple[ToolCall, dict, bool]]) -> list[dict]:
        return [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": json.dumps(out, default=str), "is_error": err}
            for c, out, err in results]}]

    def call(self, system: str, messages: list[dict]) -> Call:
        try:
            import anthropic
        except ImportError as e:
            raise BackendError("The Anthropic SDK isn't installed.") from e
        json_retries = 0
        while True:
            parts: list[str] = []
            try:
                with self.client.beta.messages.stream(
                    model=self.model,
                    max_tokens=16000,
                    system=system,
                    tools=TOOLS,
                    messages=messages,
                    output_config={"effort": "medium"},
                    cache_control={"type": "ephemeral"},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    for event in stream:
                        if event.type == "text":
                            parts.append(event.text)
                            yield event.text
                    final = stream.get_final_message()
                break
            except ValueError:  # tool input JSON the SDK could not parse; re-ask (bounded)
                json_retries += 1
                if json_retries > 2 or parts:
                    raise
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
                raise BackendError(
                    "I can't reach Claude from this computer yet. Run `ant auth login` (or set "
                    "ANTHROPIC_API_KEY), then restart `cagent ui`."
                ) from e
            except TypeError as e:
                if "auth" in str(e).lower():
                    raise BackendError("No Claude credentials found. Set ANTHROPIC_API_KEY or run "
                                       "`ant auth login`.") from e
                raise
        if final.stop_reason == "refusal":
            return Reply("".join(parts), [], "refusal", {})
        calls = [ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else {})
                 for b in final.content if b.type == "tool_use"]
        content: list[Any] = [b.model_dump(mode="json", exclude_none=True) for b in final.content]
        if final.stop_reason == "max_tokens":
            content = [b for b in content if b["type"] != "tool_use"] or [{"type": "text", "text": "…"}]
            return Reply("".join(parts), [], "length", {"role": "assistant", "content": content})
        return Reply("".join(parts), calls, "tool" if calls else "end", {"role": "assistant", "content": content})


def make_backend(provider: str | None = None, model: str | None = None):
    provider = (provider or os.environ.get("CAGENT_PROVIDER") or "openrouter").lower()
    if provider == "claude":
        return ClaudeBackend(model)
    if provider == "openrouter":
        return OpenRouterBackend(model)
    raise ValueError(f"Unknown provider {provider!r}; use openrouter or claude")
