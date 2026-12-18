"""Time-tracking data: days, entries, persistence, and conversion to Flex rows."""
from __future__ import annotations

import copy
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .catalog import name_of

WORK = "work"
LUNCH = "lunch"

# Day states, shown as card colors:
#   EMPTY    nothing tracked
#   ACTIVE   open day, still under the target (the timer counts up to +0:00)
#   REACHED  open day, target reached
#   SHORT    ended day that didn't reach the target
#   DONE     ended day that reached the target
#   OVER     more than over_hours past the target (open or ended): time to stop
#   SYNCED   sent to Flex
EMPTY, ACTIVE, REACHED, SHORT, DONE, OVER, SYNCED = "empty", "active", "reached", "short", "done", "over", "synced"
# Neighbours this close (seconds) count as back-to-back when merging.
MERGE_GAP = 60


def parse_t(s: str) -> time:
    parts = [int(p) for p in s.split(":")]
    while len(parts) < 3:
        parts.append(0)
    return time(*parts)


def fmt_t(t: time | str | None) -> str:
    if t is None:
        return ""
    if isinstance(t, str):
        t = parse_t(t)
    return t.strftime("%H:%M")


def parse_typed(text: str) -> time | None:
    """A time as typed into a time field: '930' and '9:30' are 09:30, '9' is 09:00,
    '1430' and '14.30' are 14:30. None if it isn't a time."""
    s = text.strip()
    for sep in ".,;: ":
        if sep in s:
            h, _, m = s.partition(sep)
            break
    else:
        if not s.isdigit() or len(s) > 4:
            return None
        h, m = (s, "") if len(s) <= 2 else (s[:-2], s[-2:])
    h, m = h.strip(), m.strip()
    if not h.isdigit() or len(h) > 2 or (m and (not m.isdigit() or len(m) > 2)):
        return None
    hh, mm = int(h), int(m or 0)
    return time(hh, mm) if hh < 24 and mm < 60 else None


_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"]


def fmt_day(d: date, long: bool = False) -> str:
    """'Thu 10/12' or 'Thursday 10 December', independent of the system locale."""
    if long:
        return f"{_DAYS[d.weekday()]} {d.day} {_MONTHS[d.month - 1]}"
    return f"{_DAYS[d.weekday()][:3]} {d.day:02d}/{d.month:02d}"


def fmt_date(d: date, year: bool = False) -> str:
    """'10 Dec' / '10 Dec 2026'."""
    return f"{d.day} {_MONTHS[d.month - 1][:3]}" + (f" {d.year}" if year else "")


def fmt_dur(seconds: float) -> str:
    m = int(round(seconds / 60))
    return f"{m // 60}:{m % 60:02d}"


def fmt_balance(seconds: float) -> str:
    """Signed hours:minutes, e.g. -8:00 at the start of a day, +0:25 after the target."""
    m = int(round(seconds / 60))
    return ("+" if m >= 0 else "-") + fmt_dur(abs(m) * 60)


@dataclass
class Entry:
    kind: str                 # WORK or LUNCH
    start: str                # "HH:MM:SS"
    end: str | None = None    # None while running
    activity: str = ""
    project: str = ""
    comment: str = ""

    @property
    def running(self) -> bool:
        return self.end is None

    def seconds(self, day: date, now: datetime | None = None) -> float:
        start = datetime.combine(day, parse_t(self.start))
        if self.end is not None:
            end = datetime.combine(day, parse_t(self.end))
        else:
            now = now or datetime.now()
            end = min(now, datetime.combine(day, time(23, 59, 59)))
        return max(0.0, (end - start).total_seconds())

    def label(self) -> str:
        if self.kind == LUNCH:
            return "Lunch"
        return " · ".join(x for x in (self.activity, self.project) if x) or "Work"


