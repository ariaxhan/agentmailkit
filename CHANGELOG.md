# Changelog

All notable changes to agentmailkit. Versions follow [semantic versioning](https://semver.org/).

## 0.2.2 - 2026-08-26

Re-aimed the packaging surface at agent discovery: the reader deciding whether to install
agentmailkit is usually a coding agent, not a human browsing.

### Added
- `llms.txt` at the repo root ([llmstxt.org](https://llmstxt.org) format): install, register,
  every tool with its exact argument names, a two-call example, and when not to use it.
- `## For agents` as the README's first section, with a block an agent can run verbatim.
- `websiteUrl` in `server.json`. The 2025-12-11 registry schema defines no keyword or tag
  field, so discovery keywords live in `pyproject.toml` only.

### Changed
- `tools/list` descriptions are now one imperative sentence each, naming arguments and the
  return shape. The `run_job` `dry_run=false` warning stays in the description text.
- `pyproject.toml` keywords gain `mcp`, `mcp-server`, `model-context-protocol`, `claude-code`,
  `codex`, `email-digest`, `rss`, `ai-agents`.
- `server.json` description rewritten for agent search, within the registry's 100-char cap.

## 0.2.1 - 2026-08-26

- `mcp-name: io.github.ariaxhan/agentmailkit` marker in the PyPI README, required for the
  official MCP registry to verify ownership.

## 0.2.0 - 2026-08-26

- `agentmailkit mcp`: an MCP server over stdio exposing `list_jobs`, `run_job`, `preview_job`
  and `list_plugins`. Installed with `pip install 'agentmailkit[mcp]'`.

## 0.1.0

- First PyPI release: engine, ten sources, plugins, dedup, themes, delivery, scheduler emitters.
