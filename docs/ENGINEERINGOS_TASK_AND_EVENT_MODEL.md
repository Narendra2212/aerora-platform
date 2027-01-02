# EngineeringOS task and event model

## Task contract

A task has a title, objective, accountable agent, human owner, exact source revisions (`baseline`), dependencies, priority and optional deadline. Its contract needs: `inputs`, `assumptions`, `acceptance`, `verification`, `outputs`, `tool_allowlist`, `risk` (`read`, `write` or `critical`), `budget` (`usd`, `tool_calls`, `retries`), `timeout_seconds`, `approvals` and `rollback`. Optional: `missing_information`, `requires` (requirements that must be settled) and `writes` (what it may change). Dependencies that form a circle are refused.

## States

| State | Meaning | Usual next state |
|---|---|---|
| `queued` | Nothing blocks it | `leased`, `running` |
| `blocked` | A dependency, connector, limit, hold or stale source stops it | `queued` |
| `waiting_for_input` | A question or requirement needs a person | `queued` |
| `paused` | A person or the CTO paused it | `queued` |
| `leased`, `running` | An agent holds it and sends heartbeats | `review_required`, `failed`, `unknown` |
| `awaiting_approval` | A tool call waits for a person | `running` |
| `cancel_requested` | The agent is being stopped | `cancelled` |
| `review_required` | Work was reported. **This is not success** | `verified`, `queued` |
| `verified` | An independent review accepted current evidence | `released` |
| `released` | A person released it through a gate | end |
| `failed` | It failed without an unclear effect | `queued` by a retry |
| `unknown`, `requires_reconciliation` | It may have taken effect | Only a person decides, after a check |
| `cancelled` | Stopped | end |

An `unknown` task is never repeated by itself, and it cannot be retried or cancelled before a person records what happened.

Work that a person does by hand has no lease, because a person sends no heartbeat. The same evidence and review are needed.

## Events

- Each event has an ID from the sender. The same event sent twice counts once. An ID that another task used is refused.
- The database gives the order. A late event is kept and does not change a later state.
- An event time more than a few minutes in the future is refused.
- Event types of the platform (approvals, tool results, reviews) cannot be sent from outside.
- Fields with secret names and text that looks like a key are removed before storage. Payloads have a size limit.

## Evidence, artifacts and stale work

Evidence is a file with a SHA-256. A verified review needs evidence that is attached to the task and unchanged now. The person or agent who reported the work cannot review it.

An artifact has a name, exact revision, type, checksum and the artifacts it was made from. It is `proposed` until its task is verified, then `current`. A newer current revision makes the old one `superseded`, and everything made from it `stale`. The same name and revision with other contents is refused.

When a source gets a new revision, each task on the old one is marked as out of date. A person sets the new baseline and the work runs again. The old result stays in the history.

Aerora notices a new source revision when it is recorded: through an artifact, or by a person on the Artifacts tab. It does not watch the files inside Fusion, KiCad or MATLAB.

## Claude Code hooks

`.claude/settings.json` writes agent starts and stops to `.aerora/engineering-agent-events.jsonl`, without prompts, answers or transcripts. The supervisor reads each line once. These lines appear in the timeline and never change a task state.
