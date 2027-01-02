# EngineeringOS test report

## Commands and results

| Command | Result |
|---|---|
| `python scripts/validate_agent_pack.py` | Passed: 51 agents, 21 skills, JSON configuration valid. |
| `python -c "import json; json.load(open('.claude/settings.json', encoding='utf-8-sig'))"` | Passed: merged settings JSON parses. |
| `python -m pytest -q tests/test_api.py tests/test_agent_server.py tests/test_engineeringos.py` | Passed: 26 passed after adding specialist identity tokens and task lifecycle MCP tools. |
| `python scripts/validate_agent_pack.py` | Passed with CTO mutation-tool exclusion and specialist lifecycle-tool checks. |
| `python -m pytest -q tests/test_engineeringos.py` | Passed: 17 passed after adding cross-process monitor locking and desktop standby takeover. |
| `python -m pytest -q tests/test_engineeringos.py` | Passed: 18 passed after adding the standalone wait-and-takeover behavior. |
| `python -m pytest -q` | Passed after the interactive dependency graph dashboard update: 121 passed in 157.39s. |
| `node --check src/aerora/web/pages.js` | Passed after the interactive keyboard-accessible task graph was added. |
| `python -m pytest -q` in `engines/kicad` | Passed: 1 passed. |
| `python -m pytest -q --ignore=next --ignore=test_real_matlab.py` in `engines/matlab` | Passed: 114 passed. |
| `python -m pytest -q tests/test_step1_v2.py` in `engines/simulation` | 1 skipped. The real Isaac Sim environment is not available for this test. |
| `claude --version` | Reports Claude Code 2.1.358. |
| `claude mcp list` | Did not complete during the check; live server health/tool discovery is unverified. |
| `kicad-cli version` | Reports KiCad CLI 10.0.6. Other command availability is recorded in [ENGINEERINGOS_MCP_INTEGRATIONS.md](ENGINEERINGOS_MCP_INTEGRATIONS.md); command presence is not connector verification. |

No hardware, real CAD/solver, MATLAB/Simulink, AWS worker, KiCad mutation or fabrication operation was performed. Mock tests are not represented as real-tool verification.
