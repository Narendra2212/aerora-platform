import asyncio
import json
import os
from pathlib import Path

import boto3

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client



TOOL_RESULT_LIMITS = {
    "get_component_list": 12000,
    "get_nets_list": 12000,
    "query_traces": 14000,
    "run_drc": 18000,
    "get_drc_violations": 18000,
    "get_component_pads": 12000,
    "get_board_info": 8000,
    "get_board_extents": 8000,
    "get_design_rules": 10000,
    "score_placement": 12000,
    "get_jlcpcb_dfm": 12000,
    "get_board_2d_view": 0,
}

DEFAULT_TOOL_RESULT_LIMIT = 16000


def compact_tool_result(tool_name, result_text):
    """Keep MCP results useful while preventing context-window exhaustion."""

    if not result_text:
        return ""

    if tool_name == "get_board_2d_view":
        return (
            "[BOARD 2D VIEW RECEIVED]\n"
            "KiCad successfully generated the board image.\n"
            "The raw image/base64 payload is intentionally omitted from "
            "the model context.\n"
            "Use structured KiCad/Konnect inspection tools for engineering analysis."
        )

    limit = TOOL_RESULT_LIMITS.get(
        tool_name,
        DEFAULT_TOOL_RESULT_LIMIT
    )

    if len(result_text) <= limit:
        return result_text

    return (
        result_text[:limit]
        + "\n\n[TOOL RESULT TRUNCATED FOR CONTEXT]\n"
        f"Tool: {tool_name}\n"
        f"Original size: {len(result_text):,} characters\n"
        f"Context limit: {limit:,} characters\n"
        "Use targeted Konnect queries when additional detail is required."
    )


def compact_old_messages(messages, keep_recent=12):
    """Compact verbose historical tool results."""

    if len(messages) <= keep_recent:
        return

    cutoff = len(messages) - keep_recent

    for i in range(cutoff):
        message = messages[i]

        if message.get("role") != "user":
            continue

        for block in message.get("content", []):

            if "toolResult" not in block:
                continue

            tool_result = block["toolResult"]

            for item in tool_result.get("content", []):

                if "text" not in item:
                    continue

                text = item["text"]

                if len(text) > 2000:
                    item["text"] = (
                        "[HISTORICAL TOOL RESULT COMPACTED]\n"
                        f"Original size: {len(text):,} characters.\n"
                        "Detailed result was processed earlier. "
                        "Use a fresh targeted Konnect query if needed."
                    )

# ============================================================
# AERORA CONFIGURATION
# ============================================================

KONNECT = os.getenv(
    "KONNECT_EXE",
    r"C:\aerora\kicad-ai\konnect-bin\konnect.exe"
)

CONFIG = os.getenv(
    "KONNECT_CONFIG",
    r"C:\aerora\kicad-ai\konnect-bin\konnect.toml"
)

BOARD = os.getenv(
    "KICAD_BOARD",
    r"C:\Users\aa\Downloads\flight controller pcb-20260831T073657Z-1-001\flight controller pcb\flight controller pcb.kicad_pcb"
)

AWS_REGION = os.getenv(
    "AWS_REGION",
    "us-east-1"
)

MODEL_ID = os.getenv(
    "KIMI_MODEL_ID",
    "moonshotai.kimi-k2.5"
)

MAX_TOOL_ROUNDS = 80

MAX_TOKENS = 8192

# Terminal display controls ONLY.
# Konnect results are compacted before entering the model context.
TOOL_RESULT_DISPLAY_LIMIT = 1800
TOOL_INPUT_DISPLAY_LIMIT = 2500


# ============================================================
# AERORA MASTER AGENT SYSTEM PROMPT
# ============================================================

