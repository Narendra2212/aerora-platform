"""The local web API behind the window, the agent server and nothing else.

It listens on 127.0.0.1 only. The window holds the person's token; agents hold
another one, which can read and propose but never approve.
"""
from __future__ import annotations

import contextlib
import getpass
import hmac
import json
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from . import __version__, dgca, repos
from .boards import Boards, find_cli
from .hub import Hub
from .kinds import KINDS
from .store import RuleError, Store, is_human

WEB = Path(__file__).parent / "web"
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
COOKIE = "aerora_session"


def create_app(store: Store, hub: Hub, ui_token: str, agent_token: str, port: int) -> Starlette:
    boards = Boards(store)
    human = f"human:{getpass.getuser()}"
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    same = lambda a, b: hmac.compare_digest(a.encode(), b.encode())  # noqa: E731

    def actor(req: Request) -> str | None:
        bearer = req.headers.get("authorization", "").removeprefix("Bearer ")
        if bearer and same(bearer, agent_token):
            return "agent:" + "".join(c for c in req.headers.get("x-agent", "claude") if c.isalnum() or c in "-_")[:40]
        if same(req.cookies.get(COOKIE, ""), ui_token):
            return human
        return None

    def api(fn, person=False):
        async def handler(req: Request):
            if req.headers.get("host") not in hosts:  # stops DNS-rebinding pages from reaching the app
                return JSONResponse({"error": "Wrong host"}, 403)
            who = actor(req)
            if not who:
                return JSONResponse({"error": "Not signed in. Reopen the app window."}, 401)
            if person and not is_human(who):
                return JSONResponse({"error": "Only a person can do this"}, 403)
            body = {}
            if req.method != "GET":
                origin = req.headers.get("origin")
                if origin and origin not in {f"http://{h}" for h in hosts}:
                    return JSONResponse({"error": "Wrong origin"}, 403)
                try:
                    body = await req.json()
                except ValueError:
                    return JSONResponse({"error": "The request is not valid JSON"}, 400)
                if not isinstance(body, dict):
                    return JSONResponse({"error": "The request must be a JSON object"}, 400)
            try:
                return JSONResponse(await fn(req, who, body))
            except RuleError as e:
                return JSONResponse({"error": str(e)}, 409)
            except KeyError as e:
                return JSONResponse({"error": f"Not found or missing: {e.args[0]}"}, 404)
            except (TypeError, ValueError) as e:
                return JSONResponse({"error": f"Bad request: {e}"}, 400)
        return handler

    thread = run_in_threadpool

    async def meta(req, who, b):
        return {"version": __version__, "actor": who, "workspace": str(store.workspace), "kicad": bool(find_cli()),
                "kinds": {k: {**{f: v[f] for f in ("label", "statuses", "fields")}, "human": sorted(v["human"]), "locked": sorted(v["locked"])}
                          for k, v in KINDS.items()}}

    async def overview(req, who, b):
        issues = [i for i in store.items("issue") if i["status"] != "closed"]
        reqs, tasks, groups = store.items("requirement"), store.items("task"), await thread(dgca.readiness, store)
        return {"pending": len(store.rows("SELECT id FROM runs WHERE status='pending'")),
                "unknown_runs": len(store.rows("SELECT id FROM runs WHERE status='unknown'")),
                "issues": sorted((i for i in issues if i["data"].get("severity") in ("critical", "high")),
                                 key=lambda i: i["data"]["severity"] != "critical"),
                "open_issues": len(issues), "requirements": len(reqs),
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
        return await thread(boards.check, who, b["path"])

    async def board_fab(req, who, b):
        return await thread(boards.fabricate, who, b["path"])

    async def dgca_state(req, who, b):
        return {"groups": await thread(dgca.readiness, store), "notice": dgca.NOTICE}

    async def dgca_pack(req, who, b):
        return await thread(dgca.build_pack, store, who)

    async def repo_status(req, who, b):
        return await thread(repos.status, store.workspace)

    async def audit(req, who, b):
        rows = store.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 300")
        return {"broken_at": await thread(store.verify_audit), "entries": [r | {"detail": json.loads(r["detail"])} for r in rows]}

    async def export(req, who, b):
        return await thread(store.export, who)

    async def index(req: Request):
        if req.headers.get("host") not in hosts:
            return Response("Wrong host", 403)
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
        yield
        await hub.close()

    r = lambda path, fn, methods=("GET",), person=False: Route("/api" + path, api(fn, person), methods=list(methods))  # noqa: E731
    return Starlette(lifespan=lifespan, routes=[
        Route("/", index), Route("/static/{name}", asset),
        r("/meta", meta), r("/overview", overview), r("/audit", audit), r("/export", export, ("POST",)), r("/repos", repo_status),
        r("/items", items, ("GET", "POST")), r("/items/{ref}", item, ("GET", "PATCH")),
        r("/items/{ref}/status", status, ("POST",)), r("/items/{ref}/link", link, ("POST",)),
        r("/evidence", evidence, ("POST",)),
        r("/connectors", connectors), r("/connectors/{cid}/tools", tools), r("/connectors/{cid}/stop", stop, ("POST",), True),
        r("/runs", runs, ("GET", "POST")), r("/runs/{rid:int}", run), r("/runs/{rid:int}/decide", decide, ("POST",), True),
        r("/boards", board_list), r("/boards/check", board_check, ("POST",)), r("/boards/fabricate", board_fab, ("POST",), True),
        r("/dgca", dgca_state), r("/dgca/pack", dgca_pack, ("POST",)),
    ])
