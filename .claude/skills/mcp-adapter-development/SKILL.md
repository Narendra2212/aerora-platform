---
name: mcp-adapter-development
description: Build a typed, policy-controlled MCP adapter inside Aerora
---

# MCP adapter development

1. Check if a maintained official/open-source server already exists.
2. If adopted, pin version/commit, verify license and supply-chain metadata.
3. Expose through the Aerora Hub, not directly to agents, unless there is a documented reason.
4. Discover tools and validate JSON Schema.
5. Map each operation to read/write/critical/deny by exact name and arguments. Unknown tools default to write/deny policy.
6. Add connection health, process lifecycle, timeouts, structured errors and result size limits.
7. Add unit, protocol, fault and live-installation integration tests.
8. Handle UNKNOWN outcomes without duplicate retries.
