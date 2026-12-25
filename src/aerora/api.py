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

from . import __version__, bom, dgca, dgca_docs, flightlog, issues, reports, repos, team, weight
from .boards import find_cli
from .hub import Hub
from .kinds import KINDS
from .services import Services
from .store import RuleError, Store, is_human

WEB = Path(__file__).parent / "web"
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
COOKIE, TEAM_COOKIE = "aerora_session", "__Host-aerora-team"
MAX_BODY, MAX_UPLOAD = 10 * 2**20, flightlog.LIMIT
UPLOADS, DOWNLOADS = {".csv", ".tlog", ".ulg"}, {".docx", ".pdf", ".zip", ".csv", ".json", ".step"}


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
        if network:
            if bearer:
                user = people.by_agent_token(bearer)
                return user and (f"viewer:{user['name']}" if user["role"] == "viewer" else f"agent:{user['name']}/{agent}")
            user = people.by_session(req.cookies.get(TEAM_COOKIE))
            req.state.admin = bool(user) and user["role"] == "admin"
            return user and team.actor(user)
        if bearer and same(bearer, agent_token):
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
            return await hub.request(who, b["connector"], b["tool"], b.get("args"), b.get("reason", ""))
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
            raise RuleError("Only .csv, .tlog and .ulg files can be uploaded")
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
        if name not in ("app.js", "style.css"):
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
        r("/sign-in", sign_in, ("POST",), public=True), r("/sign-out", sign_out, ("POST",)),
    ])