@dataclass
class Day:
    date: str
    entries: list[Entry] = field(default_factory=list)
    locked: bool = False
    synced_at: str | None = None

    @property
    def d(self) -> date:
        return date.fromisoformat(self.date)

    @property
    def running(self) -> Entry | None:
        return next((e for e in self.entries if e.running), None)

    def sort(self) -> None:
        self.entries.sort(key=lambda e: parse_t(e.start))

    def worked_seconds(self, now: datetime | None = None) -> float:
        return sum(e.seconds(self.d, now) for e in self.entries if e.kind == WORK)

    def status(self, target_hours: float, now: datetime | None = None, over_hours: float | None = 1.0) -> str:
        if self.synced_at:
            return SYNCED
        if not self.entries:
            return EMPTY
        worked = self.worked_seconds(now)
        if over_hours is not None and over_hours > 0 and worked > (target_hours + over_hours) * 3600:
            return OVER
        reached = worked >= target_hours * 3600 - 30
        if self.locked:
            return DONE if reached else SHORT
        return REACHED if reached else ACTIVE

    def merge_repeats(self) -> bool:
        """Join back-to-back entries with the same type, activity and project.

        Comments are kept, joined with "; " when they differ. Returns True if
        anything was merged.
        """
        self.sort()
        merged = False
        i = 1
        while i < len(self.entries):
            a, b = self.entries[i - 1], self.entries[i]
            same = (a.kind, a.activity, a.project) == (b.kind, b.activity, b.project)
            if same and a.end is not None and 0 <= (
                    datetime.combine(self.d, parse_t(b.start))
                    - datetime.combine(self.d, parse_t(a.end))).total_seconds() < MERGE_GAP:
                a.end = b.end
                if b.comment and b.comment != a.comment:
                    a.comment = f"{a.comment}; {b.comment}" if a.comment else b.comment
                del self.entries[i]
                merged = True
            else:
                i += 1
        return merged


UNDO_STEPS = 100


