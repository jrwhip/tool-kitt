"""
Conversion manifest for KITT.

Classifies commands and agents into tiers for multi-CLI conversion:
- Tier 1: No Claude references, convert as-is
- Tier 2: Path/file references only, convert with path replacement
- Tier 3: Claude-specific features, skip for other CLIs

Tier 3 is a ``{name: reason}`` dict rather than a bare list so every
exclusion carries its justification in data (a parity test enforces
non-empty reasons). Some tier-3 commands are additionally convertible
for a *specific* CLI (see :data:`CLI_EXTRA_CONVERTIBLE_COMMANDS`);
``is_convertible`` in :mod:`converters` consults that table when a
``cli`` argument is given.
"""

from __future__ import annotations

from typing import Literal, TypeAlias

ResourceType: TypeAlias = Literal["command", "agent"]

# Commands by tier (all use kitt- prefix)
COMMAND_TIERS: dict[str, list[str] | dict[str, str]] = {
    "tier1": [],
    "tier2": [],
    "tier3": {
        # Hook configurators. Tier 3 for the generic (Gemini) conversion:
        # their bodies are harness-specific registration instructions, and
        # Gemini has no kitt hook support. They DO convert for Copilot CLI
        # (see HOOK_CONFIGURE_COMMANDS below): each body carries
        # `{{harness:...}}` blocks with the Claude Code and the Copilot
        # instructions, and the configure scripts take `--harness copilot`.
        "kitt-configure-approval-guard": (
            "hook configurator: registers into .claude/settings.json "
            "(Claude Code) or .github/hooks/ (Copilot CLI); no Gemini hook "
            "support"
        ),
        "kitt-configure-capture-skill-hook": (
            "hook configurator: registers into .claude/settings.json "
            "(Claude Code) or .github/hooks/ (Copilot CLI); no Gemini hook "
            "support"
        ),
        "kitt-configure-git-guard": (
            "hook configurator: registers into .claude/settings.json "
            "(Claude Code) or .github/hooks/ (Copilot CLI); no Gemini hook "
            "support"
        ),
        "kitt-configure-prompt-log": (
            "hook configurator: registers into .claude/settings.json "
            "(Claude Code) or .github/hooks/ (Copilot CLI); no Gemini hook "
            "support"
        ),
        "kitt-configure-token-usage-hook": (
            "hook configurator: registers into .claude/settings.json "
            "(Claude Code) or .github/hooks/ (Copilot CLI); no Gemini hook "
            "support"
        ),
    },
}
"""Every live command is a tier-3 hook configurator today (convertible
for Copilot via :data:`CLI_EXTRA_CONVERTIBLE_COMMANDS`). The generic
tier-1/tier-2 commands (todos, planning, debugging, mental models,
auditor dispatchers) and the Skill-tool wrapper aliases were retired on
2026-12-08 (see catalog/artifacts.yaml); the tiers stay so a new
command lands in one."""

# Agents by tier (kitt- prefix, except vendored third-party agents)
AGENT_TIERS: dict[str, list[str] | dict[str, str]] = {
    "tier1": [
        # Vendored (Apache-2.0, modified) for Copilot CLI only, which has
        # no /simplify; the ledger ships it to copilot and not to claude.
        "code-simplifier",
        # Crew pack: convertible across all CLIs. The four role
        # agents are terminal workers (no subagent dispatch from
        # within); the orchestrator and evaluator dispatch other
        # agents. All use only Read / Write / Glob / Grep / Bash plus
        # MCP tools, which map cleanly to Copilot. The orchestrator's
        # `Task` tool maps to Copilot's canonical `agent` tool (alias
        # of `custom-agent`) per `to_copilot_agent`'s tool_map, giving
        # Copilot subagent parity with Claude / Gemini's Task-based
        # dispatch.
        "kitt-crew-scout",
        "kitt-crew-coder",
        "kitt-crew-tester",
        "kitt-crew-auditor",
        "kitt-crew-evaluator",
        # The designer uses the same tool surface as the other role
        # agents. It defaulted to tier 3 by omission, which silently
        # dropped it from the Copilot tree; listed explicitly now.
        "kitt-crew-designer",
    ],
    "tier2": [
        # Path references only (skill reference files under
        # `skills/...` or `.ai-cli/shared/skills/...`). Every name here
        # must be a catalog agent: tests/test_roles.py (T9) holds this
        # table against catalog/artifacts.yaml.
        "kitt-angular-perfectionist-reviewer",
        "kitt-angular-architect",
        "kitt-python-architect",
        "kitt-python-perfectionist-reviewer",
        "kitt-turbo-jam-architect",
        "kitt-turbo-jam-perfectionist-reviewer",
    ],
    "tier3": {
        # None currently - all agents are convertible
    },
}

