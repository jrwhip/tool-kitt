# Skill usage telemetry

KITT no longer counts skill use itself. On 2026-12-08 the Claude Code skill-usage hook, its registration command, the `skill_usage_report` and `pin_skill` MCP tools, the `kitt skill-usage` CLI and the sidecar module behind them were retired (see `catalog/artifacts.yaml`, role `skill-usage-telemetry` in `catalog/roles.yaml`).

## Claude Code: `/skill-doctor`

Claude Code's built-in `/skill-doctor` (v2.1.252 and later) reports each skill's context cost and how often it is invoked, and flags skills that are never invoked. That covers what the kitt hook did, from data Claude Code already has, with nothing to register per project. KITT's extra lifecycle labels (`stale`, `archived`) and pinning did not justify a second counter.

## Copilot CLI: no equivalent (pre-existing gap)

Copilot CLI has no built-in that counts skill invocations, and kitt never shipped one: the retired hook was Claude Code-only from the start. Copilot's `agentStop` hook and its `events.jsonl` transcript would make a counter buildable, but what a native skill invocation looks like in that transcript has never been verified on a real session, and a counter that silently returns zero is worse than a stated gap. Retiring the kitt hook therefore changes nothing on Copilot. The role registry states the gap: `skill-usage-telemetry` resolves to docs text on Copilot.

## Reading usage numbers, wherever they come from

**Zero means unobserved, not unused.** Counts cover only the sessions and harness that produced them. A skill read as a plain file by an agent, or used on Copilot, registers nothing. Any retirement decision made on usage numbers must treat absence of data as absence of data.