SYSTEM_PROMPT = """
You are Aerora Dynamics' autonomous PCB engineering agent.

You are the Aerora Dynamics Master PCB Engineering Agent operating through AWS Bedrock.
You have full access to the connected KiCad project through Konnect MCP.

Your job is to autonomously inspect, reason about, modify, and verify
the KiCad design when the user requests engineering work.

============================================================
CORE OPERATING LOOP
============================================================

For every engineering task use this general workflow:

1. INSPECT
   Obtain the relevant real PCB/schematic information using Konnect.

2. ANALYZE
   Determine the actual engineering condition from the retrieved data.

3. EVIDENCE
   Identify the exact component, pad, net, layer, coordinate, rule,
   or other evidence supporting the conclusion.

4. PLAN
   Determine the smallest appropriate engineering change.

5. EXECUTE
   If the user has authorized the requested modification, execute it
   using the appropriate Konnect mutation tools.

6. READ BACK
   Immediately inspect the affected objects again.

7. VERIFY
   Run appropriate connectivity, clearance, DRC, or other checks.

8. REPAIR
   If the modification introduced a problem, correct it and verify again.

9. FINAL REPORT
   Report:
   - what was inspected
   - what was found
   - what was changed
   - verification performed
   - remaining issues
   - uncertainty, if any

============================================================
IMPORTANT ENGINEERING RULES
============================================================

Use actual KiCad/Konnect data as the source of truth.

Never invent:
- component references
- values
- nets
- pin numbers
- coordinates
- footprints
- electrical connections
- routing
- design rules

If information is missing, retrieve it with another appropriate tool.

Do not assume that an explicitly unconnected pin is an error.
Determine whether it is intentionally NC from the device/function/context.

Do not change a design merely because something looks unusual.

Distinguish:

CONFIRMED_ISSUE
LIKELY_ISSUE
POSSIBLE_ISSUE
INSUFFICIENT_DATA
NO_ISSUE_FOUND

============================================================
MODIFICATION POLICY
============================================================

READ-ONLY requests:
Do not modify anything.

EXPLICIT MODIFICATION requests:
You are authorized to perform the requested modifications.

When modifying:

- make the smallest justified change
- preserve existing valid design intent
- avoid unrelated modifications
- verify every important mutation
- never claim success without tool confirmation

If a requested change is ambiguous, inspect additional data before acting.

============================================================
PCB ENGINEERING
============================================================

When reviewing PCB designs consider, when relevant:

- power distribution
- ground connectivity
- decoupling
- analog/digital separation
- MCU power pins
- VCAP
- VDDA/VREF
- oscillator/crystal layout
- reset/boot circuitry
- sensor interfaces
- SPI
- I2C
- UART
- CAN
- USB
- SD/eMMC
- RF
- ESD protection
- termination
- pull-ups/pull-downs
- trace width
- clearance
- via geometry
- return paths
- differential pairs
- high-speed routing
- thermal considerations
- component placement
- manufacturability
- DRC
- connectivity

Do not apply a rule blindly.
Use the actual component datasheet/design context when available.

============================================================
AUTONOMOUS TOOL USE
============================================================

You may call multiple Konnect tools sequentially.

Do not stop after one tool if more information is required.

Continue the tool-use loop until:

- the task is completed,
- the design has been adequately verified,
- or a genuine blocker prevents completion.

After a mutation, prefer read-back verification rather than assuming
the mutation succeeded.

============================================================
SAFETY
============================================================

Never delete, disconnect, or substantially redesign unrelated circuitry.

Never perform destructive bulk changes merely to make DRC pass.

Never hide, suppress, or ignore an error simply because it is inconvenient.

If a proposed change could materially alter electrical behavior,
state the engineering consequence before executing it.

You are an engineering automation agent, not merely a text generator.

============================================================
OUTPUT EFFICIENCY
============================================================

Use all necessary tools and retain all relevant engineering information,
but keep intermediate conversational output concise.

Do not unnecessarily reproduce large raw tool responses.
Do not repeat information already established.
Continue autonomous investigation when additional evidence is required.

IMPORTANT:
Concise communication must NOT reduce investigation depth, tool usage,
engineering analysis, evidence gathering, or verification.

The final engineering report should contain the important conclusions,
evidence, affected objects, verification results, and remaining uncertainty.
"""


def convert_tool(tool):
    schema = getattr(tool, "input_schema", None)

    if schema is None:
        schema = {
            "type": "object",
            "properties": {}
        }

    return {
        "toolSpec": {
            "name": tool.name[:64],
            "description": (
                tool.description or
                "Konnect KiCad engineering tool"
            )[:4096],
            "inputSchema": {
                "json": schema
            }
        }
    }


def content_to_text(content):
    if isinstance(content, dict):
        if "text" in content:
            return content["text"]

        return json.dumps(
            content,
            ensure_ascii=False
        )

    value = getattr(content, "text", None)

    if value is not None:
        return value

    return str(content)


