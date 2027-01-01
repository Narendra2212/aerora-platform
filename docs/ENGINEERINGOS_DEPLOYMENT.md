# EngineeringOS deployment notes

The EngineeringOS foundation and Phase B dashboard/connector-observability work are merged into `main`. CTO read-only MCP task visibility is on `codex/engineeringos-phase-c`. Install dependencies using the repository's normal development setup (`pip install -e ".[dev]"`). Existing SQLite files receive the additive EngineeringOS tables when `Store` initializes.

The pack is installed under `.claude/agents/`, `.claude/skills/`, `.claude/CLAUDE.md` and `.claude/settings.json`. The settings file contains the supplied hook fragment. The hook writes sanitized event metadata under `.aerora/`, which is ignored by Git. Start the CTO with `claude --agent aerora-cto` after confirming the configured Aerora MCP server is reachable.

The installed CLI reports version `2.1.358`. `claude mcp list` exceeded a 20-second check window, so live MCP discovery and tool identifier compatibility remain unverified. The `claude --help` output confirms the installed CLI accepts `--agent` and `--agents`; it does not prove that all pack definitions load.