# Skill-tool wrapper commands: command name -> the ROLE it wraps (see
# catalog/roles.yaml) plus a Copilot-appropriate description. On Claude
# these bodies call the Skill tool with ``{{role:<role>|ref:skill}}``; on
# Copilot the role's provider ships as a native skill, so
# ``to_copilot_skill`` rewrites the body to invoke
# ``{{role:<role>|invoke}}`` directly. Naming the role rather than the
# skill means a provider swap in roles.yaml retargets both harnesses.
# Each entry is ``{"role": ..., "description": ...}``; the description
# overrides the command's own frontmatter so Claude-specific wording does
# not leak into generated Copilot skills. Adding a wrapper is one entry
# here plus its tier-3 reason above.
#
# Empty since 2026-12-08: the five meta-authoring aliases were retired
# with the kitt-meta plugin. Skills are slash-invocable on both harnesses,
# so an alias command adds a second trigger surface and nothing else.
SKILL_WRAPPER_COMMANDS: dict[str, dict[str, str]] = {}

# Hook configurator commands. They ship to Copilot CLI as generated
# skills. Their bodies select per-harness instructions with
# ``{{harness:claude}}`` / ``{{harness:copilot}}`` blocks, so the generic
# Copilot path rewrite is NOT applied to them: the Copilot block already
# names Copilot's own paths, and a sentence that must say
# ``.claude/settings.json`` (Copilot reads it too) would otherwise be
# corrupted into ``.github/settings.json``.
HOOK_CONFIGURE_COMMANDS: frozenset[str] = frozenset(
    {
        "kitt-configure-approval-guard",
        "kitt-configure-capture-skill-hook",
        "kitt-configure-git-guard",
        "kitt-configure-prompt-log",
        "kitt-configure-token-usage-hook",
    }
)

NO_PATH_REWRITE_COMMANDS: frozenset[str] = HOOK_CONFIGURE_COMMANDS
"""Commands converted for Copilot without :func:`apply_path_replacements`."""

# Tier-3 commands that ARE convertible for a specific CLI, with the
# conversion handled by that CLI's converter (Copilot: skill-wrapper
# rewrite in ``to_copilot_skill``). ``is_convertible(name, "command",
# cli="copilot")`` consults this; the default (no ``cli``) preserves
# the original Gemini behavior of skipping all tier 3.
CLI_EXTRA_CONVERTIBLE_COMMANDS: dict[str, frozenset[str]] = {
    "copilot": frozenset(SKILL_WRAPPER_COMMANDS) | HOOK_CONFIGURE_COMMANDS,
}

# Commands installed as generated Copilot skills that should NOT be
# auto-selected by the model (``disable-model-invocation: true``).
# The rule: a command-skill is explicit-invocation-only when its value
# comes from the operator deliberately choosing it, not from topical
# relevance (an on-demand lens, an operator-triggered reset), and the
# skill wrappers, which alias skills that already carry their own
# auto-selection descriptions. Listed by name rather than derived from a
# prefix, so a rename cannot silently stop marking anything. The two
# operator-only commands (a decision-framework lens and a frustration
# reset) were retired on 2026-12-08.
EXPLICIT_INVOCATION_ONLY_COMMANDS: frozenset[str] = (
    frozenset(SKILL_WRAPPER_COMMANDS) | HOOK_CONFIGURE_COMMANDS
)
"""The hook configurators are here because registering a hook is an
operator decision (it changes what every later session does), never a
topical match the model should act on by itself."""

