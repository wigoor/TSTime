"""Runs a Flex sync in its own process, so the app never loads Playwright.

The app starts `python -m tstime.flex_child`, writes one JSON job line to its
stdin and then talks to it in JSON lines:

  child -> app   {"t": "log", "m": text}
                 {"t": "ask", "title", "text", "png"}        -> app answers {"answer": bool}
                 {"t": "input", "text", "png", "field", "option"}
                                                             -> {"answer": str|null, "ticked": bool}
                 {"t": "done", "d": "YYYY-MM-DD", "ok": bool, "msg": text}
                 {"t": "catalog", "activities": [...], "projects": [...]}
                 {"t": "settings", "flex": {...}}            (values the app should save)
                 {"t": "rows", "d": "YYYY-MM-DD", "rows": [...]}  (job mode "fetch": what Flex has)
                 {"t": "saldo", "saldo": {"period", "values"}}   (this month's Saldon)
                 {"t": "failed", "msg": text}                (the whole job stopped)

A job is {"cfg", "username", "password"} plus either "plan" (send: [[day, rows]])
or "mode": "fetch" with "days": [day, ...], or "mode": "saldo" (just the Saldon).

Pictures ("png") are base64. When the sync ends the process exits, and with it
Playwright, its driver and the browser: the app's memory goes back to where it was.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import fields
from datetime import date

from .config import Config
from .store import FlexRow

# settings that the sync can learn and the app should keep
LEARNED = ("anstallning_id",)


class ChildConfig(Config):
    """The app's settings, passed in. save() asks the app to save instead: the app
    owns config.json, and its copy would otherwise overwrite ours."""

    def __init__(self, data: dict, send):
        dict.__init__(self, data)
        self.path = None
        self._send = send

    def save(self) -> None:
        self._send({"t": "settings", "flex": {k: self.flex.get(k, "") for k in LEARNED}})


def main() -> None:
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr  # stray prints must not mix with the messages

    def send(msg: dict) -> None:
        out.write(json.dumps(msg) + "\n")
        out.flush()

    def recv() -> dict:
        line = sys.stdin.readline()
        if not line:
            raise SystemExit("the app went away")
        return json.loads(line)

    def b64(png: bytes | None) -> str:
        return base64.b64encode(png).decode() if png else ""

    job = json.loads(sys.stdin.readline())
    from .flex import FlexError, fetch_days, fetch_saldo, sync_days   # Playwright loads here, in this process only

    cfg = ChildConfig(job["cfg"], send)
    names = {f.name for f in fields(FlexRow)}
    plan = [(date.fromisoformat(d), [FlexRow(**{k: v for k, v in r.items() if k in names}) for r in rows])
            for d, rows in job.get("plan", [])]
    if job.get("mode") == "fetch":
        plan = [(date.fromisoformat(d), []) for d in job["days"]]
    reported: set[str] = set()

    def log(text: str) -> None:
        send({"t": "log", "m": text})

    def ask(title: str, text: str, png: bytes | None = None) -> bool:
        send({"t": "ask", "title": title, "text": text, "png": b64(png)})
        return bool(recv().get("answer"))

    def ask_input(text: str, png: bytes | None, field: str, option: str | None = None):
        send({"t": "input", "text": text, "png": b64(png), "field": field, "option": option or ""})
        r = recv()
        return (r.get("answer"), bool(r.get("ticked"))) if option else r.get("answer")

    def on_done(d: date, ok: bool, msg: str) -> None:
        reported.add(d.isoformat())
        send({"t": "done", "d": d.isoformat(), "ok": ok, "msg": msg})

    def fail_rest(msg: str) -> None:
        for d, _ in plan:
            if d.isoformat() not in reported:
                on_done(d, False, msg)

    catalog = lambda a, p: send({"t": "catalog", "activities": a, "projects": p})
    saldo = lambda s: send({"t": "saldo", "saldo": s})
    login = dict(ask_input=ask_input, username=job.get("username"), password=job.get("password"),
                 on_catalog=catalog)
    try:
        if job.get("mode") == "saldo":
            fetch_saldo(cfg, log, saldo, **login)
        elif job.get("mode") == "fetch":
            def on_rows(d: date, rows: list[FlexRow]) -> None:
                send({"t": "rows", "d": d.isoformat(), "rows": [vars(r) for r in rows]})
                on_done(d, True, "read")
            fetch_days(cfg, [d for d, _ in plan], log, on_rows, lambda d, msg: on_done(d, False, msg),
                       on_saldo=saldo, **login)
        else:
            sync_days(cfg, plan, log, ask, on_done, on_saldo=saldo, **login)
    except FlexError as e:
        log(f"Flex: {e}")
        send({"t": "failed", "msg": str(e)})
        fail_rest(str(e))
    except Exception as e:
        log(f"Error: {e!r}")
        send({"t": "failed", "msg": repr(e)})
        fail_rest(repr(e))


if __name__ == "__main__":
    main()
