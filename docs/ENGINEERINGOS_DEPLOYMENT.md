# EngineeringOS deployment

## Run it

```bash
pip install -e ".[desktop,dev]"
```

```bash
aerora
```

Open **AI agents**. The database is upgraded on the first start. Copy `aerora.db` first if you may want to go back to an older version.

## Turn on agents

1. Sign in with `ant auth login`, or set `ANTHROPIC_API_KEY` for Aerora. `docs/SETUP.md` has the steps.
2. On **Jobs and limits**, set the limits for one job and one month, and turn the agents on.
3. Start the CTO on **Operations**, or a task's agent from the task.
4. Automatic starts are on the **Agents** tab. Leave them off until you have watched a few tasks.

## Use Claude Code

1. Install Aerora so that `aerora-agent` is on the PATH, and keep Aerora open.
2. Run `claude` in the repository once and approve the `aerora` MCP server.
3. Run `claude --agent aerora-cto`.
4. For a specialist, issue its token on the Agents tab, set `AERORA_TOKEN` in that terminal only, and run `claude --agent <name>`.

## Monitor while Aerora is closed

```bash
aerora-supervisor --workspace <repository>
```

On Windows, `scripts/install_engineeringos_supervisor_task.ps1` starts it at logon, and `scripts/uninstall_engineeringos_supervisor_task.ps1` removes that. It works only while the computer is on and the person is logged on.

## Go back

Close Aerora and the monitor, put the copy of `aerora.db` back, and check out the earlier revision.
