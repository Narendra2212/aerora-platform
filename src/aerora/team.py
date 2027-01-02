"""People on a shared server: roles, passwords, sessions and agent tokens."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
import time
from pathlib import Path

from .store import RuleError, Store, now

ROLES = {"viewer": "Read only", "engineer": "Edit records and ask for tool runs", "approver": "Approve, close and release", "admin": "Approve, and manage people and settings"}


def _hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26).hex()}"


def _same(password: str, stored: str) -> bool:
    return hmac.compare_digest(_hash(password, bytes.fromhex(stored.split("$")[0])), stored)


digest = lambda token: hashlib.sha256(token.encode()).hexdigest()  # noqa: E731
_NOBODY = _hash(secrets.token_urlsafe())


class Team:
    HOURS, TRIES, WAIT_S = 12, 5, 300

    def __init__(self, store: Store):
        self.store, self._sessions, self._failed = store, {}, {}

    def list(self) -> list[dict]:
        return [{**{k: u[k] for k in ("name", "role", "created_at")}, "agent": bool(u["agent"])} for u in self.store.rows("SELECT * FROM users ORDER BY name")]

    def _user(self, name) -> dict | None:
        found = self.store.rows("SELECT * FROM users WHERE name=?", name)
        return found[0] if found else None

    def save(self, actor, name, role, password=None) -> list[dict]:
        name = str(name).strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,30}", name):
            raise RuleError("A user name has 2 to 31 lower-case letters, digits, dots, dashes or underscores")
        if name in ("engineeringos", "aerora"):
            raise RuleError("This name is kept for the platform's own agents")
        if role not in ROLES:
            raise RuleError(f"The role must be one of {', '.join(ROLES)}")
        old = self._user(name)
        if password and not 12 <= len(password) <= 200:
            raise RuleError("The password needs 12 to 200 characters")
        if not old and not password:
            raise RuleError("Set a password for the new person")
        with self.store.tx():
            self.store.db.execute("INSERT INTO users VALUES(?,?,?,NULL,?) ON CONFLICT(name) DO UPDATE SET role=excluded.role, password=excluded.password",
                                  (name, role, _hash(password) if password else old["password"], now()))
            self.store.log(actor, "user-saved", name, {"role": role, "password_changed": bool(password)})
        return self.list()

    def remove(self, actor, name) -> list[dict]:
        with self.store.tx():
            if not self.store.db.execute("DELETE FROM users WHERE name=?", (name,)).rowcount:
                raise RuleError(f"Unknown user '{name}'")
            self.store.log(actor, "user-removed", name)
        return self.list()

    def sign_in(self, name, password, address) -> str:
        name, key = str(name).strip().lower(), None
        for key in ((name, address), address):
            count, since = self._failed.get(key, (0, 0))
            if count >= (self.TRIES if isinstance(key, tuple) else self.TRIES * 4) and time.monotonic() - since < self.WAIT_S:
                raise RuleError("Too many failed attempts. Try again in five minutes")
        user = self._user(name)
        if not _same(str(password)[:200], user["password"] if user else _NOBODY) or not user:
            if len(self._failed) > 10_000:
                self._failed.clear()
            for key in ((name, address), address):
                count, since = self._failed.get(key, (0, 0))
                self._failed[key] = (count + 1 if time.monotonic() - since < self.WAIT_S else 1, time.monotonic())
            raise RuleError("The user name or password is wrong")
        self._failed.pop((name, address), None)
        token = secrets.token_urlsafe(32)
        self._sessions = {k: v for k, v in self._sessions.items() if v["until"] > time.monotonic()}
        self._sessions[digest(token)] = {"name": name, "password": user["password"], "until": time.monotonic() + self.HOURS * 3600}
        with self.store.tx():
            self.store.log(f"human:{name}" if user["role"] in ("approver", "admin") else f"member:{name}", "sign-in", name)
        return token

    def sign_out(self, token):
        self._sessions.pop(digest(token or ""), None)

    def by_session(self, token) -> dict | None:
        s = self._sessions.get(digest(token or ""))
        user = self._user(s["name"]) if s and s["until"] > time.monotonic() else None
        return user if user and user["password"] == s["password"] else None  # a new password ends old sessions

    def new_agent_token(self, actor, name) -> str:
        token = f"aer_{secrets.token_urlsafe(32)}"
        with self.store.tx():
            if not self.store.db.execute("UPDATE users SET agent=? WHERE name=?", (digest(token), name)).rowcount:
                raise RuleError(f"Unknown user '{name}'")
            self.store.log(actor, "agent-token", name)
        return token

    def by_agent_token(self, token) -> dict | None:
        found = self.store.rows("SELECT * FROM users WHERE agent=?", digest(token))
        return found[0] if found else None


def actor(user: dict) -> str:
    return f"{'human' if user['role'] in ('approver', 'admin') else 'member' if user['role'] == 'engineer' else 'viewer'}:{user['name']}"


def addresses() -> list[str]:
    """The names and private addresses under which other computers can reach this one."""
    host = socket.gethostname().lower()
    out = {host}
    try:
        out |= {i[4][0] for i in socket.getaddrinfo(host, None, socket.AF_INET)}
    except OSError:
        pass
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # sends nothing; it only asks the system which address it would use
            out.add(s.getsockname()[0])
        except OSError:
            pass
    return sorted(a for a in out if not a.startswith("127."))


def certificate(folder: Path, names: list[str]) -> tuple[Path, Path, str]:
    """A self-signed certificate for these names. Returns its files and its SHA-256 fingerprint."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from .paths import write_private
    folder.mkdir(parents=True, exist_ok=True)
    cert_file, key_file, today = folder / "aerora-cert.pem", folder / "aerora-key.pem", dt.datetime.now(dt.timezone.utc)

    def alt(n):
        try:
            return x509.IPAddress(ipaddress.ip_address(n))
        except ValueError:
            return x509.DNSName(n)
    wanted = [alt(n) for n in names]
    if cert_file.exists() and key_file.exists():
        cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
        have = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if all(w in have for w in wanted) and cert.not_valid_after_utc > today + dt.timedelta(days=14):
            return cert_file, key_file, cert.fingerprint(hashes.SHA256()).hex(":").upper()
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Aerora server")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(today - dt.timedelta(minutes=5)).not_valid_after(today + dt.timedelta(days=397))
            .add_extension(x509.SubjectAlternativeName(wanted), False).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), True).sign(key, hashes.SHA256()))
    write_private(key_file, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_file, key_file, cert.fingerprint(hashes.SHA256()).hex(":").upper()
