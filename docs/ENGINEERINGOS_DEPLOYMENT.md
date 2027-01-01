# EngineeringOS deployment notes

The first EngineeringOS foundation is merged into `main`. Follow-up dashboard and connector-observability work is on `codex/engineeringos-phase-b`. Install dependencies using the repository's normal development setup (`pip install -e ".[dev]"`). Existing SQLite files receive the additive EngineeringOS tables when `Store` initializes.

The pack is installed under `.claude/agents/`, `.claude/skills/`, `.claude/CLAUDE.md` and `.claude/settings.json`. The settings file contains the supplied hook fragment. The hook writes sanitized event metadata under `.aerora/`, which is ignored by Git. Start the CTO with `claude --agent aerora-cto` after confirming the configured Aerora MCP server is reachable.

The installed CLI reports version `2.1.358`. `claude mcp list` exceeded a 20-second check window, so live MCP discovery and tool identifier compatibility remain unverified. The `claude --help` output confirms the installed CLI accepts `--agent` and `--agents`; it does not prove that all pack definitions load.