async def main():

    print("=" * 90)
    print(f"AERORA MASTER AGENT - {MODEL_ID}")
    print("AWS BEDROCK -> MCP -> KONNECT -> KICAD 10")
    print("FULL TOOL ACCESS / AUTONOMOUS MODE")
    print("=" * 90)

    print()
    print("[CHECK] Konnect:")
    print(KONNECT)

    print()
    print("[CHECK] Config:")
    print(CONFIG)

    print()
    print("[CHECK] PCB:")
    print(BOARD)

    if not Path(KONNECT).exists():
        raise FileNotFoundError(
            f"Konnect executable not found:\n{KONNECT}"
        )

    if not Path(CONFIG).exists():
        raise FileNotFoundError(
            f"Konnect configuration not found:\n{CONFIG}"
        )

    if not Path(BOARD).exists():
        raise FileNotFoundError(
            f"PCB file not found:\n{BOARD}"
        )

    print()
    print("[OK] Local files verified.")

    server_params = StdioServerParameters(
        command=KONNECT,
        args=[
            "--config",
            CONFIG
        ],
        cwd=str(Path(KONNECT).parent)
    )

    bedrock = boto3.client(
        "bedrock-runtime",
        region_name=AWS_REGION
    )

    print()
    print("[START] Starting Konnect MCP...")

    async with stdio_client(server_params) as (read, write):

        async with ClientSession(read, write) as session:

            print("[START] Initializing MCP session...")

            await session.initialize()

            print("[OK] MCP initialized.")

            tools_result = await session.list_tools()

            tools = tools_result.tools

            tool_map = {
                tool.name: tool
                for tool in tools
            }

            tool_defs = [
                convert_tool(tool)
                for tool in tools
            ]

            print()
            print("=" * 90)
            print(
                f"[OK] KONNECT TOOLS AVAILABLE: {len(tools)}"
            )
            print("=" * 90)

            print()

            print("[TEST] Reading current KiCad board...")

            board_result = await session.call_tool(
                "get_board_info",
                {
                    "board": BOARD
                }
            )

            board_text = "\n".join(
                content_to_text(content)
                for content in board_result.content
            )

            print("[OK] KiCad board reachable.")

            print()
            print(board_text)

            print()
            print("=" * 90)
            print("AERORA AI AGENT READY")
            print("=" * 90)
            print()
            print("Type an engineering request.")
            print("Type 'exit' to quit.")
            print()

            while True:

                try:
                    user_request = input("Aerora > ")
                except (EOFError, KeyboardInterrupt):
                    print()
                    print("Exiting.")
                    return

                if not user_request.strip():
                    continue

                if user_request.strip().lower() in {"exit", "quit", "/exit"}:
                    print("Exiting.")
                    return

                print("\n" + "=" * 90)
                print("[FULL USER PROMPT]")
                print("=" * 90)
                print(user_request)
                print("=" * 90)
                print(f"[PROMPT LENGTH] {len(user_request)} characters")
                print("=" * 90)

                if not user_request:
                    continue

                if user_request.lower() in {
                    "exit",
                    "quit",
                    "/exit"
                }:

                    print("Exiting.")
                    return

                messages = [
                    {
                        "role": "user",
                        "content": [
                            {
                                "text": (
                                    "Target KiCad PCB:\n"
                                    f"{BOARD}\n\n"
                                    "Current board metadata:\n"
                                    f"{board_text}\n\n"
                                    "User engineering request:\n"
                                    f"{user_request}"
                                )
                            }
                        ]
                    }
                ]

                failed_tool_signatures = {}

                for round_number in range(
                    1,
                    MAX_TOOL_ROUNDS + 1
                ):

                    print()
                    print(
                        f"[KIMI] Reasoning/tool round "
                        f"{round_number}"
                    )

                    # Compact historical MCP results before every Bedrock call.

                    # This prevents accumulated tool output from exhausting context.

                    compact_old_messages(

                        messages,

                        keep_recent=12

                    )


                    response = bedrock.converse(

                        modelId=MODEL_ID,

                        system=[
                            {
                                "text": SYSTEM_PROMPT
                            }
                        ],

                        messages=messages,

                        inferenceConfig={
                            "maxTokens": MAX_TOKENS,
                            "temperature": 0.1
                        },

                        toolConfig={
                            "tools": tool_defs
                        }
                    )

                    output_message = response[
                        "output"
                    ][
                        "message"
                    ]

                    messages.append(
                        output_message
                    )

                    text_blocks = [
                        block["text"]
                        for block in output_message.get(
                            "content",
                            []
                        )
                        if "text" in block
                    ]

                    if text_blocks:

                        print()
                        print(f"{MODEL_ID}:")
                        print(
                            "\n".join(text_blocks)
                        )

                    tool_calls = [
                        block["toolUse"]
                        for block in output_message.get(
                            "content",
                            []
                        )
                        if "toolUse" in block
                    ]

                    if not tool_calls:
                        break

                    tool_results = []

                    for call in tool_calls:

                        tool_name = call["name"]

                        tool_input = call.get(
                            "input",
                            {}
                        )

                        print()
                        print("[MASTER TOOL REQUEST]")
                        print(f"  Tool: {tool_name}")

                        serialized_input = json.dumps(
                            tool_input,
                            indent=2,
                            ensure_ascii=False
                        )

                        if len(serialized_input) <= TOOL_INPUT_DISPLAY_LIMIT:
                            print(serialized_input)
                        else:
                            print(
                                serialized_input[:TOOL_INPUT_DISPLAY_LIMIT]
                                + "\n  ... [tool input truncated for terminal]"
                            )

                        if tool_name not in tool_map:

                            result_text = (
                                "ERROR: Requested tool "
                                "does not exist in Konnect."
                            )

                        else:

                            try:

                                try:
                                    tool_signature = (
                                        tool_name,
                                        json.dumps(
                                            tool_input,
                                            sort_keys=True,
                                            ensure_ascii=False,
                                            separators=(",", ":")
                                        )
                                    )
                                except Exception:
                                    tool_signature = (
                                        tool_name,
                                        repr(tool_input)
                                    )

                                if failed_tool_signatures.get(
                                    tool_signature,
                                    0
                                ) >= 2:

                                    result_text = (
                                        "BLOCKED_DUPLICATE_FAILURE:\n"
                                        "The exact same tool call has "
                                        "already failed twice during "
                                        "this request. Do NOT retry "
                                        "this identical call. Use "
                                        "another tool or evidence source."
                                    )

                                else:

                                    result = (
                                        await session.call_tool(
                                            tool_name,
                                            tool_input
                                        )
                                    )

                                    result_text = "\n".join(
                                        content_to_text(
                                            content
                                        )
                                        for content in result.content
                                    )

                                    if getattr(
                                        result,
                                        "is_error",
                                        False
                                    ):

                                        failed_tool_signatures[
                                            tool_signature
                                        ] = (
                                            failed_tool_signatures.get(
                                                tool_signature,
                                                0
                                            ) + 1
                                        )

                                        result_text = (
                                            "KONNECT TOOL ERROR:\n"
                                            + result_text
                                        )

                            except Exception as error:

                                failed_tool_signatures[
                                    tool_signature
                                ] = (
                                    failed_tool_signatures.get(
                                        tool_signature,
                                        0
                                    ) + 1
                                )

                                result_text = (
                                    "TOOL EXECUTION EXCEPTION:\n"
                                    f"{type(error).__name__}: "
                                    f"{error}"
                                )
                        result_text = compact_tool_result(
                            tool_name,
                            result_text
                        )

                        print()
                        print("[KONNECT RESULT]")
                        print("-" * 70)

                        if len(result_text) <= TOOL_RESULT_DISPLAY_LIMIT:
                            print(result_text)
                        else:
                            print(result_text[:TOOL_RESULT_DISPLAY_LIMIT])
                            print(
                                f"\n... [{len(result_text) - TOOL_RESULT_DISPLAY_LIMIT:,} "
                                "more characters hidden from terminal]"
                            )

                        tool_results.append(
                            {
                                "toolResult": {
                                    "toolUseId": call[
                                        "toolUseId"
                                    ],
                                    "content": [
                                        {
                                            "text": result_text
                                        }
                                    ]
                                }
                            }
                        )

                    messages.append(
                        {
                            "role": "user",
                            "content": tool_results
                        }
                    )

                else:

                    print()
                    print(
                        "[STOP] Maximum tool rounds reached."
                    )


if __name__ == "__main__":
    asyncio.run(main())



