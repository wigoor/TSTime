"""Color themes: built-in ones plus the user's own, stored as JSON files.

A theme maps each role in ROLES to a "#rrggbb" color. A theme file holds
{"name": "...", "colors": {role: color}}; roles it leaves out come from Dark,
so older files keep working when roles are added.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# (role, label, group) in the order the theme editor shows them.
ROLES: list[tuple[str, str, str]] = [
    ("window", "Window background", "General"),
    ("panel", "Panels (tracking bar, popups)", "General"),
    ("base", "Lists and text fields", "General"),
    ("alt_base", "Alternate list rows", "General"),
    ("button", "Buttons", "General"),
    ("border", "Borders", "General"),
    ("border_hover", "Borders under the mouse", "General"),
    ("text", "Text", "General"),
    ("text_dim", "Captions and status text", "General"),
    ("text_faint", "Faint text (gaps, hints, disabled)", "General"),
    ("selection", "Selected row", "General"),
    ("activity", "Activity / running entry", "Accents"),
    ("lunch", "Lunch", "Accents"),
    ("project", "Project / highlights", "Accents"),
    ("on_accent", "Text on a pressed button", "Accents"),
    ("end_day", "End day button", "Accents"),
    ("end_day_text", "End day text", "Accents"),
    ("card_empty", "Not started", "Day cards"),
    ("card_empty_text", "Not started: text", "Day cards"),
    ("card_active", "In progress", "Day cards"),
    ("card_active_text", "In progress: text", "Day cards"),
    ("card_reached", "Target reached", "Day cards"),
    ("card_reached_text", "Target reached: text", "Day cards"),
    ("card_short", "Ended under target", "Day cards"),
    ("card_short_text", "Ended under target: text", "Day cards"),
    ("card_done", "Ended, target reached", "Day cards"),
    ("card_done_text", "Ended, target reached: text", "Day cards"),
    ("card_synced", "Sent to Flex", "Day cards"),
    ("card_synced_text", "Sent to Flex: text", "Day cards"),
    ("card_over", "Overworked (well past the target)", "Day cards"),
    ("card_over_text", "Overworked: text", "Day cards"),
    ("card_selected", "Border of the selected day", "Day cards"),
]

DARK = {
    "window": "#15171b", "panel": "#1d2025", "base": "#1a1d22", "alt_base": "#20232a",
    "button": "#2e323a", "border": "#3c414b", "border_hover": "#5a606b", "text": "#e6e6e6",
    "text_dim": "#9aa0a6", "text_faint": "#7a7f88", "selection": "#2c3e5c",
    "activity": "#36b25c", "lunch": "#f2c230", "project": "#8fd3ff", "on_accent": "#101010",
    "end_day": "#8a2b2b", "end_day_text": "#ffffff",
    "card_empty": "#2a2d33", "card_empty_text": "#8b9099",
    "card_active": "#8fd3ff", "card_active_text": "#0b2233",
    "card_reached": "#36b25c", "card_reached_text": "#0c1f12",
    "card_short": "#f2c230", "card_short_text": "#1d1a0c",
    "card_done": "#1d6b38", "card_done_text": "#e3f4e8",
    "card_synced": "#1f4fbf", "card_synced_text": "#ffffff",
    "card_over": "#ff9e9e", "card_over_text": "#3a0c0c",
    "card_selected": "#ffffff",
}

LIGHT = {
    "window": "#f3f4f6", "panel": "#e4e7eb", "base": "#ffffff", "alt_base": "#f6f7f9",
    "button": "#ffffff", "border": "#c5cad1", "border_hover": "#8f97a3", "text": "#1d2025",
    "text_dim": "#565c66", "text_faint": "#8a9099", "selection": "#d3e5fb",
    "activity": "#2e9e55", "lunch": "#cc9500", "project": "#3d8fe0", "on_accent": "#ffffff",
    "end_day": "#c0392b", "end_day_text": "#ffffff",
    "card_empty": "#e2e4e8", "card_empty_text": "#6b717b",
    "card_active": "#bfe3fb", "card_active_text": "#0b2233",
    "card_reached": "#6ccf8c", "card_reached_text": "#0c1f12",
    "card_short": "#f7d55c", "card_short_text": "#3a2f00",
    "card_done": "#2e9e55", "card_done_text": "#ffffff",
    "card_synced": "#2b5fd9", "card_synced_text": "#ffffff",
    "card_over": "#ffb4b4", "card_over_text": "#4a1010",
    "card_selected": "#1d2025",
}

# Tenstar Simulation's brand colors, as on tenstarsimulation.com/support-contact/:
# slate #40505E (sections), dark steel #2E3942 (hero overlay), Tenstar Green
# #93CB4D, dark green #6B8D3F, amber #F3AD2C, red #A73F3F, greys #E9E9E9 /
# #F1F1F1, white text. The rest is mixed from those. Tenstar Green is the lead
# accent: pressed buttons, highlights, hover, selection.
TENSTAR = {
    "window": "#2e3942", "panel": "#40505e", "base": "#34414c", "alt_base": "#384652",
    "button": "#4d5e6c", "border": "#5f7080", "border_hover": "#93cb4d", "text": "#ffffff",
    "text_dim": "#c3ccd4", "text_faint": "#8d9aa6", "selection": "#4c644c",
    "activity": "#93cb4d", "lunch": "#f3ad2c", "project": "#93cb4d", "on_accent": "#2e3942",
    "end_day": "#a73f3f", "end_day_text": "#ffffff",
    "card_empty": "#3a4855", "card_empty_text": "#8d9aa6",
    "card_active": "#c5d1db", "card_active_text": "#2e3942",
    "card_reached": "#93cb4d", "card_reached_text": "#2e3942",
    "card_short": "#f3ad2c", "card_short_text": "#2e3942",
    "card_done": "#6b8d3f", "card_done_text": "#f1f1f1",
    "card_synced": "#617b90", "card_synced_text": "#ffffff",
    "card_over": "#e8a3a3", "card_over_text": "#2e3942",   # light brand red (#A73F3F)
    "card_selected": "#ffffff",
}

BUILTIN = {"Dark": DARK, "Light": LIGHT, "Tenstar": TENSTAR}
DEFAULT = "Dark"

# The theme in use. Read it at draw time: T["window"] etc.
T: dict[str, str] = dict(DARK)

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def set_current(colors: dict[str, str]) -> None:
    T.clear()
    T.update(complete(colors))


def complete(colors: dict) -> dict[str, str]:
    """`colors` with bad or missing roles filled in from Dark."""
    return {role: (colors.get(role) if isinstance(colors.get(role), str) and _HEX.match(colors[role])
                   else DARK[role]).lower()
            for role, _, _ in ROLES}


def blend(a: str, b: str, amount: float) -> str:
    """Color `amount` (0-1) of the way from a to b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(ca, cb))


