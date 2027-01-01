# EngineeringOS architecture

```text
Human owner ── Aerora API/UI ── Store (SQLite + audit)
                    │
                    ├── EngineeringSupervisor (task/event/review state, in-process monitor)
                    ├── Agents (existing six-role LLM runner)
                    └── Hub (connector discovery, risk policy, approvals, runs)

Claude Code CTO session ── Aerora MCP gateway ── Aerora API ── same Store/Hub
          └── specialist subagents on demand; only CTO has Agent permission
```

The task/event foundation does not create a second LLM execution engine. Existing in-app `Agents` remain responsible for six built-in agent roles. Claude Code specialist definitions are prompt configurations invoked on demand. The persistent boundary between those agents and EngineeringOS task IDs, run records, heartbeats and artifact IDs remains to be built.

Task mutations are written in the same SQLite database and audit chain as Aerora records. Connector operations continue through `Hub` and existing human approval. The monitor follows the Aerora app lifecycle and records its heartbeat. There is still no specialist execution adapter, scheduler, or automatic artifact/revision lineage across connector calls.
