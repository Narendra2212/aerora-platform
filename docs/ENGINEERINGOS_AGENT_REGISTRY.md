# EngineeringOS agent registry

The supplied manifest contains 51 engineering agent definitions: one `aerora-cto` supervisor and 50 specialists. All have a matching `.claude/agents/*.md` definition and reusable skill references. Structural validation reports 51 definitions and 21 skill directories.

Aerora's existing in-app `config/agents.json` still defines six runtime roles: board, firmware, CAD, test, certification and planning. Those execute through `src/aerora/agents.py` and persist `agent_runs`. The 51 Claude Code definitions are not 51 always-on processes and are not registered in that six-role runtime.

All specialist `.md` definitions have `Agent` removed from allowed tools. `aerora-cto` retains `Agent`; `independent-verifier` also has it explicitly disallowed. Claude Code CLI version `2.1.358` is installed, but MCP health discovery did not complete and agent loading has not been proven by a live CLI session. Tool names remain runtime-unverified.

Next work is to create a durable mapping from manifest ID to execution backend, runtime availability, model/budget policy, exact allowed connectors/tools and task event identity. Missing runtimes must be reported unavailable rather than implied by prompt-file presence.