def readable_on(bg: str) -> str:
    """Black or white, whichever reads better on `bg`."""
    r, g, b = (int(bg[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return "#101010" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "#ffffff"


# ---- theme files --------------------------------------------------------------

def _file_name(name: str) -> str:
    return (re.sub(r"[^\w\- ]+", "_", name).strip() or "theme") + ".json"


def load_themes(folder: Path) -> dict[str, dict[str, str]]:
    """Built-in themes first, then every *.json theme in `folder`, by name."""
    themes = {k: dict(v) for k, v in BUILTIN.items()}
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = str(raw.get("name") or f.stem).strip()
        if name and name not in BUILTIN and isinstance(raw.get("colors"), dict):
            themes[name] = complete(raw["colors"])
    return themes


def theme_file(folder: Path, name: str) -> Path | None:
    """The file that holds theme `name`, if any."""
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if str(raw.get("name") or f.stem).strip() == name:
            return f
    return None


def save_theme(folder: Path, name: str, colors: dict[str, str]) -> Path:
    if name in BUILTIN:
        raise ValueError(f"'{name}' is a built-in theme.")
    folder.mkdir(parents=True, exist_ok=True)
    path = theme_file(folder, name) or folder / _file_name(name)
    n = 2
    while path.exists() and theme_file(folder, name) != path:  # another theme owns that file name
        path = folder / _file_name(f"{name} {n}")
        n += 1
    path.write_text(json.dumps({"name": name, "colors": complete(colors)}, indent=2), encoding="utf-8")
    return path


def delete_theme(folder: Path, name: str) -> None:
    f = theme_file(folder, name)
    if f:
        f.unlink()
