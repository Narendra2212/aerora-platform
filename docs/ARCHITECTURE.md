# How it works

```
Claude ── aerora-agent (MCP) ──┐
                               ├── local service (127.0.0.1) ── records, approvals, audit log (SQLite)
Aerora window (you) ───────────┘            │
                                            └── MCP connections: KiCad, Fusion, Simulink, MATLAB, Isaac Sim on AWS,
                                            │   DigiKey and Mouser, Ansys, OpenFOAM, board debugger, your own
                                            └── "aerora": the platform's own automations
```

## Approvals

`config/connectors.json` sorts each tool call:

| Level | What happens |
|---|---|
| read | Runs at once |
| write | Waits for your approval. Any tool that no rule names is a write. |
| critical | Waits, and you must type the tool's name |
| deny | Never runs |

An approval covers one exact call, which runs once. If a tool gives no answer, the call is marked **unknown**, because it may have worked. It is never repeated automatically.

An automation, such as the vision pipeline, is one call that you approve once. Its steps run under that approval, and each one is logged with the name of its run. A step that the rules deny still never runs. Code generation cannot be called directly: only the `generate_code` automation can start it.

Claude and the window use different keys. Claude's key cannot approve calls, approve records or release a board. This protects against an agent that makes a mistake. It does not protect against other programs that already run under your Windows account, which can read the app's files.

Boards are flashed only by the `flash_board` automation. The debugger's own flash tools cannot be called directly.

**Tools that you add.** Everything in a new tool is a write. An administrator can mark single tools as read, critical or never allowed, by exact name. The rules of the tools that come with Aerora can only change in `config/connectors.json`, so that Git records it.

**AI agents** work inside the app and use the same approvals as Claude outside it. Their calls are logged as `agent:aerora/<role>`.

## Rules for records

- A test is passed only with evidence. Evidence is a file whose checksum still matches.
- A requirement is verified only when it is approved and all its tests are passed. If a test is reopened, the requirement goes back to approved.
- A release needs verified requirements and no open high or critical issues in its area.
- An aircraft is released only when its components are installed, its linked tests are passed, no linked high or critical issue is open, and its weighed mass is recorded.
- An automatic check opens an issue, updates it and marks it fixed. Only a person closes it.
- Fields that the platform writes, such as signed steps, stock and order lines, cannot be typed in.
- Stock changes through goods in, an accepted inspection or a logged correction.
- Fabrication files need a clean check of the exact board and schematic files.
- The DGCA pack marks missing items as missing and never claims compliance.

The audit log is a chain of checksums, so an edited entry shows. Someone who can replace the whole database can also rebuild the chain. Export the records to Git from the Audit log page to keep an outside copy.

## Data

The database, daily backups and local settings are in `%LOCALAPPDATA%\Aerora`. Reports go to `reports/`, which Git ignores.

## Team server

It is off until you turn it on. Then the same app also listens on your network over TLS, with its own certificate, and people sign in:

| Role | May do |
|---|---|
| Viewer | Read |
| Engineer | Edit records and ask for tool runs |
| Approver | Also approve runs, close issues and release |
| Admin | Also manage people, alerts and the server |

Each person can have a token for Claude. It has at most the rights of an engineer, whatever the person's role is, and a viewer's token can only read. All tools run on the computer that runs Aerora.
