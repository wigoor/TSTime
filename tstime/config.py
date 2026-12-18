"""Settings, file locations and stored credentials."""
from __future__ import annotations

import copy
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from . import catalog

APP = "TSTime"
KEYRING_SERVICE = "TSTime FlexHRM"
# The app used to be called WigTime: its data folders and saved password are
# taken over the first time TSTime runs.
OLD_APP = "WigTime"
OLD_KEYRING_SERVICE = "WigTime FlexHRM"
IS_WINDOWS = sys.platform == "win32"


def _app_dir(base: Path) -> Path:
    """base/TSTime, moved over from base/WigTime if only the old one exists."""
    d, old = base / APP, base / OLD_APP
    if not d.exists() and old.is_dir():
        try:
            old.rename(d)
            if (d / "wigtime.log").exists() and not (d / "tstime.log").exists():
                (d / "wigtime.log").rename(d / "tstime.log")
        except OSError:
            pass  # e.g. in use: start fresh rather than fail
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_dir() -> Path:
    if IS_WINDOWS:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return _app_dir(base)


def themes_dir() -> Path:
    """The user's own color themes, one JSON file each."""
    return data_dir() / "themes"


def log_path() -> Path:
    return data_dir() / "tstime.log"


def browser_profile_dir() -> Path:
    """Persistent browser profile, so the Flex login survives between runs."""
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or data_dir())
        d = _app_dir(base) / "browser"
    else:
        d = data_dir() / "browser"
    d.mkdir(parents=True, exist_ok=True)
    return d


