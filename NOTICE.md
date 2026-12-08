# Notices

This project is licensed under the MIT License (see `LICENSE`).

## Adapted material

Parts of the catalog were adapted from
[taches-cc-resources](https://github.com/glittercowboy/taches-cc-resources)
by Lex Christopherson, which is distributed under the MIT License:

```
MIT License

Copyright (c) 2025 Lex Christopherson

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The following catalog entry descends from that project. It has been
re-authored since, and the current text is this project's own.

- `_core` skill: `whats-next`.

Earlier releases carried more descendants of that project (the auditor
agents and commands, the todo, planning, debugging and mental-model
commands, the authoring skills and their command aliases). They were
retired on 2026-12-08; `catalog/artifacts.yaml` records each one.

## Vendored third-party material

### `code-simplifier` agent (Apache License 2.0)

`catalog/_core/agents/code-simplifier.md` is a copy of the
`code-simplifier` agent from Anthropic's
[claude-plugins-official](https://github.com/anthropics/claude-plugins-official)
repository (`plugins/code-simplifier/agents/code-simplifier.md`),
Copyright Anthropic, licensed under the Apache License, Version 2.0.
The full license text is at
`catalog/_core/data/third-party/code-simplifier/LICENSE` and ships with
the agent at `kitt-core/data/third-party/code-simplifier/LICENSE`.

**Modified.** kitt removed the `model: opus` frontmatter line, changed
the project-standards source from `CLAUDE.md` to the project's
agent-instructions file (`AGENTS.md`, `.github/copilot-instructions.md`,
or `CLAUDE.md`), and added a provenance comment at the top of the body.
kitt ships it to the GitHub Copilot CLI plugin tree only, because Copilot
CLI has no `/simplify`; Claude Code users have the built-in `/simplify`.
