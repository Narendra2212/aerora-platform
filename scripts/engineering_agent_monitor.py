#!/usr/bin/env python3
"""Log Claude Code agent/task lifecycle events for the engineering CTO.

Reads one hook JSON object from stdin and stores a sanitized event in
.aerora/engineering-agent-events.jsonl. It intentionally does not read transcripts,
source files, secrets or tool results. It is an observability aid, not a daemon and
not an AI reviewer.
"""
from __future__ import annotations
import argparse, json, sys, uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # not the current folder: a hook can run from any folder of the project
EVENTS = ROOT / ".aerora" / "engineering-agent-events.jsonl"
ALLOWED = {
    "hook_event_name", "session_id", "agent_id", "agent_type", "teammate_name",
    "task_id", "task_subject", "task_description", "team_name", "source", "reason"
}

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--report", action="store_true")
    args = p.parse_args()
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    if args.report:
        rows=[]
        if EVENTS.exists():
            for line in EVENTS.read_text(encoding="utf-8").splitlines():
                try: rows.append(json.loads(line))
                except Exception: pass
        starts={}
        completed=[]
        for e in rows:
            key=(e.get("session_id"), e.get("agent_id") or e.get("teammate_name") or e.get("agent_type"))
            if e.get("event")=="SubagentStart": starts[key]=e
            elif e.get("event")=="SubagentStop": starts.pop(key,None); completed.append(e)
        print(json.dumps({"events":len(rows),"active_or_unmatched_agents":[v for v in starts.values()],"recent_events":rows[-30:]},indent=2))
        return 0
    try: raw=json.load(sys.stdin)
    except Exception: return 0
    item={k:raw[k] for k in ALLOWED if k in raw and isinstance(raw[k],(str,int,float,bool))}
    item["event"]=raw.get("hook_event_name","unknown")
    item["event_id"]=uuid.uuid4().hex  # Aerora reads this log again after a restart and must not count a line twice
    item["timestamp_utc"]=datetime.now(timezone.utc).isoformat()
    # Keep event fields small and avoid writing transcript_path or arbitrary payloads.
    for k in ("task_subject","task_description"):
        if k in item: item[k]=item[k][:500]
    with EVENTS.open("a",encoding="utf-8") as f:
        f.write(json.dumps(item,ensure_ascii=False)+"\n")
    return 0

if __name__=="__main__": raise SystemExit(main())
