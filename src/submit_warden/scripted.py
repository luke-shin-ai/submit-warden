"""A chat model that plays a fixed script, for wiring checks.

It is not a language model and every place that uses it says so: it returns
the tool calls a model would return, in order. What it proves is that the graph, the three
read tools, the judgement gate, the approval interrupt and the SQLite
checkpointer really run, without needing an API key in CI.
"""

from __future__ import annotations

from typing import Any, Callable

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedModel(BaseChatModel):
    """Calls `next_step` with the messages so far and returns its tool calls."""

    next_step: Callable[[list[Any]], list[dict[str, Any]]] = None  # type: ignore[assignment]
    calls: list[int] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN201
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN201
        tool_calls = self.next_step(list(messages))
        message = AIMessage(content="" if tool_calls else "끝났습니다.", tool_calls=tool_calls)
        self.calls.append(len(tool_calls))
        return ChatResult(generations=[ChatGeneration(message=message)])


def scripted_steps(judgment: dict[str, Any], contest_id: str, source: str) -> Callable[[list[Any]], list[dict[str, Any]]]:
    """The order the system prompt asks for: three reads, a judgement, an action."""
    steps: list[list[dict[str, Any]]] = [
        [{"name": "read_notice", "args": {"contest_id": contest_id, "notice_url": source}, "id": "c1"}],
        [{"name": "read_prior_state", "args": {"contest_id": contest_id}, "id": "c2"}],
        [{"name": "read_submission_status", "args": {"contest_id": contest_id}, "id": "c3"}],
        [{"name": "record_judgment", "args": {
            "action": judgment["action"],
            "reason": judgment["reason"],
            "quotes": judgment.get("quotes", ""),
            "unverified": ",".join(judgment.get("unverified") or []),
            "recheck_at": judgment.get("recheck_at") or "",
        }, "id": "c4"}],
    ]
    if judgment["action"] == "act":
        steps.append([{"name": "propose_action", "args": {
            "kind": judgment.get("kind") or "prepare_submission",
            "summary": judgment.get("summary") or "바뀐 요건으로 점검표를 다시 만듭니다.",
            "approved_evidence": judgment.get("evidence_sha256", ""),
        }, "id": "c5"}])

    def next_step(messages: list[Any]) -> list[dict[str, Any]]:
        done = sum(1 for message in messages if isinstance(message, ToolMessage))
        if done >= len(steps):
            return []
        return steps[done]

    return next_step


def tool_names(messages: list[Any]) -> list[str]:
    names: list[str] = []
    for message in messages:
        if isinstance(message, AIMessage):
            for call in getattr(message, "tool_calls", []) or []:
                names.append(call.get("name"))
    return names


def final_text(messages: list[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage) and message.content and not getattr(message, "tool_calls", None):
            return str(message.content)
    return ""


def is_human(message: Any) -> bool:
    return isinstance(message, HumanMessage)


def scripted_judgment(session) -> dict:
    """The verdict the written rules reach, shaped for `scripted_steps`."""
    judgment = session.policy_judgment()
    quotes = ""
    for conflict in judgment.get("conflicts") or []:
        for candidate in (conflict.get("quote_a", ""), conflict.get("quote_b", "")):
            if candidate and session._quote_seen(candidate):
                quotes = candidate
                break
        if quotes:
            break
    if not quotes:
        for entry in judgment.get("evidence") or []:
            candidate = entry.get("quote") or entry.get("after") or ""
            if candidate and session._quote_seen(candidate):
                quotes = candidate
                break
    judgment["quotes"] = quotes
    judgment["evidence_sha256"] = session.evidence_hash
    return judgment
