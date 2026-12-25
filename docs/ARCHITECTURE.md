# How it works

```
Claude ── aerora-agent (MCP) ──┐
                               ├── local service (127.0.0.1) ── records, approvals, audit log (SQLite)
Aerora window (you) ───────────┘            │
                                            └── MCP connections: KiCad, Fusion, Simulink, MATLAB, Isaac Sim on AWS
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

Claude and the window use different keys. Claude's key cannot approve calls, approve records or release a board. This protects against an agent that makes a mistake. It does not protect against other programs that already run under your Windows account, which can read the app's files.

## Rules for records

- A test is passed only with evidence. Evidence is a file whose checksum still matches.
- A requirement is verified only when it is approved and all its tests are passed. If a test is reopened, the requirement goes back to approved.
- A release needs verified requirements and no open high or critical issues in its area.
- Fabrication files need a clean check of the exact board and schematic files.
- The DGCA pack marks missing items as missing and never claims compliance.

The audit log is a chain of checksums, so an edited entry shows. Someone who can replace the whole database can also rebuild the chain. Export the records to Git from the Audit log page to keep an outside copy.

## Data

The database, daily backups and local settings are in `%LOCALAPPDATA%\Aerora`. Reports go to `reports/`, which Git ignores. One person uses one database: there is no shared team server yet.
