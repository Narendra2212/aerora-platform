"""Phone (ntfy) and email alerts. Off until a person turns them on.

Messages say that something needs attention, never what the design, the tool
input or the result is, because they pass through outside services.
"""
from __future__ import annotations

import os
import queue
import re
import secrets
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage

import httpx

from .hub import LOCAL
from .store import RuleError, Store, is_human, now

DEFAULTS = {"phone": False, "ntfy_server": "https://ntfy.sh", "ntfy_topic": "", "email": False, "email_to": "", "smtp_host": "", "smtp_port": 465, "smtp_user": ""}


class Alerts:
    retry_s = 20

    def __init__(self, store: Store):
        self.store, self._queue, self._thread = store, queue.Queue(maxsize=100), None

    def config(self) -> dict:
        return DEFAULTS | (self.store.setting("alerts") or {})

    def view(self) -> dict:
        return self.config() | {"password_set": bool(os.environ.get("AERORA_SMTP_PASSWORD")), "last_error": self.store.setting("alerts.error"), "last_sent": self.store.setting("alerts.sent")}

    def save(self, actor, new) -> dict:
        if not is_human(actor):
            raise RuleError("Only a person can change alerts")
        c = self.config() | {k: v for k, v in new.items() if k in DEFAULTS}
        c["phone"], c["email"], c["smtp_port"] = c["phone"] is True, c["email"] is True, int(c["smtp_port"])
        if c["phone"]:
            c["ntfy_topic"] = c["ntfy_topic"] or f"aerora-{secrets.token_urlsafe(16)}"  # anyone who knows the topic can read it
            if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", c["ntfy_topic"]):
                raise RuleError("The topic must be 16 to 64 letters, digits, - or _. Leave it empty to get a random one")
            if not c["ntfy_server"].startswith("https://"):
                raise RuleError("The ntfy server address must start with https://")
        if c["email"]:
            if not all(c[k] for k in ("email_to", "smtp_host", "smtp_user")):
                raise RuleError("Email needs an address, a mail server and a user name")
            if any(ch in c[k] for k in ("email_to", "smtp_user") for ch in "\r\n"):
                raise RuleError("The email address is not valid")
        self.store.save_setting("alerts", c)
        with self.store.tx():
            self.store.log(actor, "alerts", "settings", {"phone": c["phone"], "email": c["email"]})
        return self.view()

    def send(self, priority: str, text: str):
        """Never blocks and never raises: an alert must not stop the work that caused it."""
        c = self.config()
        if not (c["phone"] or c["email"]):
            return
        if not self._thread or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()
        try:
            self._queue.put_nowait((priority, text))
        except queue.Full:
            pass

    def _work(self):
        while True:
            priority, text = self._queue.get()
            for attempt in range(3):
                try:
                    self.deliver(priority, text)
                    self.store.save_setting("alerts.sent", now())
                    self.store.save_setting("alerts.error", None)
                    break
                except Exception as e:  # noqa: BLE001 - shown on the settings page
                    self.store.save_setting("alerts.error", f"{now()}: {type(e).__name__}: {str(e)[:200]}")
                    time.sleep(self.retry_s * (attempt + 1))

    def deliver(self, priority, text):
        c, failed = self.config(), []
        for on, way in ((c["phone"], self._phone), (c["email"], self._email)):
            if on:
                try:
                    way(c, priority, text)
                except Exception as e:  # noqa: BLE001 - the other way still gets its chance
                    failed.append(f"{way.__name__[1:]}: {e}")
        if failed:
            raise RuntimeError("; ".join(failed))

    @staticmethod
    def _phone(c, priority, text):
        httpx.post(f"{c['ntfy_server'].rstrip('/')}/{c['ntfy_topic']}", content=text.encode(), timeout=15,
                   headers={"Title": "Aerora", "Priority": priority}).raise_for_status()

    @staticmethod
    def _email(c, priority, text):
        if not (password := os.environ.get("AERORA_SMTP_PASSWORD")):
            raise RuntimeError("the AERORA_SMTP_PASSWORD environment variable is not set")
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = "Aerora needs your attention", c["smtp_user"], c["email_to"]
        msg.set_content(text)
        context = ssl.create_default_context()
        if c["smtp_port"] == 465:
            server = smtplib.SMTP_SSL(c["smtp_host"], 465, timeout=20, context=context)
        else:
            server = smtplib.SMTP(c["smtp_host"], c["smtp_port"], timeout=20)
        with server:
            if c["smtp_port"] != 465:
                server.starttls(context=context)
            server.login(c["smtp_user"], password)
            server.send_message(msg)

    def on_run(self, kind, run):
        if kind == "approval":
            waiting = len(self.store.rows("SELECT id FROM runs WHERE status='pending'"))
            self.send("high", f"An approval is waiting in Aerora ({waiting} in total).")
        elif not run["requested_by"].startswith("workflow:") and (run["risk"] != "read" or run["connector"] == LOCAL):
            self.send("high", f"Aerora job {run['id']} {'failed' if kind == 'failed' else 'ended without an answer and needs a check'}.")
