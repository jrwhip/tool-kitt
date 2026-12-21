"""Harness adapter shared by kitt's Python hook handlers.

One handler serves both Claude Code and GitHub Copilot CLI. The two
harnesses send different stdin payloads and read different stdout
decision documents, so every handler normalizes its input here first and
asks this module how to phrase its output.

Payload shapes (see docs/copilot-hooks.md for citations):

* **Claude Code** (and Copilot's "VS Code-compatible" payload, which
  Copilot sends to hooks registered under a PascalCase event name, for
  example from ``.claude/settings.json``): snake_case keys,
  ``session_id``, ``transcript_path``, ``cwd``, ``tool_name``,
  ``tool_input`` (an object), ``hook_event_name``.
* **Copilot CLI native** (hooks registered under a camelCase event such
  as ``postToolUse`` in ``.github/hooks/*.json``): camelCase keys,
  ``sessionId``, ``timestamp`` (Unix ms), ``cwd``, ``toolName``,
  ``toolArgs`` (documented as a JSON *string*), ``toolResult``
  (``{resultType, textResultForLlm}``), ``transcriptPath``, ``prompt``.

``hook_event_name`` is present only in the snake_case shape, so its
presence wins; otherwise any camelCase-only key marks the payload as
Copilot-native.

Stdlib only: handlers run under whatever ``python3`` the harness finds.
This module lives beside the handlers and is imported by path (the
handler's own directory is ``sys.path[0]`` when it runs as a script).
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any, Literal

Harness = Literal["claude", "copilot"]

_COPILOT_ONLY_KEYS = frozenset(
    {
        "sessionId",
        "transcriptPath",
        "toolName",
        "toolArgs",
        "toolResult",
        "stopReason",
    }
)


@dataclass(frozen=True)
class HookPayload:
    """A hook payload, normalized across harnesses."""

    harness: Harness
    raw: dict[str, Any]
    session_id: str = ""
    cwd: str = ""
    transcript_path: str = ""
    tool_name: str = ""
    tool_input: dict[str, Any] = field(default_factory=dict)
    tool_result_text: str | None = None
    prompt: str | None = None


def detect_harness(payload: dict[str, Any]) -> Harness:
    """``copilot`` for Copilot's native camelCase payload, else ``claude``.

    Copilot's VS Code-compatible payload (snake_case, with
    ``hook_event_name``) is deliberately classified ``claude``: it is the
    Claude Code schema, and the handler should answer in Claude's format.
    """
    if "hook_event_name" in payload:
        return "claude"
    if _COPILOT_ONLY_KEYS & payload.keys():
        return "copilot"
    return "claude"


def _parse_tool_args(value: Any) -> dict[str, Any]:
    """``toolArgs`` is documented as a JSON string; accept an object too."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _result_text(result: Any, text_key: str) -> str | None:
    if isinstance(result, dict):
        text = result.get(text_key)
        if isinstance(text, str):
            return text
        return None
    if isinstance(result, str):
        return result
    return None


def normalize(payload: dict[str, Any]) -> HookPayload:
    """Normalize a raw payload of either shape."""
    harness = detect_harness(payload)
    if harness == "copilot":
        return HookPayload(
            harness="copilot",
            raw=payload,
            session_id=str(payload.get("sessionId") or ""),
            cwd=str(payload.get("cwd") or ""),
            transcript_path=str(payload.get("transcriptPath") or ""),
            tool_name=str(payload.get("toolName") or ""),
            tool_input=_parse_tool_args(payload.get("toolArgs")),
            tool_result_text=_result_text(payload.get("toolResult"), "textResultForLlm"),
            prompt=payload.get("prompt") if isinstance(payload.get("prompt"), str) else None,
        )
    tool_input = payload.get("tool_input")
    return HookPayload(
        harness="claude",
        raw=payload,
        session_id=str(payload.get("session_id") or ""),
        cwd=str(payload.get("cwd") or ""),
        transcript_path=str(payload.get("transcript_path") or ""),
        tool_name=str(payload.get("tool_name") or ""),
        tool_input=_parse_tool_args(tool_input),
        tool_result_text=_result_text(payload.get("tool_result"), "text_result_for_llm"),
        prompt=payload.get("prompt") if isinstance(payload.get("prompt"), str) else None,
    )


def load_payload(stream: Any = None) -> dict[str, Any]:
    """Read stdin as a JSON object; ``{}`` on anything else."""
    stream = sys.stdin if stream is None else stream
    try:
        data = json.load(stream)
    except (json.JSONDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def additional_context_output(harness: Harness, event: str, text: str) -> dict[str, Any]:
    """The document that injects ``text`` as non-blocking context.

    Claude Code nests it under ``hookSpecificOutput`` with the event name;
    Copilot reads a top-level ``additionalContext`` (documented for
    ``sessionStart``, ``subagentStart`` and ``postToolUse`` only).
    """
    if harness == "copilot":
        return {"additionalContext": text}
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def deny_output(harness: Harness, reason: str) -> dict[str, Any]:
    """The pre-tool-use document that denies the call and tells the model why.

    Claude Code nests the decision under ``hookSpecificOutput`` for
    ``PreToolUse``; Copilot reads a top-level ``permissionDecision`` with
    the ``permissionDecisionReason`` it requires on ``deny``. A handler
    that lets a call through prints nothing: an explicit ``allow`` would
    skip the harness's own permission prompt.
    """
    if harness == "copilot":
        return {"permissionDecision": "deny", "permissionDecisionReason": reason}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


# -- Copilot transcript (events.jsonl) -------------------------------------
#
# GitHub documents ``transcriptPath`` on agentStop but not the file's
# format. The shape below is the one third-party parsers of
# ~/.copilot/session-state/<id>/events.jsonl agree on (one JSON object per
# line, ``type`` plus a ``data`` object). Readers here are tolerant: an
# unrecognized line is skipped, never an error.

COPILOT_USER_MESSAGE = "user.message"
COPILOT_ASSISTANT_MESSAGE = "assistant.message"


def copilot_event_text(entry: dict[str, Any]) -> tuple[str, str] | None:
    """``(role, text)`` for a Copilot ``user.message``/``assistant.message``
    event line, else None."""
    kind = entry.get("type")
    if kind == COPILOT_USER_MESSAGE:
        role = "user"
    elif kind == COPILOT_ASSISTANT_MESSAGE:
        role = "assistant"
    else:
        return None
    data = entry.get("data")
    if not isinstance(data, dict):
        return None
    content = data.get("content")
    if isinstance(content, str):
        return role, content.strip()
    return None
