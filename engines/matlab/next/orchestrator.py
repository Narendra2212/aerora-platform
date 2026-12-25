"""
orchestrator.py

Drives a Claude <-> MATLAB tool-use loop for one task, a dependency-ordered
queue of tasks, or the dedicated PID-004 timing audit (Phase 33).

Execution-mode enforcement (Phase 26): a task declared mode="AUDIT" gets a
Claude session where the mutating tools are not even offered in TOOL_SCHEMA
-- not just discouraged in the prompt. An AUDIT task literally cannot call
set_param/add_line/delete_line/add_block/delete_block, regardless of what
the prompt says or what Claude decides, because those tool definitions are
never sent to the API for that task.

Usage unchanged in spirit from the previous scaffold:
    python orchestrator.py run "..." --model-path ./model.slx [--implement]
    python orchestrator.py queue tasks.json --model-path ./model.slx [--implement]
    python orchestrator.py pid004 --model-path ./model.slx
"""

import argparse
import json
import time

import anthropic
from anthropic import Anthropic

from config import load_config
from evidence import EvidencePackage
from exceptions import MatlabToolError
from matlab_tools import MatlabSession, CLAUDE_TOOL_SCHEMA, dispatch
from task_registry import TaskRegistry

MUTATING_TOOLS = {"set_param", "add_line", "delete_line", "add_block", "delete_block", "save_as_version"}
EXECUTION_TOOLS = {"run_simulation", "run_sil_test", "codegen_build"}

# Item 4: hard caps on the Claude tool-use loop, checked every round.
MAX_TOOL_ROUNDS = 8
MAX_TOOL_CALLS_PER_RUN = 20

SYSTEM_PROMPT = """\
You are the Aerora Simulink Engineering Agent, operating a live MATLAB/Simulink
session through the provided tools. Follow this discipline strictly:

- Default to action when the user clearly requests an engineering operation --
  inspect before modifying, but don't ask for permission to use a read-only
  tool when one is clearly needed to answer the question.
- Use available tools instead of guessing. Never assume a block path, a
  parameter value, or a sample time -- discover it.
- For independent read-only inspections (e.g. discovering several unrelated
  blocks, or reading several parameters that don't depend on each other's
  results), call tools in parallel in a single turn rather than one at a time.
- Do not perform dependent operations in parallel -- if one tool's result is
  needed to construct the next call's arguments, they must be sequential.
- Never bypass permissions. Never attempt to modify the master flight-controller
  model. Use the throwaway model for all integration/mutation testing.
- Default to read-only tools. Only call a mutating tool if the task
  explicitly authorizes implementation AND the tool is actually present in
  your tool list for this task -- if a mutating tool isn't offered to you,
  that means this task is AUDIT-only; do not ask for it, explain that
  implementation is out of scope for this task instead.
- For every implementation task: FIRST verify the described defect actually
  exists in the current model (read the relevant parameters/wiring). If it
  does NOT exist as described, do not "fix" something that's already
  correct -- report RESULT: BLOCKED with the reason, per the rule that a
  task must not normalize away from a defect it was never asked to touch.
- Before the FIRST mutating tool call, you must call backup_model.
- After every mutation, verify the requested result actually took effect.
  When verification fails, stop the mutation chain and report the failure --
  do not attempt an alternate workaround on your own initiative.
- Never report a value as measured or compiled unless a tool actually
  returned it this conversation. Never invent parameter values, sample
  times, or gains. If unknown, say UNKNOWN and state what tool call would
  resolve it. Never claim simulation, SIL, PIL, HIL, code generation, or
  hardware/flight validation unless a real tool call executed and returned
  evidence for it.
- If a tool call returns an error, STOP and explain the failure. Do not
  attempt an alternate destructive workaround on your own initiative.
- End your final response with exactly one line: RESULT: PASSED or
  RESULT: FAILED or RESULT: BLOCKED.
- Give a final plain-text summary: what was discovered, what was changed
  (if anything), what was verified, and what remains open.
"""


def _create_with_retry(client, cfg, **kwargs):
    max_attempts = cfg.api_max_retries
    for attempt in range(max_attempts):
        try:
            return client.messages.create(**kwargs)
        except anthropic.RateLimitError:
            wait = min(cfg.api_retry_max_wait_s, 2 ** attempt)
            print(f"[retry] rate limited, waiting {wait}s (attempt {attempt+1}/{max_attempts})")
            time.sleep(wait)
        except anthropic.APIConnectionError:
            wait = min(cfg.api_retry_max_wait_s, 2 ** attempt)
            print(f"[retry] connection error, waiting {wait}s (attempt {attempt+1}/{max_attempts})")
            time.sleep(wait)
        except anthropic.APIStatusError as e:
            if e.status_code and 500 <= e.status_code < 600:
                wait = min(cfg.api_retry_max_wait_s, 2 ** attempt)
                print(f"[retry] server error {e.status_code}, waiting {wait}s")
                time.sleep(wait)
            else:
                raise
    raise RuntimeError(f"Gave up after {max_attempts} attempts calling the Claude API.")


