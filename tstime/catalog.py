"""Activity and project lists, in the format of Flex's Aktivitet/Projekt pickers.

Titles are Flex's "<code> - <name>". The app stores and shows the name; the full
title is used to pick the right autocomplete item when filling Flex.
These are defaults: config.json's "flex_activities"/"flex_projects" override them.
"""
from __future__ import annotations

import re

ACTIVITIES = [
    "1 - Administration", "2 - Art", "3 - Certification", "4 - Design", "5 - Documentation",
    "6 - Localization", "7 - Meeting", "8 - Planning", "9 - Projektledning", "10 - Programming",
    "11 - Research", "12 - Service", "13 - Sound design", "14 - Support", "15 - Testing",
    "16 - QA", "17 - Writing", "18 - Training/Education",
]

# Example projects, shown only until TSTime first connects to Flex: it then reads
# Flex's real lists and keeps them in config.json.
PROJECTS = [
    "55 - General development", "57 - DevOps", "58 - Internal tools",
    "60 - Website", "61 - Website (Mobile)", "2025-60 - Customer Portal",
    "2025-25 - Customer Portal full feature", "2026-01 - Research",
]


def split_title(title: str) -> tuple[str, str]:
    """'57 - DevOps' -> ('57', 'DevOps'); a title without ' - ' is all name."""
    code, sep, name = title.partition(" - ")
    if not sep:
        return "", title.strip()
    return code.strip(), re.sub(r"\s+", " ", name).strip()


def name_of(title: str) -> str:
    return split_title(title)[1]


def title_for(name: str, titles: list[str]) -> str | None:
    n = name.strip().lower()
    for t in titles:
        if name_of(t).lower() == n or t.strip().lower() == n:
            return t
    return None
