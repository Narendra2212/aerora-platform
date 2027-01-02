# Aerora EngineeringOS Agent Pack (engineering-only)

This package contains **51 agent definitions including one AI CTO supervisor**, 21 reusable engineering skills, MCP candidate research, and an event monitor.

## Scope
Engineering operation only. No HR, finance, sales, marketing, CRM, customer support or general company administration.

## Contents
- `.claude/agents/`: specialist agents and `aerora-cto`.
- `.claude/skills/`: reusable engineering workflows.
- `.claude/CLAUDE.md`: engineering rules and authority model.
- `.claude/settings.engineering.fragment.json`: hook fragment; merge with your existing settings rather than overwrite them.
- `scripts/engineering_agent_monitor.py`: sanitized hook-event logger and report.
- `config/engineering-agents.json`: agent manifest.
- `config/engineering-mcp-catalog.json`: open-source/official connector research and license notes.
- `docs/ENGINEERING_AGENT_ARCHITECTURE.md`: architecture and adoption plan.
- `PROMPT_CLAUDE_CODE_ENGINEERINGOS.md`: repository-specific implementation prompt.

## Installation (Windows PowerShell)
1. Back up your existing `aerora-platform` checkout and create a feature branch.
2. Copy the contents of this package into the repository root. Do not overwrite existing `.claude/CLAUDE.md` if present; merge it.
3. Merge `.claude/settings.engineering.fragment.json` into your existing `.claude/settings.json` under its `hooks` key. Do not replace existing hooks.
4. Ensure `python` is available to Claude Code hooks. If not, use the full interpreter path in the hook command.
5. Check the generated frontmatter and MCP tool names against the installed Claude Code version. In particular, verify the `mcp__aerora__...` names with `/mcp` or `claude mcp list` and remove any unavailable tool references.
6. Start the CTO as the primary agent:

```powershell
claude --agent aerora-cto
```

7. Ask it to audit the repository and validate which tools are available before delegating work.
8. Inspect the event log:

```powershell
python scripts/engineering_agent_monitor.py --report
```

To run the persistent task monitor outside the desktop application's lifetime, install the project and start `aerora-supervisor --workspace <repository>`. On Windows, register a per-user logon task and its restart policy with `scripts/install_engineeringos_supervisor_task.ps1`; remove it with `scripts/uninstall_engineeringos_supervisor_task.ps1`. The desktop monitor and standalone task share a database lock and take over when the other process exits.

An Aerora administrator can issue an agent-bound task token on the AI Agents page. It is shown once. Set `AERORA_TOKEN` to that value before launching a specialist session; task claim, heartbeat, event and evidence tools then act as that agent. The global CTO token cannot claim specialist tasks. Revoke a token on the AI Agents page if it is lost. The CTO's automatic subagent launch does not yet pass scoped tokens to children.

## Important runtime distinction
The pack provides role prompts and Claude Code lifecycle hooks. Aerora also provides a persistent task monitor and a separate supervisor command. The event logger records hook metadata only. Specialist task records can use agent-bound tokens. From the AI Agents page, an administrator can start eligible read-only workflow tasks using Aerora's existing Agents backend; each task uses an explicit connector allowlist and spend cap and produces evidence for independent review. The CTO does not automatically pass scoped tokens to Claude Code child agents. Write-risk tasks and steps requiring CAD, solver, firmware, PCB or HIL execution remain gated until the relevant tools and sessions are installed, connected and verified.

## MCP connection strategy
Use the single `aerora` MCP gateway from `.mcp.json`. Register new tool servers as Aerora connectors, and route them through `Hub` approvals and audit. Do not expose write-capable engineering MCPs directly to Claude Code as a shortcut.

## Important licensing note
Do a license/legal review before commercial adoption of any external project. The MCP catalog lists the license state known from current repository metadata, but it does not replace review of exact pinned commits/releases or proprietary vendor terms.

## Validation
Run:

```powershell
python scripts/validate_agent_pack.py
```

This checks agent manifest counts, required frontmatter keys, skill directories and JSON files. It does not validate Claude Code runtime tool discovery or actual software connectivity.
