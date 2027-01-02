"""The local web API behind the window, the agent server and nothing else.

The window's server listens on 127.0.0.1 only. The window holds the person's
token; agents hold another one, which can read and propose but never approve.
The team server is the same app on the network, over TLS, with people signing in.
"""
from __future__ import annotations

import contextlib
import getpass
import hmac
import json
import re
import secrets
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from . import __version__, analysis, bench, bom, design, dgca, dgca_docs, fleet, flightlog, issues, production, reports, repos, team, weight
from .boards import find_cli
from .hub import Hub
from .kinds import KINDS
from .services import Services
from .store import RuleError, Store, is_human

WEB = Path(__file__).parent / "web"
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
COOKIE, TEAM_COOKIE = "aerora_session", "__Host-aerora-team"
MAX_BODY, MAX_UPLOAD = 10 * 2**20, flightlog.LIMIT
UPLOADS, DOWNLOADS = {".csv", ".tlog", ".bin", ".ulg", ".elf", ".hex"}, {".docx", ".pdf", ".zip", ".csv", ".json", ".step"}


async def _chunks(req, limit):
    size = 0
    async for chunk in req.stream():
        if (size := size + len(chunk)) > limit:
            raise RuleError(f"That is larger than the limit of {limit // 2**20} MB")
        yield chunk