# Path replacements per CLI
PATH_REPLACEMENTS: dict[str, list[tuple[str, str]]] = {
    "gemini": [
        ("~/.claude/skills/", "~/.gemini/skills/"),
        ("~/.claude/commands/", "~/.gemini/commands/"),
        ("~/.claude/agents/", "~/.gemini/agents/"),
        ("~/.claude/", "~/.gemini/"),
        (".claude/skills/", ".gemini/skills/"),
        (".claude/commands/", ".gemini/commands/"),
        (".claude/agents/", ".gemini/agents/"),
        (".claude/", ".gemini/"),
        ("CLAUDE.md", "GEMINI.md"),
    ],
    # NOTE on ordering: replacements run sequentially, so the `~/...`
    # pairs must come before the bare `.claude/...` pairs (the former
    # contain the latter as substrings), and the generic `.claude/`
    # catch-all must come last among the `.claude` pairs.
    "copilot": [
        ("~/.claude/skills/", "~/.copilot/skills/"),
        # User-level commands install on Copilot as generated skills,
        # so command-path references point at the skills dir.
        ("~/.claude/commands/", "~/.copilot/skills/"),
        ("~/.claude/agents/", "~/.copilot/agents/"),
        ("~/.claude/", "~/.copilot/"),
        # Project-level `.claude/commands/` must survive unchanged:
        # whether Copilot reads project `.claude/commands/` is
        # unconfirmed either way, so the safest translation is none.
        # A bare identity pair would NOT protect it -- the later
        # generic `.claude/` rule would still rewrite it -- so it is
        # hidden behind a NUL sentinel and restored after the generic
        # rule has run. NUL cannot occur in catalog markdown, so the
        # sentinel is collision-free.
        (".claude/commands/", "\x00KITT-KEEP-CLAUDE-COMMANDS\x00"),
        (".claude/skills/", ".github/skills/"),
        (".claude/agents/", ".github/agents/"),
        (".claude/", ".github/"),
        ("\x00KITT-KEEP-CLAUDE-COMMANDS\x00", ".claude/commands/"),
        ("CLAUDE.md", ".github/copilot-instructions.md"),
    ],
}


def get_tier(name: str, resource_type: ResourceType) -> int:
    """Get tier for a resource (1, 2, or 3)."""
    tiers = COMMAND_TIERS if resource_type == "command" else AGENT_TIERS

    for tier_num, tier_name in [(1, "tier1"), (2, "tier2"), (3, "tier3")]:
        # tier1/tier2 are lists; tier3 is a {name: reason} dict.
        # ``in`` works uniformly (dict membership checks keys).
        if name in tiers[tier_name]:
            return tier_num

    # Default to tier 3 (skip) if not found
    return 3


def get_tier3_reason(name: str, resource_type: ResourceType) -> str | None:
    """Return the recorded reason a resource is tier 3, or None."""
    tiers = COMMAND_TIERS if resource_type == "command" else AGENT_TIERS
    tier3 = tiers["tier3"]
    if not isinstance(tier3, dict):
        # The tier tables above declare tier3 as {name: reason}; a bare
        # assert would vanish under ``python -O`` and let a malformed
        # table produce a silent None instead of naming the bug.
        raise TypeError(
            f"tier3 for {resource_type} must be a dict of name -> reason, "
            f"got {type(tier3).__name__}"
        )
    return tier3.get(name)


def get_convertible_commands() -> list[str]:
    """Get list of commands convertible for other CLIs (tier 1 + tier 2)."""
    return list(COMMAND_TIERS["tier1"]) + list(COMMAND_TIERS["tier2"])


def get_convertible_agents() -> list[str]:
    """Get list of agents convertible for other CLIs (tier 1 + tier 2)."""
    return list(AGENT_TIERS["tier1"]) + list(AGENT_TIERS["tier2"])


def apply_path_replacements(content: str, cli: str) -> str:
    """Apply path replacements for a target CLI."""
    if cli not in PATH_REPLACEMENTS:
        return content

    for old, new in PATH_REPLACEMENTS[cli]:
        content = content.replace(old, new)

    return content
