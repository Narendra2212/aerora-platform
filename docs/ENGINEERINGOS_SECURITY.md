# EngineeringOS security

## Rules in code

| Rule | Where | Test |
|---|---|---|
| Only a person approves tool calls, releases, requirements, baselines and unknown outcomes | `hub.py`, `engineeringos.py`, `engineering_governance.py` | `test_agents_cannot_use_the_actions_of_people`, `test_only_a_person_approves_...` |
| A specialist calls only the tools of a task that it holds | Hub authorizer | `test_the_hub_refuses_calls_outside_a_task` |
| A `read` task cannot change anything | Hub authorizer | `test_a_specialist_stays_inside_its_contract` |
| An unknown tool counts as a change and waits for a person | `policy.py` | same |
| No connector may arm motors, take off, start a flight or turn off a failsafe | `policy.NEVER` | same |
| The `X-Agent` header gives no identity | `api.py` | `test_agents_cannot_use_the_actions_of_people` |
| Author and reviewer differ, also when the work was reported after the assignment | `decide_review` | `test_an_author_or_the_cto_cannot_verify` and the by-hand test |
| An approval is refused when its source changed after the request | Hub approval check | `test_only_a_person_approves_...` |
| Secrets stay out of events, views and the token table | `sanitize`, hashed tokens | `test_secrets_stay_out_of_events_and_views` |

Releases also need the gate's name typed, and every condition is checked again at that moment.

## What to know

- `policy.NEVER` matches tool **names**. A tool with a harmless name, or a tool that runs free code, could still do such a thing. It would need an approval. Read such requests closely.
- Aerora checks that evidence is unchanged and attached, not that it is right. That is the reviewer's work.
- Claude Code specialists keep `Bash`, `Edit` and `Write` from the supplied pack. Claude Code's own permissions govern those, not the Hub.
- Names and passwords that do not look like a known secret are not recognised in free text. Do not write them into tasks.
- When Aerora's agents are on, the records and files that they read go to Anthropic.
- People who work alone: you cannot review your own work by hand. Assign `independent-verifier` or another person.