class TimeStore:
    def __init__(self, path: Path):
        self.path = path
        self.days: dict[str, Day] = {}
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._restore(raw.get("days", {}))
        # Undo history: snapshots of every saved state (this session only).
        self._snap = self._snapshot()
        self._undo: list[dict] = []
        self._redo: list[dict] = []

    def _snapshot(self) -> dict:
        return {k: asdict(v) for k, v in sorted(self.days.items()) if v.entries or v.locked}

    def _restore(self, snap: dict) -> None:
        self.days = {}
        for k, v in snap.items():
            v = dict(v, entries=[Entry(**e) for e in v.get("entries", [])])
            self.days[k] = Day(**v)

    def _write(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"days": self._snap}, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def save(self) -> None:
        for day in self.days.values():
            if not day.locked:
                day.merge_repeats()
        snap = self._snapshot()
        if snap != self._snap:
            self._undo = (self._undo + [self._snap])[-UNDO_STEPS:]
            self._redo = []
            self._snap = snap
        self._write()

    # ---- undo / redo ---------------------------------------------------------

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def _step(self, src: list[dict], dst: list[dict]) -> list[date]:
        """Go back (or forward) one saved state. Returns the days that changed."""
        if not src:
            return []
        snap = src.pop()
        dst.append(self._snap)
        changed = sorted(k for k in set(snap) | set(self._snap) if snap.get(k) != self._snap.get(k))
        self._snap = snap
        self._restore(snap)
        self._write()
        return [date.fromisoformat(k) for k in changed]

    def undo(self) -> list[date]:
        return self._step(self._undo, self._redo)

    def redo(self) -> list[date]:
        return self._step(self._redo, self._undo)

    def day(self, d: date) -> Day:
        key = d.isoformat()
        if key not in self.days:
            self.days[key] = Day(key)
        return self.days[key]

    def unfinished_before(self, d: date) -> list[Day]:
        """Earlier days that still have a running entry (forgot to end the day)."""
        return [x for k, x in sorted(self.days.items()) if k < d.isoformat() and x.running]

    # ---- tracking actions ----------------------------------------------------

    def start(self, now: datetime, kind: str, activity: str = "", project: str = "",
              adjust_seconds: float = 0) -> Entry | None:
        """Close whatever runs today and start a new segment. Returns None if nothing changed.

        If the running entry started less than `adjust_seconds` ago, it is still
        being set up: it is changed in place instead of ending it.
        """
        day = self.day(now.date())
        if day.locked:
            raise ValueError("This day is ended. Reopen it first.")
        cur = day.running
        if cur and cur.kind == kind and cur.activity == activity and cur.project == project:
            return None
        stamp = now.strftime("%H:%M:%S")
        if cur:
            age = (now - datetime.combine(day.d, parse_t(cur.start))).total_seconds()
            if age < max(adjust_seconds, 1):  # still being set up: just retarget it
                cur.kind, cur.activity, cur.project = kind, activity, project
                self.save()
                # it may have merged into the entry before it
                return day.running
            cur.end = stamp
        e = Entry(kind=kind, start=stamp, activity=activity, project=project)
        day.entries.append(e)
        day.sort()
        self.save()
        return e

    def delete(self, d: date, entry: Entry, now: datetime | None = None,
               resume_seconds: float = 0) -> Entry | None:
        """Remove `entry`. If it was today's newest entry and nothing runs any more,
        the entry before it is continued (made running again) when it ended less
        than `resume_seconds` ago. Returns the continued entry, if any."""
        day = self.day(d)
        if day.locked:
            raise ValueError("This day is ended. Reopen it first.")
        newest = max(day.entries, key=lambda e: parse_t(e.start)) is entry
        day.entries.remove(entry)
        resumed = None
        if newest and now is not None and d == now.date() and resume_seconds > 0 \
                and day.entries and not day.running:
            last = max(day.entries, key=lambda e: parse_t(e.end))
            since_end = (now - datetime.combine(d, parse_t(last.end))).total_seconds()
            if 0 <= since_end < resume_seconds:
                last.end = None
                resumed = last
        self.save()
        return resumed

    def overlaps(self, d: date, entry: Entry | None, new: Entry) -> list[Entry]:
        """The other entries that `entry` would overlap if moved to the times of `new`
        (with entry None: that `new` would overlap if added)."""
        a, b = parse_t(new.start), parse_t(new.end)
        return [e for e in self.day(d).entries if e is not entry
                and parse_t(e.start) < b and (e.end is None or parse_t(e.end) > a)]

    def move(self, d: date, entry: Entry | None, new: Entry, now: datetime | None = None,
             dry_run: bool = False, push: bool = False) -> list[Entry]:
        """Put `new` in the day in place of `entry` (dragged or edited to other
        times), or as an added entry when `entry` is None.

        push=False (shorten): the overlapped parts of other entries are cut away;
        an entry around `new` is split in two, entries it covers completely are
        removed. The slot `entry` leaves is taken by the entry that started
        right where it ended (it starts earlier), so no gap is left behind; if
        `entry` was the running one, the entry that ran right before it runs
        again instead. With nothing right after it, the slot stays free.
        push=True (move later): an entry running across new's start is split
        there, and everything from new's start on keeps its length and starts
        later, as far as needed: the first gap (such as the freed slot) takes up
        the push.
        Returns the removed entries. With dry_run nothing changes.
        """
        day = self.day(d)
        if day.locked:
            raise ValueError("This day is ended. Reopen it first.")
        if new.end is None:
            raise ValueError("A moved entry needs an end time.")
        if parse_t(new.end) <= parse_t(new.start):
            raise ValueError("End must be after start.")
        if now is not None and d == now.date() and parse_t(new.end) > now.time():
            raise ValueError(f"It can't end after now ({now:%H:%M}).")
        entries = copy.deepcopy(day.entries)
        if entry is not None:
            entries.pop(day.entries.index(entry))
        if push:
            entries, removed = push_later(entries, day.d, new.start, new.end), []
            if now is not None and d == now.date():
                for e in entries:
                    if (e.end and parse_t(e.end) > now.time()) or (not e.end and parse_t(e.start) > now.time()):
                        raise ValueError(f"Moving the later entries would push {e.label()} past now "
                                         f"({now:%H:%M}). Shorten them instead, or choose other times.")
        else:
            if entry is not None and entry.end is not None:
                # the entry that came right after it follows up into its slot
                end = datetime.combine(day.d, parse_t(entry.end))
                for e in entries:
                    if 0 <= (datetime.combine(day.d, parse_t(e.start)) - end).total_seconds() < MERGE_GAP:
                        e.start = entry.start
                        break
            elif entry is not None:
                # the running entry was moved away (Lunch pressed late): what ran
                # right before it is running again, so something is still tracked
                start = datetime.combine(day.d, parse_t(entry.start))
                for e in entries:
                    if e.end is not None and 0 <= (start - datetime.combine(day.d, parse_t(e.end))).total_seconds() < MERGE_GAP:
                        e.end = None
                        break
            entries, removed = carve(entries, new.start, new.end)
        if dry_run:
            return removed
        backup = day.entries
        day.entries = entries + [copy.copy(new)]
        day.sort()
        err = check_overlaps(day)
        if err:  # shouldn't happen; keep the day as it was
            day.entries = backup
            raise ValueError(err)
        self.save()
        return removed

    def end_day(self, d: date, end: time | None) -> None:
        day = self.day(d)
        cur = day.running
        if cur:
            if end is None:
                raise ValueError("An end time is needed for the running activity.")
            if end <= parse_t(cur.start):
                raise ValueError("End time must be after the running activity's start.")
            cur.end = end.strftime("%H:%M:%S")
        day.locked = True
        self.save()

    def reopen(self, d: date) -> None:
        day = self.day(d)
        day.locked = False
        day.synced_at = None
        self.save()

    def close_gap(self, d: date, i: int, extend_previous: bool) -> None:
        """Close the gap before entry `i`: stretch the previous entry's end forward,
        or move entry `i`'s start back."""
        day = self.day(d)
        if day.locked:
            raise ValueError("This day is ended. Reopen it first.")
        prev, nxt = day.entries[i - 1], day.entries[i]
        if prev.end is None:
            return
        if extend_previous:
            prev.end = nxt.start
        else:
            nxt.start = prev.end
        self.save()

    def import_day(self, d: date, entries: list[Entry]) -> None:
        """Replace day d with rows read from Flex. The day then matches Flex, so it is
        ended and marked as sent. Can be undone (nothing was sent anywhere)."""
        day = self.day(d)
        day.entries = [copy.copy(e) for e in entries]
        day.sort()
        day.locked = True
        day.synced_at = datetime.now().isoformat(timespec="seconds")
        self.save()

    def mark_sent(self, d: date, sent: bool) -> None:
        """Set or clear 'sent to Flex' after comparing with Flex (undoable)."""
        day = self.day(d)
        if sent:
            day.locked = True
        day.synced_at = datetime.now().isoformat(timespec="seconds") if sent else None
        self.save()

    def mark_synced(self, d: date) -> None:
        self.day(d).synced_at = datetime.now().isoformat(timespec="seconds")
        self.save()
        # Flex now has this day: undoing past this point could send it twice
        self._undo, self._redo = [], []


