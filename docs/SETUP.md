# Setup

Your paths and switches go in `%LOCALAPPDATA%\Aerora\connectors.local.json`. It lies over `config/connectors.json`. Approval rules can only be changed in `config/connectors.json`, so that Git records the change.

```json
{
  "kicad": {"command": "D:\\tools\\konnect.exe", "args": ["--config", "D:\\tools\\konnect.toml"]},
  "simulink": {"command": "C:\\Python312\\python.exe"}
}
```

## 1. Replace the exposed keys

The shared Drive folder held AWS and Autodesk credentials. Revoke them and create new ones first. Keep the new ones in the AWS profile and in environment variables, never in Git or Drive.

## 2. Bring in the remaining files

This repository holds the current engine code and the newest designs that were identified. CAD files, the Simulink model and older revisions are still on your computer. This lists what would be copied:

```bash
python tools/import_workspace.py C:\Aerora
```

Add `--apply` to copy. The script skips files that look like they hold keys, but check `imports/` yourself before you commit.

## 3. Connect Claude

Open the Aerora app, then add this to Claude Desktop's configuration (Settings, Developer, Edit Config):

```json
{"mcpServers": {"aerora": {"command": "C:\\Users\\YOU\\AppData\\Local\\Programs\\Aerora\\aerora-agent.exe"}}}
```

From source, Claude Code reads `.mcp.json` in this folder. The app must be open while Claude works.

## 4. Connect the tools

| Tool | What it needs |
|---|---|
| KiCad checks | KiCad 9 or later. The app finds `kicad-cli` itself. |
| KiCad editing | KiCad 10 with its API on, `konnect.exe`, and the board open. |
| Fusion | See below. |
| Simulink | Python with `pip install -r engines/matlab/requirements.txt` for your MATLAB version. Set `AERORA_MODEL_PATH` to a **copy** of the flight model. |
| MATLAB | [matlab-mcp-server](https://github.com/matlab/matlab-mcp-server) on PATH, MATLAB R2021a or later. |
| Isaac Sim and vision | AWS CLI signed in to the `aerora-adp24` profile. Set `AERORA_AWS_PROFILE` and the other `AERORA_` variables if yours differ from the defaults. |
| Pull requests and CI | GitHub CLI, signed in with `gh auth login`. Clone the ground station next to this folder. |

In the installed app, `${python}` means the `python` on PATH. Point `command` at another one if your packages are elsewhere.

**Fusion.** Copy `engines/fusion-local/addin` to Fusion's AddIns folder as its README describes and run it from Scripts and Add-Ins. The server is older than the rest of the platform and needs its own environment with version 1 of the MCP library:

```bash
python -m venv engines/fusion-local/.venv
```

```bash
engines\fusion-local\.venv\Scripts\pip install "mcp<2" -e engines/fusion-local
```

## 5. Alerts

Open **Alerts** in the app. For your phone, install the ntfy app, turn phone alerts on, save, and subscribe to the topic that the page shows. For email, set `AERORA_SMTP_PASSWORD` to the password of the mail account (for Gmail, an app password), reopen Aerora and fill in the page.

Alerts pass through ntfy.sh or your mail provider. They only say that something is waiting or has failed.

## 6. Team server

1. Open **Team server**, add yourself as admin, then add the others.
2. Turn on network access, save, and reopen Aerora. Windows asks once whether to allow it on private networks.
3. On the other computer, open the address that the page shows. The browser warns about the certificate. Compare its SHA-256 fingerprint with the one on the page before you continue.

To let Claude on another computer work with this server, make a token on the page, copy the certificate file to that computer, and set:

| Variable | Value |
|---|---|
| `AERORA_URL` | The server's address, such as `https://plant-pc:8443` |
| `AERORA_TOKEN` | The token |
| `AERORA_CA` | The path of the copied `aerora-cert.pem` |

The certificate lasts 13 months. Aerora makes a new one when it runs out or when the computer's address changes, so give the server a fixed address. Do not open the port to the internet.

## Costs on AWS

Starting the GPU worker costs money until it stops. Turn on idle auto-stop from the Simulation page before the first long job, and check the cost report there.
