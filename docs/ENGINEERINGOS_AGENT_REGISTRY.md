# EngineeringOS agent registry

`config/engineering-agents.json` lists 51 agents: the `aerora-cto` supervisor and 50 specialists. Each one has a definition in `.claude/agents/`, and they share 21 skills in `.claude/skills/`. `python scripts/validate_agent_pack.py` checks that these agree.

**A definition is not a running agent.** The Agents tab keeps these facts apart:

| Shown | Meaning |
|---|---|
| Ready | Aerora can start it now |
| Not available | It cannot be started, with the reason. For example, the agents are turned off |
| Working | It holds a task or a job now |
| Last success: Never | It has never finished a job in this database |

## Ways to run an agent

| Way | Who starts it | Identity |
|---|---|---|
| Aerora's own agents (`agents.py`) | A person, or automatic starts when they are on | Set by Aerora for that job |
| Claude Code session | A person | The token from the Agents tab, in `AERORA_TOKEN` for that session |

A subagent that the CTO starts inside Claude Code shares the CTO's session and token. It can therefore advise and prepare files, but it cannot claim a task as a specialist. Use one of the two ways above for work that must count as a specialist's.

The agents that existed before (board, firmware, CAD, test, certification and planning) still work, on the Jobs and limits tab.

## Who may do what

| | Create tasks | Do the work | Verify | Ask for a tool change | Approve or release |
|---|---|---|---|---|---|
| Person | Yes | Yes, by hand | Yes, if somebody else did the work | Yes | Yes |
| CTO | Yes, without a model budget | No | No | No | No |
| Specialist | No | Its own tasks | No | Yes, within its task | No |
| Independent verifier | No | Its own tasks | Yes, if assigned | No, while it reviews | No |

Only the CTO definition has the `Agent` tool. The validator fails if a specialist gets it.