def gap_before(day: Day, i: int) -> float:
    """Seconds between entry i-1's end and entry i's start (0 if none)."""
    if i <= 0 or i >= len(day.entries) or day.entries[i - 1].end is None:
        return 0.0
    a = datetime.combine(day.d, parse_t(day.entries[i - 1].end))
    b = datetime.combine(day.d, parse_t(day.entries[i].start))
    return max(0.0, (b - a).total_seconds())


def drop_times(d: date, above: Entry | None, below: Entry | None, length: timedelta,
               now: datetime | None = None, after_gap: bool = False) -> tuple[datetime, datetime]:
    """Suggested times for an entry of `length` dropped between `above` and `below`
    (the nearest entries on each side of the drop line, not counting the dropped one).

    It never takes time from the entries above. If the gap between them holds it,
    it ends where `below` starts. Otherwise it starts where `above` ends, or, when
    dropped under the gap row (`after_gap`), where `below` starts. On today (`now`
    given) it doesn't end in the future.
    """
    at = lambda s: datetime.combine(d, parse_t(s))
    if above is not None and above.end is None:   # below the running entry: ending now
        start = (now or at("17:00:00")) - length
    elif above is not None:
        start = at(above.end)
        if below is not None:
            if at(below.start) - start >= length:  # fits in the gap: end where `below` starts
                start = at(below.start) - length
            elif after_gap:
                start = at(below.start)
    elif below is not None:                        # at the top: just before the first entry
        start = at(below.start) - length
    else:
        start = (now or at("17:00:00")) - length
    start = max(start, at("00:00:00"))
    end = min(start + length, at("23:59:00"))
    if now is not None and d == now.date() and end > now:
        end = now
        if end - start < timedelta(minutes=1):
            start = end - timedelta(minutes=1)
    return start, end


