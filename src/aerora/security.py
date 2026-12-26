"""Software security: what is inside each product, its licences and known vulnerabilities, and signed releases."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import tomllib
import uuid
from importlib import metadata

import httpx

from . import __version__, issues
from .paths import data_dir, write_private
from .repos import _run
from .store import RuleError, Store, sha256

OSV = "https://api.osv.dev/v1/querybatch"
ECOSYSTEM = {"pypi": "PyPI", "npm": "npm", "cargo": "crates.io"}
PINNED = re.compile(r"^([A-Za-z0-9._-]+)(?:\[[^\]]*\])?\s*==\s*([A-Za-z0-9.!+_-]+)")
LOOSE = re.compile(r"^([A-Za-z0-9._-]+)")
FETCHED = re.compile(r"(?:CPMAddPackage|FetchContent_Declare|ExternalProject_Add)\s*\((.*?)\n\s*\)", re.S)


def _requirement(line: str) -> dict | None:
    line = line.split("#")[0].strip()
    if not line or line.startswith("-"):
        return None
    if m := PINNED.match(line):
        return {"type": "pypi", "name": m[1], "version": m[2]}
    return {"type": "pypi", "name": m[1], "version": None} if (m := LOOSE.match(line)) else None


def _cmake(text: str):
    for block in FETCHED.findall(text):
        body = " ".join(re.sub(r"#.*", "", block).replace('"', " ").split())
        get = lambda *keys: next((m[1] for k in keys if (m := re.search(rf"\b{k}\s+(\S+)", body))), None)  # noqa: E731
        where = get("GITHUB_REPOSITORY", "GIT_REPOSITORY", "URL")
        name = get("NAME") or body.split(" ")[0]
        if where and "${" not in name:
            version = get("GIT_TAG", "VERSION")
            yield {"type": "github" if get("GITHUB_REPOSITORY") else "generic", "name": where if get("GITHUB_REPOSITORY") else name, "version": version, "moving": version in (None, "main", "master", "develop", "HEAD")}


def read_file(name: str, text: str) -> list[dict]:
    """The components that one lock or build file names."""
    out, base = [], name.rsplit("/", 1)[-1].lower()
    try:
        if base.startswith("requirements") and base.endswith(".txt"):
            out = [r for line in text.splitlines() if (r := _requirement(line))]
        elif base in ("uv.lock", "poetry.lock", "cargo.lock"):
            kind = "cargo" if base == "cargo.lock" else "pypi"
            out = [{"type": kind, "name": p["name"], "version": p.get("version")} for p in tomllib.loads(text).get("package", []) if not {"editable", "virtual"} & set(p.get("source") or {} if isinstance(p.get("source"), dict) else {})]
        elif base == "pyproject.toml":
            out = [r for line in tomllib.loads(text).get("project", {}).get("dependencies", []) if (r := _requirement(line))]
        elif base == "package-lock.json":
            for path, p in json.loads(text).get("packages", {}).items():
                if path and p.get("version"):
                    out.append({"type": "npm", "name": p.get("name") or path.split("node_modules/")[-1], "version": p["version"], "licence": p.get("license") if isinstance(p.get("license"), str) else None, "dev": bool(p.get("dev"))})
        elif base == ".gitmodules":
            out = [{"type": "generic", "name": u.strip().removesuffix(".git").split("/", 3)[-1], "version": None} for u in re.findall(r"url\s*=\s*(\S+)", text)]
        elif base == "cmakelists.txt" or base.endswith(".cmake"):
            out = list(_cmake(text))
    except (ValueError, KeyError, TypeError) as e:
        raise RuleError(f"{name} could not be read: {e}") from None
    return [{**c, "from": name} for c in out]


def _licence(dist) -> str | None:
    m = dist.metadata
    named = [c.split(" :: ")[-1] for c in m.get_all("Classifier") or [] if c.startswith("License ::") and c != "License :: OSI Approved"]
    text = m.get("License-Expression") or ", ".join(named) or m.get("License") or ""
    return text.strip().splitlines()[0][:80] if text.strip() else None


def installed() -> list[dict]:
    """The Python packages that this copy of Aerora runs with."""
    seen = {}
    for d in metadata.distributions():
        if (name := d.metadata["Name"]) and not name.lower().startswith("aerora"):
            seen[name.lower()] = {"type": "pypi", "name": name, "version": d.version, "licence": _licence(d), "from": "installed with Aerora"}
    return list(seen.values())


def _public_name(c) -> bool:
    return c["type"] in ECOSYSTEM and bool(c["version"]) and "aerora" not in c["name"].lower()


class Security:
    def __init__(self, store: Store, hub, data=None):
        self.store, self.hub, self.data = store, hub, data
        self.http = lambda: httpx.AsyncClient(timeout=60)

    # ---- components ------------------------------------------------------------
    def _scan(self, repo) -> list[dict]:
        path = (self.store.workspace / repo["path"]).resolve()
        names = _run("git", "ls-files", cwd=path) if (path / ".git").exists() else None
        if names is None:
            raise RuleError(f"{repo['name']} is not on this computer")
        want = re.compile(r"(^|/)(requirements[^/]*\.txt|pyproject\.toml|uv\.lock|poetry\.lock|cargo\.lock|package-lock\.json|\.gitmodules|cmakelists\.txt|[^/]+\.cmake)$", re.I)
        found = []
        for n in names.splitlines():
            if want.search(n) and (path / n).is_file() and (path / n).stat().st_size < 20 * 2**20:
                found += read_file(n, (path / n).read_text(encoding="utf-8", errors="replace"))
        locked = {(c["type"], c["name"].lower()) for c in found if c["version"]}
        return [c for c in found if c["version"] or (c["type"], c["name"].lower()) not in locked]

    def build_sbom(self, actor: str) -> dict:
        """One component list (CycloneDX 1.6) for each product, with what needs a look."""
        third = json.loads((self.store.workspace / "config" / "third_party.json").read_text(encoding="utf-8"))
        repos = json.loads((self.store.workspace / "config" / "repos.json").read_text(encoding="utf-8"))
        folder = self.store.workspace / "reports" / "security" / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        folder.mkdir(parents=True)
        products, skipped = [], []
        for name, get in [("Aerora app", installed), *((r["name"], lambda r=r: self._scan(r)) for r in repos), ("Added by hand", lambda: [{"type": "generic", "from": "config/third_party.json", **c} for c in third["components"]])]:
            try:
                parts = {}
                for c in get():
                    parts.setdefault((c["type"], c["name"].lower(), c.get("version")), c)
                parts = sorted(parts.values(), key=lambda c: (c["type"], c["name"].lower(), c.get("version") or ""))
            except RuleError as e:
                skipped.append({"product": name, "why": str(e)})
                continue
            if not parts:
                continue
            review = [c for c in parts if any(re.search(rf"(?<![A-Za-z]){re.escape(w)}", c.get("licence") or "", re.I) for w in third["review_licences"])]
            commit = next((_run("git", "rev-parse", "HEAD", cwd=(self.store.workspace / r["path"]).resolve()) for r in repos if r["name"] == name), None)
            path = folder / f"{re.sub(r'[^a-z0-9]+', '-', name.lower())}.cdx.json"
            path.write_text(json.dumps(self._cyclonedx(name, commit or __version__, parts), indent=1, ensure_ascii=False), encoding="utf-8")
            ev = self.store.add_evidence(actor, path.relative_to(self.store.workspace), f"Component list: {name}", origin="Aerora security")["ref"]
            products.append({"product": name, "components": len(parts), "evidence": ev, "file": path.relative_to(self.store.workspace).as_posix(), "review": [{"name": c["name"], "licence": c["licence"]} for c in review],
                             "no_licence": [c["name"] for c in parts if not c.get("licence")], "not_pinned": sorted({c["name"] for c in parts if not c.get("version") or c.get("moving")}),
                             "check": [{"type": c["type"], "name": c["name"], "version": c["version"]} for c in parts if _public_name(c)]})
        self.store.save_setting("security.sbom", {"at": f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')}", "products": products, "skipped": skipped})
        return {"products": [{k: v for k, v in p.items() if k != "check"} for p in products], "skipped": skipped}

    @staticmethod
    def _cyclonedx(name, version, parts) -> dict:
        def component(i, c):
            purl = f"pkg:{c['type']}/{c['name'].replace('@', '%40')}" + (f"@{c['version']}" if c.get("version") else "")
            return {"type": "library", "bom-ref": f"{i}-{c['name']}", "name": c["name"], **({"version": c["version"]} if c.get("version") else {}), "purl": purl,
                    **({"licenses": [{"license": {"name": c["licence"]}}]} if c.get("licence") else {}), "properties": [{"name": "aerora:from", "value": c["from"]}]}
        return {"bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
                "metadata": {"timestamp": f"{dt.datetime.now(dt.UTC):%Y-%m-%dT%H:%M:%SZ}", "component": {"type": "application", "name": name, "version": version, "bom-ref": "product"}, "tools": {"components": [{"type": "application", "name": "Aerora", "version": __version__}]}},
                "components": [component(i, c) for i, c in enumerate(parts)]}

    async def vulnerabilities(self, run_id, a) -> dict:
        """Ask the public OSV database. Only names and versions of public packages are sent."""
        sbom = self.store.setting("security.sbom")
        if not sbom:
            raise RuleError("Make the component lists first")
        hits, gaps = {}, []
        async with self.http() as http:
            for p in sbom["products"]:
                found, rows = [], p["check"]
                for i in range(0, len(rows), 500):
                    part = rows[i:i + 500]
                    try:
                        res = await http.post(OSV, json={"queries": [{"package": {"name": c["name"], "ecosystem": ECOSYSTEM[c["type"]]}, "version": c["version"]} for c in part]})
                        res.raise_for_status()
                        answers = res.json()["results"]
                    except (httpx.HTTPError, ValueError, KeyError) as e:
                        raise RuleError(f"The vulnerability database could not be read: {e}") from None
                    if len(answers) != len(part):
                        raise RuleError("The vulnerability database gave an incomplete answer")
                    found += [{"name": c["name"], "version": c["version"], "ids": sorted(v["id"] for v in r["vulns"])} for c, r in zip(part, answers) if r and r.get("vulns")]
                hits[p["product"]] = found
                if p["components"] > len(rows):
                    gaps.append(f"{p['product']}: {p['components'] - len(rows)} components are not in a package index, so they were not checked")
        made = {}
        for p in sbom["products"]:
            rows = {f"{c['name']}@{c['version']}": (f"{p['product']}: known vulnerability in {c['name']} {c['version']}", "high", ", ".join(c["ids"])[:900]) for c in hits[p["product"]]}
            made[p["product"]] = await asyncio.to_thread(issues.sync, self.store, "system:security", f"osv:{p['product']}", "security", rows, p["evidence"], "OSV vulnerability check")
        self.store.save_setting("security.osv", {"at": f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')}", "found": hits, "not_checked": gaps})
        return {"found": hits, "not_checked": gaps, "issues": made}

    # ---- signed releases -----------------------------------------------------------
    def _key(self):
        """This computer's signing key, made on first use. It never leaves the app's data folder."""
        from cryptography.hazmat.primitives import serialization as s
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        path = (self.data or data_dir()) / "release-signing.key"
        if not path.exists():
            write_private(path, Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode())
        return s.load_pem_private_key(path.read_bytes(), None)

    def public_key(self) -> str:
        from cryptography.hazmat.primitives import serialization as s
        return self._key().public_key().public_bytes(s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo).decode()

    def sign(self, run_id, a) -> dict:
        """Sign the files of a released release. The person who approves this call is named in the signed list."""
        rel = self.store.get(a["release"])
        if rel["kind"] != "release" or rel["status"] != "released":
            raise RuleError(f"{a['release']} is not a released release")
        files = []
        for e in (i for i in rel["links"] if i["kind"] == "evidence"):
            self.store.check_evidence(e)
            files.append({"evidence": e["ref"], "path": e["data"]["path"], "sha256": e["data"]["sha256"], "size": e["data"]["size"]})
        if not files:
            raise RuleError(f"Link the release files to {rel['ref']} as evidence first")
        body = json.dumps({"release": rel["ref"], "title": rel["title"], "version": rel["data"].get("version"), "area": rel["data"].get("area"), "signed_at": f"{dt.datetime.now(dt.UTC):%Y-%m-%dT%H:%M:%SZ}", "approved_by": self.hub.run(run_id)["decided_by"], "files": files}, indent=1, ensure_ascii=False).encode()
        folder = self.store.workspace / "reports" / "releases" / rel["ref"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "manifest.json").write_bytes(body)
        (folder / "manifest.sig").write_text(self._key().sign(body).hex(), encoding="utf-8")
        (folder / "public-key.pem").write_text(self.public_key(), encoding="utf-8")
        with self.store.tx():
            self.store.log(f"workflow:run-{run_id}", "sign", rel["ref"], {"files": files})
        return {"release": rel["ref"], "files": len(files), "manifest": f"reports/releases/{rel['ref']}/manifest.json", "next": "Keep a safe copy of release-signing.key from the app's data folder. Give the public key to whoever checks the release."}

    def verify(self, ref: str) -> dict:
        """Check a release against this computer's own key, then every file against the signed list."""
        from cryptography.exceptions import InvalidSignature
        rel = self.store.get(ref)
        folder = self.store.workspace / "reports" / "releases" / rel["ref"]
        if rel["kind"] != "release" or not (folder / "manifest.json").is_file():
            raise RuleError(f"{ref} is not signed")
        body = (folder / "manifest.json").read_bytes()
        try:
            self._key().public_key().verify(bytes.fromhex((folder / "manifest.sig").read_text(encoding="utf-8").strip()), body)
        except (InvalidSignature, ValueError, OSError):
            raise RuleError(f"The signature of {ref} is not valid. Do not use these files") from None
        m = json.loads(body)
        if m["release"] != rel["ref"]:
            raise RuleError(f"This signature belongs to {m['release']}")
        problems = [f["path"] for f in m["files"] if not (p := self.store.inside(f["path"])).is_file() or sha256(p) != f["sha256"]]
        return {"release": rel["ref"], "status": rel["status"], "valid": not problems, "changed_files": problems, "manifest": m}

    def require_signed(self, ref: str, digest: str):
        if not ref:
            raise RuleError("Name the signed release that this image belongs to, or use the purpose 'bench'")
        v = self.verify(ref)
        if v["status"] != "released" or not v["valid"]:
            raise RuleError(f"{ref} is {v['status']}" if v["valid"] else f"Files of {ref} changed after signing: {', '.join(v['changed_files'])}")
        if digest not in {f["sha256"] for f in v["manifest"]["files"]}:
            raise RuleError(f"This image is not part of {ref}")

    def overview(self) -> dict:
        signed = []
        for r in self.store.items("release"):
            if (self.store.workspace / "reports" / "releases" / r["ref"] / "manifest.json").is_file():
                try:
                    v = self.verify(r["ref"])
                    signed.append({"ref": r["ref"], "title": r["title"], "valid": v["valid"], "problem": ", ".join(v["changed_files"]), "signed_at": v["manifest"]["signed_at"], "approved_by": v["manifest"]["approved_by"]})
                except RuleError as e:
                    signed.append({"ref": r["ref"], "title": r["title"], "valid": False, "problem": str(e)})
        sbom = self.store.setting("security.sbom")
        return {"sbom": sbom and sbom | {"products": [{k: v for k, v in p.items() if k != "check"} for p in sbom["products"]]}, "osv": self.store.setting("security.osv"), "signed": signed,
                "releases": [{"ref": r["ref"], "title": r["title"]} for r in self.store.items("release") if r["status"] == "released"]}

    def register(self, wf):
        wf.add("make_component_lists", "read", "Write a software component list (SBOM) with licences for the app and each linked repository.", {}, lambda run, a: asyncio.to_thread(self.build_sbom, f"workflow:run-{run}"))
        wf.add("check_vulnerabilities", "write", "Look up the listed public packages in the OSV vulnerability database. Package names and versions are sent to api.osv.dev.", {}, self.vulnerabilities)
        wf.add("sign_release", "critical", "Sign the evidence files of a released release with this computer's key.", {"release": {"type": "string"}}, lambda run, a: asyncio.to_thread(self.sign, run, a), ["release"])
