# EngineeringOS security boundary

EngineeringOS reuses Aerora's existing API authentication and audit log. Mutating task, lease, event and review routes require an authenticated actor under the same API wrapper. Connector calls remain routed through `Hub`; the supervisor does not get a direct connector execution path. Existing approval routes remain human-only.

Specialist Claude Code agent definitions had `Agent` in their allowed tools. That permission was removed from all 50 specialists. Only `aerora-cto` retains `Agent`, matching the pack's authority model. The independent verifier has `Agent` explicitly disallowed.

Remaining security work: validate current Claude Code frontmatter and MCP discovery on this installation; enforce registry-based role/tool allowlists in task claims; bind review actor IDs unambiguously; validate evidence IDs against stored records and checksums; add request limits for event payload size; test network-server role restrictions; and audit every Hub policy against runtime tool schemas.

Never infer read-only behavior from a tool name. Unrecognized or mutating connector tools must continue to use conservative Hub policy. No physical operation or release authorization is added by this work.