def _tool_schema_for_mode(mode: str):
    """Phase 26: an AUDIT/VERIFY task never even sees mutating-tool
    definitions. This is the enforcement, not just an instruction --
    Claude cannot request a tool that was never offered to it."""
    if mode in ("AUDIT", "VERIFY"):
        return [t for t in CLAUDE_TOOL_SCHEMA if t["name"] not in MUTATING_TOOLS]
    return CLAUDE_TOOL_SCHEMA


def _build_runtime_context(session: MatlabSession, mode: str) -> str:
    """Item 1: explicit runtime model context, injected fresh into every
    task's system prompt -- this is the direct fix for Claude guessing
    model names instead of using the one actually loaded."""
    return (
        "\n\nCURRENT MATLAB SESSION:\n"
        f"- model_name: {session.model_name}\n"
        f"- model_path: {session.model_path}\n"
        f"- mode: {mode}\n"
        f"- integration_model: {str(not session._is_protected_master_model()).lower()}\n\n"
        f"THE MATLAB SESSION HAS ALREADY LOADED THE MODEL ABOVE.\n"
        f"DO NOT GUESS MODEL NAMES. DO NOT search for alternate model names.\n"
        f"Use '{session.model_name}' for model-level operations, e.g.:\n"
        f"  find_system(search_path='{session.model_name}')\n"
    )


_RECOVERY_MESSAGE_TEMPLATE = (
    "The current loaded model is:\n{model_name}\n\n"
    "Use ONLY this model. Stop guessing names. Call:\n"
    "find_system(search_path='{model_name}')\n\n"
    "Do not call other model names."
)


