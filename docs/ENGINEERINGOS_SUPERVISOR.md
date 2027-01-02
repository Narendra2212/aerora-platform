# EngineeringOS supervisor

## What it does

Every 20 seconds, while it runs, the supervisor:

1. matches tasks with the tool calls that the Hub recorded;
2. marks expired leases and missed deadlines as `unknown`;
3. compares evidence and artifact files with their recorded checksums;
4. decides for each waiting task whether it is queued, blocked or waiting for input, and why;
5. assigns an independent reviewer to finished work;
6. updates workflow states and reads new lines of the Claude Code hook log;
7. stores findings, each with a severity and a suggested action.

In the app it also continues work after an approval. When automatic starts are on, it starts agents too. If one check fails, that becomes a finding and the other checks still run.

## When it runs

| Situation | Monitoring |
|---|---|
| Aerora is open | In the app |
| Aerora is closed and `aerora-supervisor` runs | In the separate program. It starts no agents and calls no tools |
| Both run | One works and the other waits. A file lock decides |
| Both are stopped | **None.** The page shows "not running" when the last heartbeat is too old |

Start, stop, pause and resume are on the Operations tab, for a person who is an administrator. The choice survives a restart.

## The AI CTO

The CTO (`aerora-cto`) plans, creates tasks, assigns reviews, sends work back and proposes releases. It cannot approve a tool call, do or verify work, give a task a model budget, change a baseline, settle an unknown outcome or a requirement, or release anything. Start it on the Operations tab, or with `claude --agent aerora-cto`.

## API

All paths start with `/api/engineeringos`. "Person" excludes agents and tokens. "Admin" also needs the administrator role.

| Path | Methods | Use |
|---|---|---|
| (none) | GET | Overview for the dashboard |
| `/agents`, `/fleet` | GET | Registry; live state of each agent |
| `/agents/tokens`, `/agents/{agent}/token`, `/agents/tokens/{id}` | GET, POST, DELETE | Specialist tokens (admin) |
| `/supervisor`, `/supervisor/control`, `/supervisor/check` | GET, POST, POST | State; start, stop, pause, resume (admin); check now (person) |
| `/execution`, `/execution/settings`, `/cto` | GET, POST, POST | Limits and automatic starts (admin); start the CTO (person) |
| `/tasks`, `/tasks/{id}` | GET, POST, PATCH | List, create, read, edit |
| `/tasks/{id}/events` | GET, POST | History; report an event |
| `/tasks/{id}/{step}` | POST | `start` `pause` `resume` `hold` `cancel` `retry` `revision` `input` `manual` `rebaseline` `reconcile` `lease` `evidence` |
| `/reviews`, `/reviews/{id}/decide`, `/reviews/{id}/start` | GET, POST | Reviews |
| `/artifacts`, `/sources`, `/impact` | GET, POST | Artifacts, current source revisions, what rests on a source |
| `/requirements`, `/requirements/resolve` | GET, POST | Open requirements; settle a conflict (person) |
| `/releases`, `/releases/{id}/decide` | GET, POST | Gates and proposals; decide (person) |
| `/connectors`, `/connectors/{id}/check` | GET, POST | State; start the server and read its tools (person) |
| `/workflow-templates`, `/workflows`, `/workflows/{id}` | GET, POST | Workflows |
| `/timeline`, `/findings`, `/report` | GET | Events with filters, findings, operations report |