def push_later(entries: list[Entry], d: date, start: str, end: str) -> list[Entry]:
    """Make room for start–end: split an entry running across `start`, then move the
    entries from `start` on later, keeping their lengths, until a gap takes up the push."""
    at = lambda s: datetime.combine(d, parse_t(s))
    a, cursor = at(start), at(end)
    out = []
    for e in entries:
        if at(e.start) < a and (e.end is None or at(e.end) > a):  # runs across the start: split
            tail = copy.copy(e)
            tail.start = start
            e.end = start
            out += [e, tail]
        else:
            out.append(e)
    out.sort(key=lambda e: parse_t(e.start))
    for e in out:
        es = at(e.start)
        if es < a:
            continue
        if es >= cursor:  # a gap: everything after stays where it is
            break
        shift = cursor - es
        e.start = (es + shift).strftime("%H:%M:%S")
        if e.end is None:  # the running entry is the last one
            break
        new_end = at(e.end) + shift
        if new_end.date() != d:
            raise ValueError(f"Moving the later entries would push {e.label()} past midnight.")
        e.end = new_end.strftime("%H:%M:%S")
        cursor = new_end
    return out


def carve(entries: list[Entry], start: str, end: str) -> tuple[list[Entry], list[Entry]]:
    """Cut the time start–end out of `entries`. Entries partly inside are trimmed,
    one around it is split in two, ones fully inside are removed.
    Returns (new entries, removed entries)."""
    a, b = parse_t(start), parse_t(end)
    out, removed = [], []
    for e in entries:
        es = parse_t(e.start)
        ee = parse_t(e.end) if e.end else time.max
        if ee <= a or es >= b:          # untouched
            out.append(e)
        elif es >= a and ee <= b and e.end is not None:
            removed.append(e)           # fully covered
        elif es < a and ee > b:         # around it: split
            tail = copy.copy(e)
            tail.start = end
            e.end = start
            out += [e, tail]
        elif es < a:                    # overlaps its start
            e.end = start
            out.append(e)
        else:                           # overlaps its end (or a running entry inside it)
            e.start = end
            out.append(e)
    return out, removed


def snap_to_neighbours(day: Day, entry: Entry | None, new: Entry) -> Entry:
    """Times are typed in whole minutes but tracked to the second. A start typed
    in the same minute another entry ends (or an end in the minute another
    starts) takes that exact time, so "start where the previous one ended" is
    never an overlap of a few seconds. `entry` (the one being edited) is skipped."""
    others = [e for e in day.entries if e is not entry and e is not new]
    for o in others:
        if o.end and fmt_t(o.end) == fmt_t(new.start):
            new.start = o.end
        if new.end and fmt_t(o.start) == fmt_t(new.end):
            new.end = o.start
    return new


def check_overlaps(day: Day) -> str | None:
    es = sorted(day.entries, key=lambda e: parse_t(e.start))
    for a, b in zip(es, es[1:]):
        a_end = parse_t(a.end) if a.end else time(23, 59, 59)
        if parse_t(b.start) < a_end:
            return f"{a.label()} ({fmt_t(a.start)}–{fmt_t(a.end)}) overlaps {b.label()} ({fmt_t(b.start)})"
    return None


# ---- conversion to Flex rows ------------------------------------------------

@dataclass
class FlexRow:
    code: str
    start: str      # "HH:MM"
    end: str        # "HH:MM"
    activity: str = ""
    project: str = ""
    comment: str = ""

    @property
    def hours(self) -> float:
        a, b = parse_t(self.start), parse_t(self.end)
        return ((b.hour * 60 + b.minute) - (a.hour * 60 + a.minute)) / 60