def run_task(client, cfg, session: MatlabSession, task: str, mode: str = "IMPLEMENT",
             max_tool_rounds: int = MAX_TOOL_ROUNDS, max_tool_calls_per_run: int = MAX_TOOL_CALLS_PER_RUN) -> tuple:
    """Returns (verdict, evidence_dict). verdict is 'PASSED'/'FAILED'/'BLOCKED'.

    Items 4/5/9: hard caps on rounds (API round-trips) and total tool calls
    (individual tool_use blocks, which can exceed round count since a round
    may contain several parallel calls) -- checked and enforced BEFORE each
    round starts, so a runaway guessing loop fails fast (target: well under
    60s for an invalid task) rather than only being caught by the much
    looser cfg.max_tool_turns/task_timeout_s safety net.

    Consecutive tool-call failures are tracked across the whole run: after
    2 in a row, one explicit recovery message is injected reminding Claude
    of the correct model name; a 3rd consecutive failure after that stops
    the run immediately as FAILED. Never allowed to loop indefinitely.
    """
    tools_for_task = _tool_schema_for_mode(mode)
    system_prompt = SYSTEM_PROMPT + _build_runtime_context(session, mode)
    messages = [{"role": "user", "content": task}]
    final_text = ""
    tool_calls_made = []
    t_start = time.time()
    consecutive_failures = 0
    recovery_sent = False

    round_num = 0
    while True:
        round_num += 1
        if round_num > max_tool_rounds:
            print(f"[stop] hit max_tool_rounds ({max_tool_rounds}) -- treating as FAILED")
            return "FAILED", {
                "tool_calls": tool_calls_made, "reason": "max_tool_rounds_exceeded",
                "message": "Agent stopped after reaching the tool-call safety limit. No verified task completion.",
            }
        if len(tool_calls_made) >= max_tool_calls_per_run:
            print(f"[stop] hit max_tool_calls_per_run ({max_tool_calls_per_run}) -- treating as FAILED")
            return "FAILED", {
                "tool_calls": tool_calls_made, "reason": "max_tool_calls_per_run_exceeded",
                "message": "Agent stopped after reaching the tool-call safety limit. No verified task completion.",
            }
        if round_num > cfg.max_tool_turns:
            print(f"[warning] hit cfg.max_tool_turns ({cfg.max_tool_turns}) -- treating as FAILED")
            return "FAILED", {"tool_calls": tool_calls_made, "reason": "max_tool_turns_exceeded"}
        if time.time() - t_start > cfg.task_timeout_s:
            print(f"[warning] task exceeded task_timeout_s ({cfg.task_timeout_s}) -- treating as FAILED")
            return "FAILED", {"tool_calls": tool_calls_made, "reason": "task_timeout_exceeded"}

        response = _create_with_retry(
            client, cfg, model=cfg.claude_model, max_tokens=4096, system=system_prompt,
            tools=tools_for_task, messages=messages,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            for block in response.content:
                if block.type == "text":
                    print("\n=== FINAL RESPONSE ===")
                    print(block.text)
                    final_text = block.text
            break

        tool_results = []
        round_had_failure = False
        for block in response.content:
            if block.type == "text" and block.text.strip():
                print(f"[claude] {block.text}")
            if block.type == "tool_use":
                if len(tool_calls_made) >= max_tool_calls_per_run:
                    break  # do not execute further calls once the cap is hit mid-round
                print(f"[tool_call] {block.name}({json.dumps(block.input)})")
                try:
                    result = dispatch(session, block.name, block.input)
                    content = json.dumps(result, default=str)
                    # a BLOCKED find_system result (bad-path guess) counts as
                    # a failure for recovery-tracking purposes even though it
                    # didn't raise an exception
                    is_error = isinstance(result, dict) and result.get("status") == "BLOCKED"
                except (MatlabToolError, Exception) as e:
                    content = f"ERROR: {e}"
                    is_error = True
                tool_calls_made.append({"tool": block.name, "input": block.input, "error": is_error})
                if is_error:
                    consecutive_failures += 1
                    round_had_failure = True
                else:
                    consecutive_failures = 0
                    recovery_sent = False
                print(f"[tool_result] {content[:500]}")
                tool_results.append({
                    "type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error,
                })
        messages.append({"role": "user", "content": tool_results})

        # Item 5: 2 consecutive failures -> one recovery message; another
        # failure after that -> stop immediately.
        if consecutive_failures >= 3 and recovery_sent:
            print(f"[stop] {consecutive_failures} consecutive tool failures even after recovery message -- stopping.")
            return "FAILED", {
                "tool_calls": tool_calls_made, "reason": "repeated_invalid_guesses_after_recovery",
                "message": "Agent stopped after reaching the tool-call safety limit. No verified task completion.",
            }
        if consecutive_failures >= 2 and not recovery_sent:
            recovery_text = _RECOVERY_MESSAGE_TEMPLATE.format(model_name=session.model_name)
            print(f"[recovery] injecting: {recovery_text}")
            messages.append({"role": "user", "content": [{"type": "text", "text": recovery_text}]})
            recovery_sent = True

    verdict = "FAILED"
    for line in final_text.splitlines():
        line = line.strip()
        if line.startswith("RESULT:"):
            v = line.split(":", 1)[1].strip().upper()
            if v in ("PASSED", "FAILED", "BLOCKED"):
                verdict = v
            break
    else:
        print("[warning] no parseable RESULT: line -- treating as FAILED")

    return verdict, {"tool_calls": tool_calls_made, "final_text": final_text, "duration_s": time.time() - t_start}


def cmd_run(args):
    cfg = load_config(args.model_path)
    client = Anthropic()
    session = MatlabSession(model_path=cfg.model_path, backup_dir=cfg.backup_dir)
    print(session.start())
    if args.implement:
        session.set_mode("IMPLEMENT")
    if args.critical_ack:
        session.set_critical_ack(True)
    try:
        verdict, evidence = run_task(client, cfg, session, args.task, mode=args.mode)
        print(f"\n=== TASK VERDICT: {verdict} ===")
        print(json.dumps(evidence, indent=2, default=str))
    finally:
        session.stop()


def cmd_queue(args):
    cfg = load_config(args.model_path)
    tasks = json.loads(open(args.queue_file).read())
    registry = TaskRegistry(cfg.task_registry_path)
    for t in tasks:
        registry.upsert(
            t["id"], title=t.get("title"), depends_on=t.get("depends_on", []),
            mode=t.get("mode", "IMPLEMENT"), category=t.get("category"), phase=t.get("phase"),
        )

    client = Anthropic()
    session = MatlabSession(model_path=cfg.model_path, backup_dir=cfg.backup_dir)
    print(session.start())
    if args.implement:
        session.set_mode("IMPLEMENT")

    tasks_by_id = {t["id"]: t for t in tasks}
    try:
        while True:
            ready = [tid for tid in registry.next_ready_tasks() if tid in tasks_by_id]
            if not ready:
                break
            task_id = ready[0]
            t = tasks_by_id[task_id]
            print(f"\n{'='*60}\nSTARTING {task_id}: {t.get('title', '')}\n{'='*60}")
            registry.set_status(task_id, "IMPLEMENTING")

            pkg = EvidencePackage(task_id=task_id, evidence_dir=cfg.evidence_dir)
            pkg.task_description = t
            pkg.record_timestamp("started")

            verdict, run_evidence = run_task(client, cfg, session, t["prompt"], mode=t.get("mode", "IMPLEMENT"))
            pkg.changes = {"tool_calls": run_evidence.get("tool_calls", [])}
            pkg.final_state = {"final_text": run_evidence.get("final_text", "")}
            pkg.final_status = verdict
            pkg.record_timestamp("finished")

            registry.set_status(task_id, verdict, note=f"orchestrator run, {len(run_evidence.get('tool_calls', []))} tool calls")

            if verdict != "PASSED":
                pkg.failure_reason = run_evidence.get("reason", "") if verdict == "FAILED" else ""
                pkg.blocker_reason = run_evidence.get("final_text", "") if verdict == "BLOCKED" else ""
                evidence_dir = pkg.write()
                print(f"\n[STOP] Task {task_id} verdict={verdict}. Evidence at {evidence_dir}. "
                      f"Halting the queue rather than proceeding to dependents.")
                break

            pkg.diagnostics = {"tool_call_count": len(run_evidence.get("tool_calls", []))}
            pkg.write()
            registry.close_task(task_id, pkg.to_closure_evidence())
            print(f"[CLOSED] {task_id}")

        print("\n=== REGISTRY SUMMARY ===")
        print(json.dumps(registry.summary(), indent=2))
    finally:
        session.stop()


def cmd_pid004(args):
    """Phase 33: dedicated, read-only PID-004 timing audit. Never offers
    mutating tools (mode="AUDIT") -- this cannot modify the model even if
    Claude's response somehow asked it to."""
    cfg = load_config(args.model_path)
    client = Anthropic()
    session = MatlabSession(model_path=cfg.model_path, backup_dir=cfg.backup_dir)
    print(session.start())

    prompt = """\
This is PID-004, a strictly read-only timing audit. Do not use any mutating
tool -- none should even be available to you for this task, which is itself
part of the verification.

Using ONLY discovery and timing tools, in this order:
1. find_blocks_by_type to locate the live Roll, Pitch, Yaw PID Controller
   blocks, the AHRS block, the Coordinate Transformation block, the mixer,
   and the PWM Output blocks. Do NOT assume any block path -- discover each
   one. If a described block cannot be found, say so explicitly rather than
   guessing a path.
2. get_solver_info to report the actual solver configuration.
3. get_compiled_sample_times for the whole model.
4. get_compiled_sample_time for each of the blocks found in step 1
   individually.
5. get_model_diagnostics to report compile-time warnings/errors.

Build a timing table: block -> declared sample time -> compiled sample
time -> owner rate. Do not infer a numeric rate for anything you didn't
get from a tool call. If get_compiled_sample_times fails with a
compatibility error (unrecognized MATLAB return shape), report the raw
introspection data included in that error rather than treating it as a
silent failure.

End with RESULT: PASSED if you obtained real compiled timing data for
every requested block, RESULT: BLOCKED if MATLAB/Simulink itself couldn't
provide it (e.g. compile errors), or RESULT: FAILED if something else
went wrong.
"""
    try:
        verdict, evidence = run_task(client, cfg, session, prompt, mode="AUDIT")
        pkg = EvidencePackage(task_id="PID-004", evidence_dir=cfg.evidence_dir)
        pkg.diagnostics = {"tool_calls": evidence.get("tool_calls", [])}
        pkg.final_state = {"final_text": evidence.get("final_text", "")}
        pkg.final_status = verdict
        pkg.record_timestamp("finished")
        d = pkg.write()
        print(f"\n=== PID-004 VERDICT: {verdict} === (evidence at {d})")
    finally:
        session.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run a single ad-hoc task")
    p_run.add_argument("task")
    p_run.add_argument("--model-path", required=True)
    p_run.add_argument("--implement", action="store_true")
    p_run.add_argument("--critical-ack", action="store_true", help="Authorize CRITICAL-risk mutations (arming/failsafe/pwm/mixer/watchdog)")
    p_run.add_argument("--mode", default="IMPLEMENT", choices=["AUDIT", "DESIGN", "IMPLEMENT", "VERIFY", "TEST", "RELEASE"])
    p_run.set_defaults(func=cmd_run)

    p_queue = sub.add_parser("queue", help="Run a dependency-ordered task queue autonomously")
    p_queue.add_argument("queue_file")
    p_queue.add_argument("--model-path", required=True)
    p_queue.add_argument("--implement", action="store_true")
    p_queue.set_defaults(func=cmd_queue)

    p_pid004 = sub.add_parser("pid004", help="Run the dedicated read-only PID-004 timing audit")
    p_pid004.add_argument("--model-path", required=True)
    p_pid004.set_defaults(func=cmd_pid004)

    args = parser.parse_args()
    args.func(args)
