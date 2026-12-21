"""The conversation loop: get the model's reply, run the tools it asks for, repeat until it answers."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date

from cagent.agent.backends import BackendError, make_backend
from cagent.agent.case import Case
from cagent.agent.prompt import system_text
from cagent.agent.tools import run_tool

MAX_TOOL_ROUNDS = 12

STATUS = {
    "record_facts": "Updating your file",
    "compute_tax": "Running the numbers",
    "get_working": "Pulling up the working",
    "prepare_itr1": "Preparing your ITR-1",
}


def panel(case: Case) -> dict:
    """What the side panel shows: the facts on file, the last computation, and the return."""
    return {"facts": case.facts, "profile": case.profile, "summary": case.summary,
            "itr1_ready": case.itr1 is not None}


class CAAgent:
    def __init__(self, backend=None, today: date | None = None) -> None:
        self._backend = backend
        self.today = today

    @property
    def backend(self):
        if self._backend is None:
            self._backend = make_backend()
        return self._backend

    def _start_message(self, case: Case, text: str) -> str:
        """If the case was started with another provider, carry the file over in words."""
        key = f"{self.backend.name}:{self.backend.model}"
        if case.backend == key:
            return text
        carried = ""
        if case.messages and (case.facts or case.profile):
            carried = ("[Note for the CA: we switched systems mid-conversation. The client's file so far: "
                       + json.dumps({"facts": case.facts, "profile_fields": sorted(case.profile)}) + "]\n\n")
        case.messages = []
        case.backend = key
        return carried + text

    def turn(
        self, case: Case, text: str, attachments: list[dict] | None = None, names: list[str] | None = None
    ) -> Iterator[dict]:
        """Run one client message to completion, yielding events for the chat page.

        attachments: provider-neutral attachments from uploads.to_attachment.
        """
        backend = self.backend
        case.transcript.append({"role": "user", "text": text, "files": names or []})
        prompt = self._start_message(case, text)
        case.messages.append(backend.user_message(prompt, attachments or []))
        start = len(case.messages)
        system = system_text(self.today or date.today())
        reply: list[str] = []

        try:
            for _ in range(MAX_TOOL_ROUNDS):
                yield {"t": "status", "v": "Thinking"}
                call = backend.call(system, case.messages)
                parts: list[str] = []
                while True:
                    try:
                        delta = next(call)
                    except StopIteration as done:
                        result = done.value
                        break
                    parts.append(delta)
                    yield {"t": "text", "v": delta}

                if result.stop == "refusal":
                    del case.messages[start - 1:]  # drop the declined turn so the conversation stays valid
                    msg = "I can't help with that one. Could you put it another way?"
                    reply = [msg]
                    yield {"t": "text", "v": msg}
                    break

                case.messages.append(result.message)
                if result.text.strip():
                    reply.append(result.text)
                if result.stop != "tool":
                    break

                results = []
                for c in result.tool_calls:
                    yield {"t": "status", "v": STATUS.get(c.name, c.name)}
                    out, is_error = run_tool(case, c.name, c.args)
                    results.append((c, out, is_error))
                case.messages.extend(backend.tool_results(results))
                yield {"t": "case", "v": panel(case)}
                if parts:
                    yield {"t": "text", "v": "\n\n"}
            else:
                reply.append("I've stopped here to check in with you. Shall I carry on?")
        except BackendError as e:
            reply.append(str(e))
            yield {"t": "error", "v": str(e)}
            if len(case.messages) == start:  # nothing happened yet: forget the message so a retry is clean
                case.messages.pop()
        except Exception as e:  # noqa: BLE001 - show unexpected problems in the chat, not a dead page
            msg = f"Something went wrong on my side: {type(e).__name__}: {e}"
            reply.append(msg)
            yield {"t": "error", "v": msg}
            if len(case.messages) == start:
                case.messages.pop()

        case.transcript.append({"role": "assistant", "text": "\n\n".join(r for r in reply if r.strip())})
        yield {"t": "case", "v": panel(case)}
        yield {"t": "done"}
