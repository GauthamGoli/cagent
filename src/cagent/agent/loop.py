"""The conversation loop: stream Claude's reply, run the tools it asks for, repeat until it answers."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from typing import Any

from cagent.agent.case import Case
from cagent.agent.prompt import system_blocks
from cagent.agent.tools import TOOLS, run_tool

MODEL = "claude-opus-5-5"
MAX_TOOL_ROUNDS = 12

STATUS = {
    "record_facts": "Updating your file",
    "compute_tax": "Running the numbers",
    "get_working": "Pulling up the working",
    "prepare_itr1": "Preparing your ITR-1",
}

NO_CREDENTIALS = (
    "I can't reach Claude from this computer yet. In a terminal, run `ant auth login` "
    "(or set ANTHROPIC_API_KEY), then restart `cagent ui`."
)


def panel(case: Case) -> dict:
    """What the side panel shows: the facts on file, the last computation, and the return."""
    return {"facts": case.facts, "profile": case.profile, "summary": case.summary,
            "itr1_ready": case.itr1 is not None}


def _dump(block: Any) -> dict:
    return block.model_dump(mode="json", exclude_none=True)


class CAAgent:
    def __init__(self, client=None, model: str = MODEL, today: date | None = None) -> None:
        self._client = client
        self.model = model
        self.today = today

    @property
    def client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def _stream(self, case: Case):
        return self.client.beta.messages.stream(
            model=self.model,
            max_tokens=16000,
            system=system_blocks(self.today or date.today()),
            tools=TOOLS,
            messages=case.messages,
            output_config={"effort": "medium"},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def turn(
        self, case: Case, text: str, attachments: list[dict] | None = None, names: list[str] | None = None
    ) -> Iterator[dict]:
        """Run one client message to completion, yielding events for the chat page.

        attachments: content blocks (document/image/text) built from the client's uploads.
        """
        files = names or [a.get("title") or a["type"] for a in attachments or []]
        content = [*(attachments or []), {"type": "text", "text": text or "(see attached)"}]
        case.messages.append({"role": "user", "content": content})
        start = len(case.messages)
        case.transcript.append({"role": "user", "text": text, "files": files})
        reply: list[str] = []

        try:
            for _ in range(MAX_TOOL_ROUNDS):
                yield {"t": "status", "v": "Thinking"}
                parts: list[str] = []
                json_retries = 0
                while True:
                    try:
                        with self._stream(case) as stream:
                            for event in stream:
                                if event.type == "text":
                                    parts.append(event.text)
                                    yield {"t": "text", "v": event.text}
                            final = stream.get_final_message()
                        break
                    except ValueError:  # tool input JSON the SDK could not parse; re-ask (bounded)
                        json_retries += 1
                        if json_retries > 2:
                            raise
                        parts = []
                        yield {"t": "reset"}

                if final.stop_reason == "refusal":
                    del case.messages[start - 1:]  # drop the declined turn so the conversation stays valid
                    msg = "I can't help with that one. Could you put it another way?"
                    reply = [msg]
                    yield {"t": "text", "v": msg}
                    break

                tool_uses = [b for b in final.content if b.type == "tool_use"]
                if final.stop_reason == "max_tokens":
                    # A cut-off tool call can't be run; keep the text and stop here.
                    kept = [b for b in final.content if b.type != "tool_use"]
                    case.messages.append({"role": "assistant", "content": [_dump(b) for b in kept] or
                                          [{"type": "text", "text": "…"}]})
                    reply.append("".join(parts))
                    break

                case.messages.append({"role": "assistant", "content": [_dump(b) for b in final.content]})
                if "".join(parts).strip():
                    reply.append("".join(parts))
                if not tool_uses:
                    break

                results = []
                for b in tool_uses:
                    yield {"t": "status", "v": STATUS.get(b.name, b.name)}
                    args = b.input if isinstance(b.input, dict) else {}
                    out, is_error = run_tool(case, b.name, args)
                    results.append({"type": "tool_result", "tool_use_id": b.id,
                                    "content": json.dumps(out, default=str), "is_error": is_error})
                case.messages.append({"role": "user", "content": results})
                yield {"t": "case", "v": panel(case)}
                if parts:
                    yield {"t": "text", "v": "\n\n"}
            else:
                reply.append("I've stopped here to check in with you. Shall I carry on?")
        except Exception as e:  # noqa: BLE001 - show API and credential problems in the chat
            msg = _friendly(e)
            reply.append(msg)
            yield {"t": "error", "v": msg}
            if len(case.messages) == start:  # nothing happened yet: forget the message so a retry is clean
                case.messages.pop()

        case.transcript.append({"role": "assistant", "text": "\n\n".join(r for r in reply if r.strip())})
        yield {"t": "case", "v": panel(case)}
        yield {"t": "done"}


def _friendly(e: Exception) -> str:
    try:
        import anthropic
    except ImportError:
        return "The Claude SDK isn't installed. Run `uv pip install -e '.[llm]'` and restart."
    if isinstance(e, anthropic.AuthenticationError | anthropic.PermissionDeniedError) or (
        isinstance(e, TypeError) and "auth" in str(e).lower()
    ):
        return NO_CREDENTIALS
    if isinstance(e, anthropic.RateLimitError | anthropic.InternalServerError | anthropic.APIConnectionError):
        return "I couldn't reach Claude just now. Please try again in a minute."
    if isinstance(e, anthropic.APIStatusError):
        return f"Claude returned an error ({e.status_code}): {e.message}"
    return f"Something went wrong on my side: {e}"
