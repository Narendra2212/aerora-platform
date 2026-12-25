# Legacy MCP remote scripts (superseded)

`run_simulation.sh`, `generate_synthetic.sh`, `train_smoke.sh`, `evaluate.sh` are the v0.1 MCP scripts.
They are **no longer called** by `aerora_mcp/server.py` (v0.2). Known defects (inventory F6): raw Kit Python
instead of `python.sh`, unconditional `"status": "completed"`, no validation gate, hard-coded paths.

They are kept unmodified as history. Use `remote/adp24_task.sh` via `tools/adp24ctl.py` (or MCP
`adp24_run_task`) instead.