def create_app(store: Store, hub: Hub, ui_token: str, agent_token: str, port: int, services: Services | None = None, network: list[str] | None = None) -> Starlette:
    """With `network`, the names this server answers to, people sign in with a password instead of the window's token."""
    sv = services or Services(store, hub)
    boards, people = sv.boards, sv.team
    human = f"human:{getpass.getuser()}"
    names = network or ["127.0.0.1", "localhost"]
    hosts = {f"{n}:{port}" for n in names} | ({*names} if port == 443 else set())
    scheme = "https" if network else "http"
    same = lambda a, b: hmac.compare_digest(a.encode(), b.encode())  # noqa: E731

    def actor(req: Request) -> str | None:
        bearer = req.headers.get("authorization", "").removeprefix("Bearer ")
        agent = "".join(c for c in req.headers.get("x-agent", "claude") if c.isalnum() or c in "-_")[:40]
        if agent in sv.engineeringos.agent_names():
            agent = f"unverified-{agent}"  # anyone can send this header; only an issued token makes somebody a registered agent
        if network:
            if bearer:
                if bound_agent := sv.engineeringos.agent_for_token(bearer):
                    return f"agent:engineeringos/{bound_agent}"
                user = people.by_agent_token(bearer)
                return user and (f"viewer:{user['name']}" if user["role"] == "viewer" else f"agent:{user['name']}/{agent}")
            user = people.by_session(req.cookies.get(TEAM_COOKIE))
            req.state.admin = bool(user) and user["role"] == "admin"
            return user and team.actor(user)
        if bearer:
            if bound_agent := sv.engineeringos.agent_for_token(bearer):
                return f"agent:engineeringos/{bound_agent}"
            if same(bearer, agent_token):
                return f"agent:{agent}"
        if same(req.cookies.get(COOKIE, ""), ui_token):
            req.state.admin = True
            return human
        return None

    def api(fn, person=False, admin=False, raw=False, public=False):
        async def handler(req: Request):
            if req.headers.get("host") not in hosts:  # stops DNS-rebinding pages from reaching the app
                return JSONResponse({"error": "Wrong host"}, 403)
            req.state.admin = False
            who = actor(req)
            if not who and not public:
                return JSONResponse({"error": "Not signed in." if network else "Not signed in. Reopen the app window.", "sign_in": bool(network)}, 401)
            if person and not is_human(who):
                return JSONResponse({"error": "Only a person who can approve may do this"}, 403)
            if admin and not req.state.admin:
                return JSONResponse({"error": "Only an administrator can do this"}, 403)
            if not public and who.startswith("viewer:") and req.method != "GET":
                return JSONResponse({"error": "You can read, but not change anything"}, 403)
            body = {}
            if req.method != "GET":
                origin = req.headers.get("origin")
                if origin and origin not in {f"{scheme}://{h}" for h in hosts}:
                    return JSONResponse({"error": "Wrong origin"}, 403)
                try:
                    if not raw:
                        body = json.loads(b"".join([c async for c in _chunks(req, 4096 if public else MAX_BODY)]))
                except RuleError as e:
                    return JSONResponse({"error": str(e)}, 413)
                except ValueError:
                    return JSONResponse({"error": "The request is not valid JSON"}, 400)
                if not isinstance(body, dict):
                    return JSONResponse({"error": "The request must be a JSON object"}, 400)
            try:
                result = await fn(req, who, body)
                return result if isinstance(result, Response) else JSONResponse(result)
            except RuleError as e:
                return JSONResponse({"error": str(e)}, 409)
            except KeyError as e:
                return JSONResponse({"error": f"Not found or missing: {e.args[0]}"}, 404)
            except (TypeError, ValueError) as e:
                return JSONResponse({"error": f"Bad request: {e}"}, 400)
        return handler

    thread = run_in_threadpool

    async def meta(req, who, b):
        return {"version": __version__, "actor": who, "admin": req.state.admin, "network": bool(network), "workspace": str(store.workspace), "kicad": bool(find_cli()),
                "kinds": {k: {**{f: v[f] for f in ("label", "statuses", "fields")}, "human": sorted(v["human"]), "locked": sorted(v["locked"])}
                          for k, v in KINDS.items()}}

    async def overview(req, who, b):
        found = [i for i in store.items("issue") if i["status"] != "closed"]
        plan = await thread(reports.progress, store)
        reqs, tasks, groups = store.items("requirement"), store.items("task"), await thread(dgca.readiness, store)
        return {"pending": len(store.rows("SELECT id FROM runs WHERE status='pending'")),
                "unknown_runs": len(store.rows("SELECT id FROM runs WHERE status='unknown'")),
                "issues": sorted((i for i in found if i["data"].get("severity") in ("critical", "high")),
                                 key=lambda i: i["data"]["severity"] != "critical"),
                "open_issues": len(found), "overdue": plan["overdue"], "blocked_milestones": plan["blocked_milestones"], "requirements": len(reqs),
                "verified": sum(r["status"] == "verified" for r in reqs), "tasks": len(tasks),
                "tasks_done": sum(t["status"] == "done" for t in tasks),
                "doing": [t for t in tasks if t["status"] in ("doing", "blocked")],
                "decisions": [d for d in store.items("decision") if d["status"] == "open"],
                "milestones": store.items("milestone"), "dgca": groups,
                "audit_broken_at": await thread(store.verify_audit)}

    async def items(req, who, b):
        if req.method == "POST":
            return store.create(who, b["kind"], b["title"], b.get("body", ""), b.get("data"), b.get("links", ()))
        q = req.query_params
        return store.items(q.get("kind"), q.get("status"), q.get("q"))

    async def item(req, who, b):
        ref = req.path_params["ref"]
        if req.method == "PATCH":
            return store.update(who, ref, b.get("title"), b.get("body"), b.get("data"), b.get("rev"))
        history = store.rows("SELECT ts,actor,action,detail FROM audit WHERE ref=? ORDER BY id DESC LIMIT 50", ref)
        return store.get(ref) | {"history": [h | {"detail": json.loads(h["detail"])} for h in history]}

    async def status(req, who, b):
        return await thread(store.set_status, who, req.path_params["ref"], b["status"], b.get("note", ""))

    async def link(req, who, b):
        (store.unlink if b.get("remove") else store.link)(who, req.path_params["ref"], b["to"])
        return store.get(req.path_params["ref"])

    async def evidence(req, who, b):
        return await thread(store.add_evidence, who, b["path"], b.get("title", ""), b.get("links", ()))

    async def connectors(req, who, b):
        return hub.overview()

    async def tools(req, who, b):
        if who.startswith("viewer:"):
            raise RuleError("You can read records, but not start tools")
        return await hub.tools(req.path_params["cid"])

    async def stop(req, who, b):
        await hub._connector(req.path_params["cid"]).stop()
        return hub.overview()

    async def runs(req, who, b):
        if req.method == "POST":
            return await hub.request(who, b["connector"], b["tool"], b.get("args"), b.get("reason", ""), b.get("task_id") or None)
        return hub.runs(req.query_params.get("status"))

    async def run(req, who, b):
        return hub.run(int(req.path_params["rid"]))

    async def decide(req, who, b):
        return hub.decide(who, int(req.path_params["rid"]), b["approve"] is True, b.get("confirm", ""))

    async def board_list(req, who, b):
        return await thread(boards.list)

    async def board_check(req, who, b):
        return await thread(issues.check_design, store, boards, who, b["path"])

    async def board_fab(req, who, b):
        return await thread(boards.fabricate, who, b["path"])

    async def dgca_state(req, who, b):
        return {"groups": await thread(dgca.readiness, store), "notice": dgca.NOTICE, "drafts": store.setting("dgca.documents")}

    async def dgca_documents(req, who, b):
        return await thread(dgca_docs.build, store, who)

    async def dgca_pack(req, who, b):
        return await thread(dgca.build_pack, store, who)

    async def repo_status(req, who, b):
        return await thread(repos.status, store.workspace)

    async def audit(req, who, b):
        rows = store.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 300")
        return {"broken_at": await thread(store.verify_audit), "entries": [r | {"detail": json.loads(r["detail"])} for r in rows]}

    async def export(req, who, b):
        return await thread(store.export, who)

    async def cancel(req, who, b):
        return hub.cancel(who, int(req.path_params["rid"]))

    async def automation(req, who, b):
        return {"autopilot": sv.autopilot.status(), "weekly_on": store.setting("weekly.on", True), "repairs": await thread(sv.repairs.list),
                "firmware": await thread(sv.firmware.status), "vision": sv.vision.status(), "cad": {"table": sv.cad.table(), "last": store.setting("cad.last")}}

    async def switches(req, who, b):
        if "weekly" in b:
            store.save_setting("weekly.on", b["weekly"] is True)
        if "autopilot" in b:
            sv.autopilot.switch(who, b["autopilot"] is True)
        return await automation(req, who, b)

    async def balance(req, who, b):
        return await thread(weight.compute, store)

    async def bom_totals(req, who, b):
        return await thread(bom.totals, store)

    async def bom_kicad(req, who, b):
        return await thread(bom.import_kicad, store, who, b["design"])

    async def bom_prices(req, who, b):
        return await thread(bom.import_prices, store, who, b["path"])

    async def flight_import(req, who, b):
        return await thread(flightlog.import_log, store, who, b["path"], b.get("tests") or (), b.get("flight") or None, b.get("data"))

    async def progress(req, who, b):
        return await thread(reports.weekly, store, who) if req.method == "POST" else await thread(reports.progress, store)

    async def build_record(req, who, b):
        return await thread(reports.build_record, store, who, req.path_params["ref"])

    async def upload(req, who, b):
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", req.query_params.get("name", ""))[-80:]
        if Path(name).suffix.lower() not in UPLOADS:
            raise RuleError("Only .csv, .tlog, .bin, .ulg, .elf and .hex files can be uploaded")
        folder = store.workspace / "reports" / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{secrets.token_hex(4)}-{name}"
        try:
            with target.open("xb") as f:
                async for chunk in _chunks(req, MAX_UPLOAD):
                    await thread(f.write, chunk)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return {"path": target.relative_to(store.workspace).as_posix()}

    async def download(req, who, b):
        path = store.inside(req.query_params["path"])
        if not path.is_relative_to((store.workspace / "reports").resolve()) or path.suffix.lower() not in DOWNLOADS or not path.is_file():
            raise RuleError("Only files that the platform wrote can be opened here")
        return FileResponse(path, filename=path.name, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    async def alerts(req, who, b):
        return await thread(sv.alerts.save, who, b) if req.method == "POST" else sv.alerts.view()

    async def alerts_test(req, who, b):
        try:
            await thread(sv.alerts.deliver, "default", "Test alert from Aerora.")
        except Exception as e:  # noqa: BLE001 - the person needs to see the reason
            raise RuleError(f"The test alert was not sent. {e}") from None
        return {"sent": True}

    def team_view():
        return {"people": people.list(), "roles": team.ROLES, "server": {"on": False, "port": 8443, "names": []} | (store.setting("server") or {}),
                "running": sv.network, "error": store.setting("server.error")}

    async def team_page(req, who, b):
        if req.method == "POST":
            await thread(people.save, who, b["name"], b["role"], b.get("password") or None)
        return team_view()

    async def team_remove(req, who, b):
        people.remove(who, req.path_params["name"])
        return team_view()

    async def team_token(req, who, b):
        return {"token": people.new_agent_token(who, req.path_params["name"])}

    async def server_settings(req, who, b):
        names, port_ = [str(n).strip().lower() for n in b.get("names", []) if str(n).strip()], int(b["port"])
        if not 1024 <= port_ <= 65535 or any(not re.fullmatch(r"[a-z0-9.-]{1,120}", n) for n in names):
            raise RuleError("Use a port from 1024 to 65535, and plain computer names or addresses")
        store.save_setting("server", {"on": b["on"] is True, "port": port_, "names": names})
        with store.tx():
            store.log(who, "team-server", "settings", {"on": b["on"] is True, "port": port_})
        return team_view()

    async def sign_in(req, who, b):
        if not network:
            raise RuleError("Open Aerora from its app window")
        token = await thread(people.sign_in, b["name"], b["password"], req.client.host)
        res = JSONResponse({"signed_in": True})
        res.set_cookie(TEAM_COOKIE, token, max_age=people.HOURS * 3600, secure=True, httponly=True, samesite="strict", path="/")
        return res

    async def sign_out(req, who, b):
        people.sign_out(req.cookies.get(TEAM_COOKIE))
        return {"signed_in": False}

    # ---- system design, analysis, bench ----
    async def system(req, who, b):
        return await thread(design.overview, store)

    async def analyses(req, who, b):
        if req.method == "GET":
            return await thread(analysis.view, store)
        done = await thread(analysis.compute, store, b["calculation"], b.get("inputs") or {}, b.get("material", ""))
        return done | {"record": (await thread(analysis.save, store, who, b["title"], b.get("area", ""), done))["ref"]} if b.get("title") else done

    async def bench_page(req, who, b):
        if req.method == "GET":
            return await thread(sv.bench)
        return await thread(bench.record, store, who, b["type"], b["path"], b.get("subject", ""), [i for i in b.get("instruments") or [] if i], [i for i in b.get("links") or [] if i])

    # ---- purchasing, production, fleet ----
    async def purchasing(req, who, b):
        return await thread(sv.purchasing.overview, int(req.query_params.get("aircraft", 1)))

    async def orders(req, who, b):
        return await thread(sv.purchasing.order, who, b["supplier"], b["lines"], b.get("expected", ""), b.get("delivery_to", ""))

    async def order_step(req, who, b):
        ref, step = req.path_params["ref"], req.path_params["step"]
        if step == "lines":
            return await thread(sv.purchasing.set_lines, who, ref, b["lines"])
        if step == "document":
            return await thread(sv.purchasing.document, who, ref)
        if not is_human(who):
            raise RuleError("Only a person who can approve may book goods in")
        if step == "receive":
            return await thread(sv.purchasing.receive, who, ref, b["received"], b.get("lot", ""))
        if step == "close-short":
            return await thread(sv.purchasing.close_short, who, ref)
        raise KeyError(step)

    async def stock(req, who, b):
        return await thread(sv.purchasing.take, who, req.path_params["ref"], b["change"], b.get("reason"))

    async def production_page(req, who, b):
        return await thread(production.overview, store)

    async def work_start(req, who, b):
        return await thread(production.start, store, who, b["instruction"], b.get("aircraft", ""), b.get("due", ""))

    async def work_sign(req, who, b):
        return await thread(production.sign, store, who, req.path_params["ref"], int(b["step"]), b.get("result", ""), b.get("instrument", ""), b.get("serial", ""))

    async def fleet_page(req, who, b):
        return await thread(fleet.plan, store, who) if req.method == "POST" else await thread(fleet.overview, store)

    async def fleet_done(req, who, b):
        return await thread(fleet.finish, store, who, req.path_params["ref"], b)

    # ---- code and security ----
    async def builds(req, who, b):
        return sv.builder.last()

    async def security(req, who, b):
        return await thread(sv.security.overview)

    async def security_verify(req, who, b):
        return await thread(sv.security.verify, b["release"])

    # ---- AI agents ----
    async def agents(req, who, b):
        return sv.agents.start(who, b["role"], b["task"]) if req.method == "POST" else sv.agents.view()

    async def agent_job(req, who, b):
        return await thread(sv.agents.get, int(req.path_params["rid"]))

    async def agent_step(req, who, b):
        rid, step = int(req.path_params["rid"]), req.path_params["step"]
        if step not in ("continue", "stop"):
            raise KeyError(step)
        return sv.agents.resume(who, rid, str(b.get("text") or "")) if step == "continue" else sv.agents.stop(who, rid)

    async def agent_settings(req, who, b):
        return sv.agents.save_settings(who, b)

    # ---- EngineeringOS: every rule is in the supervisor, so each route only hands over the request ----
    eos, work = sv.engineeringos, sv.execution

    def holder(who):
        """The specialist behind an issued token. A shared token names nobody."""
        prefix = "agent:engineeringos/"
        if not who.startswith(prefix):
            raise RuleError("A person-issued specialist identity token is required for this")
        return who.removeprefix(prefix)

    async def eos_overview(req, who, b):
        return eos.overview() | {"connectors": eos.governance.connectors(hub), "execution": work.settings(), "backends": await thread(work.backends), "agents_on": sv.agents.settings()["on"]}

    async def eos_agents(req, who, b):
        return eos.registry()

    async def eos_fleet(req, who, b):
        return await thread(work.fleet)

    async def eos_tokens(req, who, b):
        return eos.list_agent_tokens(who) if req.method == "GET" else eos.issue_agent_token(who, req.path_params["agent"])

    async def eos_token_revoke(req, who, b):
        return eos.revoke_agent_token(who, req.path_params["token_id"])

    async def eos_control(req, who, b):
        return eos.control(who, b.get("action")) if req.method == "POST" else eos.status()

    async def eos_check_now(req, who, b):
        if eos.status()["state"] not in ("running", "error"):
            raise RuleError("The supervisor is not running. Start it first")
        return await thread(eos.tick)

    async def eos_execution(req, who, b):
        return work.save_settings(who, b) if req.method == "POST" else {"settings": work.settings(), "backends": await thread(work.backends)}

    async def eos_cto(req, who, b):
        return work.start_cto(who, b.get("text"))

    async def eos_tasks(req, who, b):
        if req.method == "GET":
            return eos.list()
        return eos.create(who, objective=b.get("objective"), accountable_agent=b.get("accountable_agent"), requesting_agent=b.get("requesting_agent", "aerora-cto"), human_owner=b.get("human_owner") or (who if is_human(who) else None),
                          baseline=b.get("baseline"), dependencies=b.get("dependencies", []), contract=b.get("contract"), title=b.get("title", ""), domain=b.get("domain", ""), priority=b.get("priority", 3), deadline_at=b.get("deadline_at"))

    async def eos_task(req, who, b):
        tid = req.path_params["task_id"]
        if req.method == "PATCH":
            eos.update(who, tid, **{k: b[k] for k in ("title", "priority", "deadline_at", "budget", "add_dependency", "remove_dependency", "note") if k in b})
        return await thread(eos.detail, tid)

    steps = {
        "cancel": lambda who, t, b: work.cancel(who, t, b.get("note", "")), "start": lambda who, t, b: work.dispatch(who, t), "pause": lambda who, t, b: eos.pause(who, t, b.get("note", "")), "resume": lambda who, t, b: eos.resume(who, t),
        "hold": lambda who, t, b: eos.hold(who, t, b.get("reason", "")), "retry": lambda who, t, b: eos.retry(who, t, b.get("note", "")), "revision": lambda who, t, b: eos.request_revision(who, t, b.get("note", "")),
        "input": lambda who, t, b: eos.provide_input(who, t, b.get("answers")), "manual": lambda who, t, b: eos.set_manual(who, t, b.get("note", "")), "rebaseline": lambda who, t, b: eos.rebaseline(who, t, b.get("baseline"), b.get("note", "")),
        "reconcile": lambda who, t, b: eos.reconcile(who, t, b.get("outcome"), b.get("evidence_ids", []), b.get("artifact_hashes", []), b.get("note", "")),
        "lease": lambda who, t, b: eos.heartbeat(who, t, holder(who)) if b.get("heartbeat") is True else eos.claim(who, t, holder(who), b.get("lease_seconds")),
        "evidence": lambda who, t, b: (is_human(who) or holder(who)) and eos.attach_evidence(who, t, b.get("evidence_ref", ""), b.get("role", "output")),
    }

    async def eos_task_step(req, who, b):
        step = req.path_params["step"]
        if step not in steps:
            raise KeyError(step)
        return steps[step](who, req.path_params["task_id"], b)

    async def eos_events(req, who, b):
        if req.method == "GET":
            return eos.events(req.path_params["task_id"], internal=req.query_params.get("all") == "1")
        if not is_human(who):
            holder(who)
        return eos.ingest(who, req.path_params["task_id"], b.get("event_id"), b.get("event_type"), b.get("payload", {}), b.get("occurred_at"))

    async def eos_timeline(req, who, b):
        q = req.query_params
        return await thread(lambda: eos.monitor.timeline(limit=q.get("limit", 200), **{k: q.get(k) or None for k in ("agent", "domain", "task", "connector", "type", "severity", "since", "until")}))

    async def eos_findings(req, who, b):
        return eos.monitor.open()

    async def eos_report(req, who, b):
        return await thread(lambda: eos.monitor.report(eos.governance.connectors(hub)))

    async def eos_reviews(req, who, b):
        if req.method == "GET":
            return eos.reviews(req.query_params.get("status"))
        return eos.request_review(who, b.get("task_id", ""), b.get("reviewer", ""), b.get("evidence", []), b.get("note", ""))

    async def eos_review_step(req, who, b):
        rid, step = int(req.path_params["review_id"]), req.path_params["step"]
        if step == "decide":
            return eos.decide_review(who, rid, b.get("result"), b.get("evidence", []), b.get("note", ""))
        if step == "start":
            return work.start_review(who, rid)
        raise KeyError(step)

    async def eos_artifacts(req, who, b):
        if req.method == "GET":
            return eos.artifacts.list(task_id=req.query_params.get("task"), name=req.query_params.get("name"), status=req.query_params.get("status"))
        if not is_human(who):
            holder(who)
        return await thread(lambda: eos.artifacts.register(who, name=b.get("name"), revision=b.get("revision"), type=b.get("type"), path=b.get("path"), evidence_ref=b.get("evidence_ref"), storage=b.get("storage"), digest=b.get("sha256"),
                                                           task_id=b.get("task_id"), domain=b.get("domain", ""), tool=b.get("tool", ""), inputs=b.get("inputs", [])))

    async def eos_sources(req, who, b):
        if req.method == "GET":
            return eos.artifacts.sources()
        if not is_human(who):
            raise RuleError("Only a person can record that a source changed")
        return eos.artifacts.set_source(who, b.get("name"), b.get("revision"))

    async def eos_impact(req, who, b):
        return await thread(eos.artifacts.impact, req.query_params.get("source", ""))

    async def eos_requirements(req, who, b):
        return eos.governance.resolve(who, b.get("item"), b.get("value"), b.get("decision_ref")) if req.method == "POST" else eos.governance.requirements()

    async def eos_releases(req, who, b):
        if req.method == "POST":
            return eos.governance.recommend(who, b.get("gate"), b.get("task_ids"), b.get("note", ""))
        return {"gates": eos.governance.gates(), "releases": eos.governance.releases()}

    async def eos_release_decide(req, who, b):
        return eos.governance.decide(who, req.path_params["release_id"], b.get("approve") is True, b.get("confirm", ""), b.get("note", ""))

    async def eos_connectors(req, who, b):
        return eos.governance.connectors(hub)

    async def eos_probe(req, who, b):
        return await eos.governance.probe(who, hub, req.path_params["cid"])

    async def eos_workflows(req, who, b):
        if req.method == "GET":
            return eos.workflows()
        return eos.run_workflow(who, b.get("template_id", ""), b.get("human_owner") or who, b.get("baseline", {}), b.get("inputs", {}), b.get("budget_usd"))

    async def eos_templates(req, who, b):
        return eos.workflow_templates()

    async def eos_workflow(req, who, b):
        return eos.workflow(req.path_params["workflow_id"])

    # ---- adding tools ----
    async def tool_setup(req, who, b):
        return await sv.tools.add(who, b) if req.method == "POST" else sv.tools.view()

    async def tool_change(req, who, b):
        cid, step = req.path_params["cid"], req.path_params["step"]
        if step == "rules":
            return await sv.tools.rules(who, cid, b["rules"])
        if step == "configure":
            return await sv.tools.configure(who, cid, b)
        if step == "remove":
            return await sv.tools.remove(who, cid)
        raise KeyError(step)

    async def index(req: Request):
        if req.headers.get("host") not in hosts:
            return Response("Wrong host", 403)
        if network:  # the page holds no data; it asks the person to sign in
            return FileResponse(WEB / "index.html", headers={"Content-Security-Policy": CSP, "Cache-Control": "no-store", "Strict-Transport-Security": "max-age=31536000"})
        if token := req.query_params.get("t"):
            if not same(token, ui_token):
                return Response("This link is not valid", 403)
            res = RedirectResponse("/", 303)
            res.set_cookie(COOKIE, ui_token, httponly=True, samesite="strict")
            return res
        if actor(req) != human:
            return Response("Open Aerora from its app window.", 401)
        return FileResponse(WEB / "index.html", headers={"Content-Security-Policy": CSP, "Cache-Control": "no-store"})

    async def asset(req: Request):
        name = req.path_params["name"]
        if name not in ("app.js", "pages.js", "engineering.js", "style.css"):
            return Response("Not found", 404)
        return FileResponse(WEB / name, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await sv.start()
        try:
            yield
        finally:
            await sv.stop()

    r = lambda path, fn, methods=("GET",), person=False, **kw: Route("/api" + path, api(fn, person, **kw), methods=list(methods))  # noqa: E731
    return Starlette(lifespan=lifespan, routes=[
        Route("/", index), Route("/static/{name}", asset),
        r("/meta", meta), r("/overview", overview), r("/audit", audit), r("/export", export, ("POST",)), r("/repos", repo_status),
        r("/items", items, ("GET", "POST")), r("/items/{ref}", item, ("GET", "PATCH")),
        r("/items/{ref}/status", status, ("POST",)), r("/items/{ref}/link", link, ("POST",)),
        r("/evidence", evidence, ("POST",)),
        r("/connectors", connectors), r("/connectors/{cid}/tools", tools), r("/connectors/{cid}/stop", stop, ("POST",), True),
        r("/runs", runs, ("GET", "POST")), r("/runs/{rid:int}", run), r("/runs/{rid:int}/decide", decide, ("POST",), True),
        r("/boards", board_list), r("/boards/check", board_check, ("POST",)), r("/boards/fabricate", board_fab, ("POST",), True),
        r("/dgca", dgca_state), r("/dgca/pack", dgca_pack, ("POST",)), r("/dgca/documents", dgca_documents, ("POST",)),
        r("/runs/{rid:int}/cancel", cancel, ("POST",), True), r("/automation", automation), r("/automation/switches", switches, ("POST",), True),
        r("/weight", balance), r("/bom", bom_totals), r("/bom/kicad", bom_kicad, ("POST",)), r("/bom/prices", bom_prices, ("POST",)),
        r("/flights/import", flight_import, ("POST",)), r("/progress", progress, ("GET", "POST")), r("/aircraft/{ref}/record", build_record, ("POST",)),
        r("/upload", upload, ("POST",), raw=True), r("/files", download),
        r("/alerts", alerts, ("GET", "POST"), admin=True), r("/alerts/test", alerts_test, ("POST",), admin=True),
        r("/team", team_page, ("GET", "POST"), admin=True), r("/team/{name}", team_remove, ("DELETE",), admin=True),
        r("/team/{name}/token", team_token, ("POST",), admin=True), r("/server", server_settings, ("POST",), admin=True),
        r("/design", system), r("/analysis", analyses, ("GET", "POST")), r("/bench", bench_page, ("GET", "POST")),
        r("/purchasing", purchasing), r("/orders", orders, ("POST",)), r("/orders/{ref}/{step}", order_step, ("POST",)), r("/parts/{ref}/stock", stock, ("POST",), True),
        r("/production", production_page), r("/work", work_start, ("POST",)), r("/work/{ref}/sign", work_sign, ("POST",)), r("/fleet", fleet_page, ("GET", "POST")), r("/fleet/{ref}/done", fleet_done, ("POST",), True),
        r("/builds", builds), r("/security", security), r("/security/verify", security_verify, ("POST",)),
        r("/agents", agents), r("/agents/start", agents, ("POST",), True), r("/agents/settings", agent_settings, ("POST",), admin=True), r("/agents/{rid:int}", agent_job), r("/agents/{rid:int}/{step}", agent_step, ("POST",), True),
        r("/engineeringos", eos_overview), r("/engineeringos/agents", eos_agents), r("/engineeringos/fleet", eos_fleet),
        r("/engineeringos/agents/tokens", eos_tokens, admin=True), r("/engineeringos/agents/{agent}/token", eos_tokens, ("POST",), admin=True), r("/engineeringos/agents/tokens/{token_id}", eos_token_revoke, ("DELETE",), admin=True),
        r("/engineeringos/supervisor", eos_control), r("/engineeringos/supervisor/control", eos_control, ("POST",), admin=True), r("/engineeringos/supervisor/check", eos_check_now, ("POST",), True),
        r("/engineeringos/execution", eos_execution), r("/engineeringos/execution/settings", eos_execution, ("POST",), admin=True), r("/engineeringos/cto", eos_cto, ("POST",), True),
        r("/engineeringos/tasks", eos_tasks, ("GET", "POST")), r("/engineeringos/tasks/{task_id}", eos_task, ("GET", "PATCH")),
        r("/engineeringos/tasks/{task_id}/events", eos_events, ("GET", "POST")), r("/engineeringos/tasks/{task_id}/{step}", eos_task_step, ("POST",)),
        r("/engineeringos/timeline", eos_timeline), r("/engineeringos/findings", eos_findings), r("/engineeringos/report", eos_report),
        r("/engineeringos/reviews", eos_reviews, ("GET", "POST")), r("/engineeringos/reviews/{review_id:int}/{step}", eos_review_step, ("POST",)),
        r("/engineeringos/artifacts", eos_artifacts, ("GET", "POST")), r("/engineeringos/sources", eos_sources, ("GET", "POST")), r("/engineeringos/impact", eos_impact),
        r("/engineeringos/requirements", eos_requirements), r("/engineeringos/requirements/resolve", eos_requirements, ("POST",), True),
        r("/engineeringos/releases", eos_releases, ("GET", "POST")), r("/engineeringos/releases/{release_id}/decide", eos_release_decide, ("POST",), True),
        r("/engineeringos/connectors", eos_connectors), r("/engineeringos/connectors/{cid}/check", eos_probe, ("POST",), True),
        r("/engineeringos/workflow-templates", eos_templates), r("/engineeringos/workflows", eos_workflows, ("GET", "POST")), r("/engineeringos/workflows/{workflow_id}", eos_workflow),
        r("/tools", tool_setup, admin=True), r("/tools/add", tool_setup, ("POST",), admin=True), r("/tools/{cid}/{step}", tool_change, ("POST",), admin=True),
        r("/sign-in", sign_in, ("POST",), public=True), r("/sign-out", sign_out, ("POST",)),
    ])