DEFAULTS: dict = {
    "target_hours": 8.0,
    # A day more than this many hours past the target turns light red (0 = never).
    "overwork_hours": 1.0,
    # Color theme: "Dark", "Light" or the name of one in the themes folder.
    "theme": "Dark",
    # UI font: "System" or any family from a font file in tstime/fonts/.
    "font": "Dosis",
    # Keep the window on top of other windows (the Pin button).
    "pin_on_top": False,
    # Times are rounded to the nearest this many minutes when sent to Flex.
    # 1 = nearest minute, the finest Flex takes. No time is dropped either way.
    "round_minutes": 1,
    # Button labels are also the text typed into Flex's autocomplete, so they
    # must match the Flex names (matching ignores case).
    "activities": ["Meeting", "Testing", "Programming"],
    "projects": ["General development", "DevOps"],
    # How many projects the Project bar holds (2-6). A project picked from
    # "Other project…" takes the slot of the least recently used one.
    "project_slots": 4,
    # Set once data has been read from Flex: TSTime stops offering to get the
    # last two weeks at startup.
    "first_fetch_done": False,
    # Projects by last use, most recent first.
    "recent_projects": [],
    # The last Saldon read from Flex ({"period", "values", "read_at"}) and one
    # Flextid/Komptid reading per day, to show how they move.
    "saldo": {},
    "saldo_history": [],
    # Changing activity/project within this many minutes of starting an entry
    # changes that entry instead of starting another one.
    "adjust_minutes": 2,
    # Deleting today's newest entry continues the one before it, if that one
    # ended less than this many minutes ago.
    "resume_minutes": 10,
    # Full Flex lists ("<code> - <name>") for the "Other" pickers.
    "flex_activities": catalog.ACTIVITIES,
    "flex_projects": catalog.PROJECTS,
    "flex": {
        "base_url": "https://web.flexhrm.com",
        # Learned automatically the first time the Tidrapport page is opened.
        "anstallning_id": "",
        "username": "",
        # "msedge" uses the Edge that ships with Windows; "chrome" uses installed
        # Chrome; "" uses Playwright's own Chromium (`playwright install chromium`).
        "browser_channel": "msedge" if IS_WINDOWS else "",
        "headless": False,
        # False = fill the rows, then let you check them in the browser before Spara.
        "auto_save": False,
        # True = after saving, also press Status > "Klarmarkera dag".
        "mark_ready": False,
        "work_code": "Arbetstid",
        "lunch_code": "Lunch/Rast",
        "activity_column": "Aktivitet",
        "project_column": "Projekt",
        # Pause before every browser action (ms). 0 = full speed; raise it to watch.
        "slow_mo_ms": 0,
        # Give up when Flex shows no progress (new page, login step, answer) for this long.
        "login_timeout_s": 60,
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


SLOTS_MIN, SLOTS_MAX = 2, 6
RECENT_KEEP = 30


def update_catalog(cfg: "Config", activities: list[str], projects: list[str]) -> str:
    """Store the activity/project lists read from Flex. Returns what happened, for the log.
    A list that shrank to less than half is kept as it was: probably a partial read."""
    from datetime import datetime
    notes = []
    for key, new, what in (("flex_activities", activities, "activities"), ("flex_projects", projects, "projects")):
        old = cfg.get(key) or []
        if len(new) < len(old) / 2:
            notes.append(f"kept the {len(old)} {what} (Flex gave only {len(new)})")
            continue
        added = len(set(new) - set(old))
        removed = len(set(old) - set(new))
        cfg[key] = list(new)
        notes.append(f"{len(new)} {what}" + (f" ({added} new, {removed} gone)" if added or removed else ""))
    cfg["flex_catalog_updated"] = datetime.now().isoformat(timespec="seconds")
    cfg.save()
    return "Lists from Flex: " + ", ".join(notes) + "."


def fit_bar(bar: list[str], recent: list[str], slots: int) -> list[str]:
    """Drop the least recently used projects until `bar` fits in `slots`."""
    bar = list(dict.fromkeys(p for p in bar if p))
    rank = {p: i for i, p in enumerate(recent)}
    while len(bar) > slots:
        # never used counts as oldest; among equals the rightmost goes first
        bar.pop(max(reversed(range(len(bar))), key=lambda i: rank.get(bar[i], len(recent))))
    return bar


FLEX_OUT, KOMP_OUT = "Utgående Flextid", "Utgående Komptid"


def record_saldo(cfg: dict, saldo: dict, now: datetime | None = None, keep: int = 120) -> None:
    """Keep the Saldon just read from Flex, and today's Flextid/Komptid in the history."""
    now = now or datetime.now()
    cfg["saldo"] = {**saldo, "read_at": now.isoformat(timespec="seconds")}
    v = saldo.get("values", {})
    entry = {"date": now.date().isoformat(), "flex": v.get(FLEX_OUT), "komp": v.get(KOMP_OUT)}
    hist = [h for h in cfg.get("saldo_history", []) if h.get("date") != entry["date"]]
    cfg["saldo_history"] = (hist + [entry])[-keep:]


def remember_project(bar: list[str], recent: list[str], name: str,
                     slots: int) -> tuple[list[str], list[str]]:
    """Record that `name` was used. Returns the new (bar, recent).

    The bar keeps its order: a new project is appended, or, when the bar is
    full, takes the slot of the least recently used project.
    """
    if not name:
        return fit_bar(bar, recent, slots), list(recent)
    recent = ([name] + [p for p in recent if p != name])[:RECENT_KEEP]
    bar = fit_bar(bar, recent, slots)
    if name not in bar:
        if len(bar) < slots:
            bar.append(name)
        else:
            rank = {p: i for i, p in enumerate(recent)}
            oldest = max(reversed(range(len(bar))), key=lambda i: rank.get(bar[i], len(recent)))
            bar[oldest] = name
    return bar, recent


class Config(dict):
    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "config.json"
        user = {}
        if self.path.exists():
            user = json.loads(self.path.read_text(encoding="utf-8"))
        if user.get("flex", {}).get("login_timeout_s") == 300:  # the old default: much too patient
            user["flex"]["login_timeout_s"] = 60
        if user.get("round_minutes") == 5 and not user.get("rounding_v2"):  # the old default
            user["round_minutes"] = 1
        user["rounding_v2"] = True
        if user.get("flex", {}).get("slow_mo_ms") == 60:  # the old default: slowed every action
            user["flex"]["slow_mo_ms"] = 0
        super().__init__(_merge(DEFAULTS, user))
        if not self.path.exists():
            self.save()

    @property
    def flex(self) -> dict:
        return self["flex"]

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)


# ---- credentials (Windows Credential Manager via keyring) ---------------------

def get_password(username: str) -> str | None:
    if not username:
        return None
    env = os.environ.get("TSTIME_FLEX_PASSWORD") or os.environ.get("WIGTIME_FLEX_PASSWORD")
    if env:
        return env
    try:
        import keyring
        pw = keyring.get_password(KEYRING_SERVICE, username)
        if pw is None:  # saved by WigTime: keep it under the new name too
            pw = keyring.get_password(OLD_KEYRING_SERVICE, username)
            if pw is not None:
                keyring.set_password(KEYRING_SERVICE, username, pw)
        return pw
    except Exception:
        return None


def set_password(username: str, password: str) -> None:
    import keyring
    keyring.set_password(KEYRING_SERVICE, username, password)
