# Hook payload fixtures

Recorded stdin payloads for kitt's hook handlers, one file per harness and
event. They are built from the documented schemas, not captured from a
live session (see docs/copilot-hooks.md for the citations):

- `claude-*.json`: Claude Code hooks reference (snake_case, `tool_input`
  as an object, `hook_event_name`).
- `copilot-*.json`: GitHub Copilot hooks reference, camelCase native
  payloads (`sessionId`, `timestamp` in Unix ms, `cwd`, `toolName`,
  `toolArgs` as a JSON *string*, `toolResult.textResultForLlm`,
  `transcriptPath`, `stopReason`).
- `copilot-vscode-*.json`: the snake_case "VS Code compatible" payload
  Copilot sends to hooks registered under a PascalCase event name (for
  example from `.claude/settings.json`); tool names are reported as the
  Claude names (`bash` -> `Bash`).
- `copilot-events.jsonl`: a Copilot session transcript in the
  `events.jsonl` shape third-party parsers report. GitHub does not
  document this format; the fixture is the inferred shape.

`cwd` and `transcriptPath` values are placeholders that tests replace.
