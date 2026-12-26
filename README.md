# Aerora Platform

One Windows app for Aerora Dynamics' engineering work: planning, PCB, CAD, firmware, simulation, vision models, ground station code, production and DGCA certification.

Claude does the work through one MCP server. Every change to a design, a model or a cloud resource waits for your approval in the app.

> **Keep this repository private.** It holds unreleased hardware designs, an AWS account number and resource names.

## Start

Get `Aerora-Setup.exe` from the latest CI run (Actions, then Artifacts), or run from source:

```bash
pip install -e ".[desktop]"
```

```bash
aerora
```

Then follow [docs/SETUP.md](docs/SETUP.md) to connect KiCad, Fusion, MATLAB, AWS and Claude, [docs/AUTOMATION.md](docs/AUTOMATION.md) to turn on the automations, and [docs/BENCH.md](docs/BENCH.md) before you flash a board.

The AI agents inside the app are off until you set a spending limit. They need a Claude sign-in:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

## What is where

| Folder | Contents |
|---|---|
| `src/aerora` | The app: records, approvals, automations, MCP connections, documents, window |
| `config` | Tool connections, agents, limits for the bench and hardware tests, supplier rates, maintenance intervals, approval rules, linked repositories, aircraft data, firmware scenarios, flight log limits, starting records |
| `engines/kicad`, `engines/fusion-local`, `engines/matlab`, `engines/simulation` | The automation engines imported from the original workspace |
| `hardware` | ESC, flight controller and DC-DC designs |
| `docs` | [Setup](docs/SETUP.md), [automations](docs/AUTOMATION.md), [test bench](docs/BENCH.md), [analysis](docs/ANALYSIS.md), [how it works](docs/ARCHITECTURE.md), [roadmap](docs/ROADMAP.md), engineering notes |
| `tools` | Workspace importer and packaged-app test |

## Test

```bash
python -m pytest
```