def _round(t: time, step: int) -> int:
    """Minutes since midnight, rounded to the nearest `step` minutes (1 = nearest minute)."""
    minutes = t.hour * 60 + t.minute + t.second / 60
    step = max(1, step)
    return min(int((minutes + step / 2) // step * step), 23 * 60 + 59)


def _segments(day: Day, round_minutes: int) -> tuple[list[tuple[int, int, Entry]], list[Entry]]:
    """The day as (start, end, entry) in rounded minutes, plus the entries too short
    for a row of their own.

    Every boundary is rounded the same way, so back-to-back entries stay back-to-back
    and the day's total time is kept: an entry that rounds to nothing hands its time
    to the entry right after it. Only when nothing follows right away (a gap or the
    end of the day) would its time be lost; then it gets one rounding step instead.
    Neighbours with the same code/activity/project are merged.
    """
    es = [e for e in sorted(day.entries, key=lambda e: parse_t(e.start)) if e.end is not None]
    rounded = [(_round(parse_t(e.start), round_minutes), _round(parse_t(e.end), round_minutes)) for e in es]
    out: list[tuple[int, int, Entry]] = []
    short: list[Entry] = []
    for i, (e, (a, b)) in enumerate(zip(es, rounded)):
        if out and a < out[-1][1]:   # the previous one was stretched to keep its time
            a = out[-1][1]
        if b <= a:
            if parse_t(e.end) <= parse_t(e.start):
                continue             # no time at all
            nxt = rounded[i + 1][0] if i + 1 < len(es) else None
            if nxt is not None and nxt <= a:
                short.append(e)      # the next entry starts here and takes the time
                continue
            b = min(a + max(1, round_minutes), nxt if nxt is not None else 23 * 60 + 59)
            if b <= a:
                short.append(e)
                continue
        if out:
            pa, pb, pe = out[-1]
            if pb == a and (pe.kind, pe.activity, pe.project) == (e.kind, e.activity, e.project):
                out[-1] = (pa, b, pe)
                continue
        out.append((a, b, e))
    return out, short


def flex_rows(day: Day, round_minutes: int, work_code: str, lunch_code: str) -> list[FlexRow]:
    """Turn a finished day into the rows to type into Flex (see _segments)."""
    if day.running:
        raise ValueError(f"{day.date} still has a running activity.")
    err = check_overlaps(day)
    if err:
        raise ValueError(err)
    out, _ = _segments(day, round_minutes)

    def hm(m: int) -> str:
        return f"{m // 60:02d}:{m % 60:02d}"

    rows = []
    for a, b, e in out:
        if e.kind == LUNCH:
            rows.append(FlexRow(lunch_code, hm(a), hm(b), comment=e.comment))
        else:
            rows.append(FlexRow(work_code, hm(a), hm(b), e.activity, e.project, e.comment))
    return rows


def left_out(day: Day, round_minutes: int) -> list[Entry]:
    """Entries too short for a row of their own: their time goes to the entry after them."""
    return _segments(day, round_minutes)[1]


def _same_code(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


def entries_from_flex(rows: list[FlexRow], work_code: str, lunch_code: str) -> tuple[list[Entry], list[FlexRow]]:
    """Flex rows as TSTime entries, plus the rows TSTime can't track (other Tidkoder,
    such as Semester or Sjuk). Names drop Flex's code: '7 - Meeting' -> 'Meeting'."""
    entries, other = [], []
    for r in sorted(rows, key=lambda r: r.start):
        start, end = f"{r.start}:00", f"{r.end}:00"
        if not r.start or not r.end or r.end <= r.start:
            other.append(r)
        elif _same_code(r.code, lunch_code):
            entries.append(Entry(LUNCH, start, end, comment=r.comment))
        elif _same_code(r.code, work_code):
            entries.append(Entry(WORK, start, end, name_of(r.activity) if r.activity else "",
                                 name_of(r.project) if r.project else "", r.comment))
        else:
            other.append(r)
    return entries, other


def compare_rows(ours: list[FlexRow], theirs: list[FlexRow]) -> tuple[list[FlexRow], list[FlexRow]]:
    """(rows only TSTime has, rows only Flex has), ignoring Flex's codes in names."""
    key = lambda r: (r.code.strip().lower(), r.start, r.end, name_of(r.activity).lower() if r.activity else "",
                     name_of(r.project).lower() if r.project else "")
    left = list(theirs)
    only_ours = []
    for r in ours:
        m = next((t for t in left if key(t) == key(r)), None)
        if m is None:
            only_ours.append(r)
        else:
            left.remove(m)
    return only_ours, left


def recent_weeks(today: date, weeks: int = 2) -> list[date]:
    """The weekdays of the last `weeks` weeks, this week included, oldest first."""
    return [d for w in range(weeks - 1, -1, -1) for d in week_days(today - timedelta(days=7 * w))]


def week_days(any_day: date) -> list[date]:
    monday = any_day - timedelta(days=any_day.weekday())
    return [monday + timedelta(days=i) for i in range(5)]
