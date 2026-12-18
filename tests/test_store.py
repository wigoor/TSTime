from datetime import date, datetime, time

import pytest

from tstime.store import (
    ACTIVE, DONE, EMPTY, LUNCH, OVER, REACHED, SHORT, SYNCED, WORK, Day, Entry, TimeStore, flex_rows,
)

D = date(2026, 12, 10)


def at(h, m, s=0):
    return datetime.combine(D, time(h, m, s))


def test_tracking_flow(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    st.start(at(8, 14, 40), WORK, "Meeting", "General development")
    st.start(at(8, 31), WORK, "Testing", "DevOps")
    assert st.start(at(9, 0), WORK, "Testing", "DevOps") is None  # same thing: no new segment
    st.start(at(12, 1), LUNCH)
    st.start(at(12, 58), WORK, "Testing", "DevOps")
    st.end_day(D, time(17, 9))
    day = TimeStore(tmp_path / "t.json").day(D)  # reload from disk
    assert day.locked and not day.running
    assert [e.start for e in day.entries] == ["08:14:40", "08:31:00", "12:01:00", "12:58:00"]

    rows = flex_rows(day, 5, "Arbetstid", "Lunch/Rast")
    assert [(r.code, r.start, r.end, r.activity, r.project) for r in rows] == [
        ("Arbetstid", "08:15", "08:30", "Meeting", "General development"),
        ("Arbetstid", "08:30", "12:00", "Testing", "DevOps"),
        ("Lunch/Rast", "12:00", "13:00", "", ""),
        ("Arbetstid", "13:00", "17:10", "Testing", "DevOps"),
    ]
    assert [r.hours for r in rows] == pytest.approx([0.25, 3.5, 1.0, 4.1667], abs=1e-3)


def test_locked_day_refuses_tracking(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    st.start(at(8, 0), WORK, "Testing", "DevOps")
    st.end_day(D, time(9, 0))
    with pytest.raises(ValueError):
        st.start(at(10, 0), WORK, "Testing", "DevOps")
    st.reopen(D)
    st.start(at(10, 0), WORK, "Testing", "DevOps")


def test_status_colors():
    day = Day(D.isoformat())
    assert day.status(8) == EMPTY
    day.entries.append(Entry(WORK, "08:00:00", "15:00:00", "Testing", "DevOps"))
    assert day.status(8) == ACTIVE
    day.locked = True
    assert day.status(8) == SHORT
    day.locked = False
    day.entries.append(Entry(WORK, "15:00:00", "16:00:00", "Testing", "DevOps"))
    assert day.status(8) == REACHED
    day.locked = True
    assert day.status(8) == DONE
    day.entries.append(Entry(WORK, "16:00:00", "17:00:00", "Testing", "DevOps"))   # 9 h: exactly +1:00
    assert day.status(8) == DONE
    day.entries.append(Entry(WORK, "17:00:00", "17:05:00", "Testing", "DevOps"))   # past +1:00
    assert day.status(8) == OVER                                   # ended or not
    day.locked = False
    assert day.status(8) == OVER
    assert day.status(8, over_hours=2) == REACHED and day.status(8, over_hours=0) == REACHED   # 0 = never
    day.synced_at = "2026-12-10T18:00:00"
    assert day.status(8) == SYNCED


def test_short_segments_and_merging():
    day = Day(D.isoformat(), [
        Entry(WORK, "08:00:00", "08:01:00", "Meeting", "DevOps"),     # rounds away
        Entry(WORK, "08:01:00", "10:00:00", "Testing", "DevOps"),
        Entry(WORK, "10:00:00", "11:00:00", "Testing", "DevOps"),     # merges with previous
        Entry(WORK, "11:00:00", "12:00:00", "Testing", ""),           # "Other" with no project
    ], locked=True)
    rows = flex_rows(day, 5, "Arbetstid", "Lunch/Rast")
    assert [(r.start, r.end, r.project) for r in rows] == [
        ("08:00", "11:00", "DevOps"), ("11:00", "12:00", "")]


def test_overlap_and_running_rejected():
    day = Day(D.isoformat(), [Entry(WORK, "08:00:00", "10:00:00"), Entry(WORK, "09:00:00", "11:00:00")])
    with pytest.raises(ValueError, match="overlaps"):
        flex_rows(day, 5, "A", "L")
    day = Day(D.isoformat(), [Entry(WORK, "08:00:00")])
    with pytest.raises(ValueError, match="running"):
        flex_rows(day, 5, "A", "L")


def test_balance_format():
    from tstime.store import fmt_balance
    assert fmt_balance(-8 * 3600) == "-8:00"
    assert fmt_balance(-29) == "+0:00"
    assert fmt_balance(25 * 60) == "+0:25"
    assert fmt_balance(-(7 * 3600 + 59 * 60 + 40)) == "-8:00"


def test_catalog_names():
    from tstime.catalog import PROJECTS, name_of, title_for
    assert name_of("2026-62 -  Beta") == "Beta"
    assert name_of("AB00 / CD01 - Alpha / Beta tools") == "Alpha / Beta tools"
    assert title_for("DevOps", PROJECTS) == "57 - DevOps"
    assert title_for("Website", PROJECTS) == "60 - Website"
    assert len({name_of(t) for t in PROJECTS}) == len(PROJECTS)  # names are unique


def test_close_gap(tmp_path):
    from tstime.store import gap_before
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(LUNCH, "12:00:00", "12:07:00"), Entry(WORK, "12:26:00", None, "Testing", "DevOps"),
                   Entry(WORK, "08:00:00", "12:00:00", "Testing", "DevOps")]
    day.sort()
    assert [gap_before(day, i) for i in range(3)] == [0, 0, 19 * 60]
    st.close_gap(D, 2, extend_previous=True)
    assert day.entries[1].end == "12:26:00" and gap_before(day, 2) == 0
    day.entries[1].end = "12:07:00"
    st.close_gap(D, 2, extend_previous=False)
    assert day.entries[2].start == "12:07:00"


def test_repeats_are_merged(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [
        Entry(WORK, "08:00:00", "09:00:00", "Testing", "DevOps", "a"),
        Entry(WORK, "09:00:00", "10:00:00", "Testing", "DevOps", "b"),
        Entry(WORK, "10:00:30", None, "Testing", "DevOps"),             # under a minute apart
        Entry(LUNCH, "07:00:00", "07:30:00"),
    ]
    st.save()
    assert [(e.start, e.end, e.comment) for e in day.entries] == [
        ("07:00:00", "07:30:00", ""), ("08:00:00", None, "a; b")]
    # a real gap keeps them apart
    day.entries = [Entry(WORK, "08:00:00", "09:00:00", "Testing"), Entry(WORK, "09:05:00", "10:00:00", "Testing")]
    st.save()
    assert len(day.entries) == 2


def test_change_while_setting_up(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    st.start(at(8, 0), WORK, "Testing", "DevOps", adjust_seconds=120)
    st.start(at(10, 0), WORK, "Meeting", "DevOps", adjust_seconds=120)       # a real switch
    st.start(at(10, 1), WORK, "Meeting", "Research", adjust_seconds=120)         # still setting up
    day = st.day(D)
    assert [(e.start, e.activity, e.project) for e in day.entries] == [
        ("08:00:00", "Testing", "DevOps"), ("10:00:00", "Meeting", "Research")]
    # changing it back to what ran before merges the two
    e = st.start(at(10, 1, 30), WORK, "Testing", "DevOps", adjust_seconds=120)
    assert [(x.start, x.end) for x in day.entries] == [("08:00:00", None)] and e is day.entries[0]
    st.start(at(11, 0), WORK, "Meeting", "DevOps", adjust_seconds=120)
    assert len(day.entries) == 2


def test_delete_newest_continues_previous(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    st.start(at(8, 0), WORK, "Testing", "DevOps")
    st.start(at(10, 0), WORK, "Meeting", "DevOps")
    day = st.day(D)
    resumed = st.delete(D, day.entries[1], at(10, 4), resume_seconds=600)
    assert resumed is day.entries[0] and resumed.running and len(day.entries) == 1
    # too late: the previous entry stays ended
    st.start(at(11, 0), WORK, "Meeting", "DevOps")
    assert st.delete(D, day.entries[1], at(11, 20), resume_seconds=600) is None
    assert day.entries[0].end == "11:00:00"
    # deleting an older entry never resumes anything
    day.entries = [Entry(WORK, "08:00:00", "09:00:00", "A"), Entry(WORK, "09:00:00", "09:30:00", "B")]
    assert st.delete(D, day.entries[0], at(9, 31), resume_seconds=600) is None


def test_project_bar():
    from tstime.config import fit_bar, remember_project
    bar, recent = ["A", "B"], []
    bar, recent = remember_project(bar, recent, "C", 3)
    assert bar == ["A", "B", "C"]
    bar, recent = remember_project(bar, recent, "A", 3)
    bar, recent = remember_project(bar, recent, "D", 3)       # full: B was used longest ago
    assert bar == ["A", "D", "C"]
    bar, recent = remember_project(bar, recent, "E", 3)       # now C is the oldest
    assert bar == ["A", "D", "E"]
    assert remember_project(bar, recent, "", 3)[0] == bar     # "(no project)" changes nothing
    assert fit_bar(["A", "D", "E"], recent, 2) == ["D", "E"]


def test_carve():
    from tstime.store import carve
    es = [Entry(WORK, "08:00:00", "12:00:00", "Testing"), Entry(WORK, "12:00:00", "12:10:00", "Meeting"),
          Entry(WORK, "12:10:00", None, "Testing")]
    out, removed = carve(es, "11:50:00", "12:30:00")
    assert [(e.start, e.end, e.activity) for e in out] == [
        ("08:00:00", "11:50:00", "Testing"), ("12:30:00", None, "Testing")]
    assert [e.activity for e in removed] == ["Meeting"]
    out, _ = carve([Entry(WORK, "08:00:00", "17:00:00", "Testing")], "12:00:00", "12:45:00")
    assert [(e.start, e.end) for e in out] == [("08:00:00", "12:00:00"), ("12:45:00", "17:00:00")]


def test_move_forgotten_lunch(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    st.start(at(8, 0), WORK, "Testing", "DevOps")
    st.start(at(16, 0), LUNCH)                       # pressed Lunch much too late
    day = st.day(D)
    lunch = day.entries[1]
    new = Entry(LUNCH, "12:00:00", "12:45:00")
    assert st.move(D, lunch, new, at(16, 1), dry_run=True) == [] and len(day.entries) == 2
    st.move(D, lunch, new, at(16, 1))               # Shorten: Testing runs again, split around lunch
    assert [(e.kind, e.start, e.end) for e in day.entries] == [
        (WORK, "08:00:00", "12:00:00"), (LUNCH, "12:00:00", "12:45:00"), (WORK, "12:45:00", None)]
    with pytest.raises(ValueError, match="after now"):
        st.move(D, day.entries[1], Entry(LUNCH, "15:50:00", "16:30:00"), at(16, 2))


def test_move_between_entries(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "08:00:00", "10:00:00", "A"), Entry(WORK, "10:00:00", "11:00:00", "B"),
                   Entry(WORK, "11:00:00", "12:00:00", "C")]
    # C dropped between A and B, Move later: B moves into C's old slot, so they swap
    removed = st.move(D, day.entries[2], Entry(WORK, "10:00:00", "11:00:00", "C"), push=True)
    assert removed == []
    assert [(e.activity, e.start, e.end) for e in day.entries] == [
        ("A", "08:00:00", "10:00:00"), ("C", "10:00:00", "11:00:00"), ("B", "11:00:00", "12:00:00")]
    # Shorten: B, right after C, moves up into C's slot, so dropping C on B swaps them back
    assert st.move(D, day.entries[1], Entry(WORK, "11:00:00", "12:00:00", "C")) == []
    assert [(e.activity, e.start, e.end) for e in day.entries] == [
        ("A", "08:00:00", "10:00:00"), ("B", "10:00:00", "11:00:00"), ("C", "11:00:00", "12:00:00")]
    # a move that covers an entry completely removes it
    removed = st.move(D, day.entries[2], Entry(WORK, "08:00:00", "10:00:00", "C"), dry_run=True)
    assert [e.activity for e in removed] == ["A"] and len(day.entries) == 3


def test_undo_redo(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    assert not st.can_undo()
    st.start(at(8, 0), WORK, "Testing", "DevOps")
    st.start(at(9, 0), LUNCH)
    st.delete(D, st.day(D).entries[1])
    assert len(st.day(D).entries) == 1
    assert st.undo() == [D] and [e.kind for e in st.day(D).entries] == [WORK, LUNCH]
    st.undo()
    assert [e.kind for e in st.day(D).entries] == [WORK]
    assert st.redo() == [D] and [e.kind for e in st.day(D).entries] == [WORK, LUNCH]
    assert [e.kind for e in TimeStore(tmp_path / "t.json").day(D).entries] == [WORK, LUNCH]  # saved
    st.undo()
    st.start(at(9, 30), LUNCH)          # a new change drops the redo history
    assert not st.can_redo()
    st.undo(); st.undo()
    assert not st.day(D).entries and not st.can_undo()
    st.redo()
    st.mark_synced(D)                   # can't undo past a send to Flex
    assert not st.can_undo() and not st.can_redo()


def test_theme_files(tmp_path):
    from tstime.theme import BUILTIN, DARK, ROLES, blend, delete_theme, load_themes, save_theme
    assert all(set(colors) == {r for r, _, _ in ROLES} for colors in BUILTIN.values())
    assert list(load_themes(tmp_path)) == ["Dark", "Light", "Tenstar"]
    save_theme(tmp_path, "Mine", dict(DARK, window="#ABCDEF"))
    (tmp_path / "partial.json").write_text('{"name": "Partial", "colors": {"text": "#123456", "base": "nope"}}')
    (tmp_path / "broken.json").write_text("{")
    themes = load_themes(tmp_path)
    assert list(themes) == ["Dark", "Light", "Tenstar", "Mine", "Partial"]
    assert themes["Mine"]["window"] == "#abcdef"
    assert themes["Partial"]["text"] == "#123456" and themes["Partial"]["base"] == DARK["base"]
    save_theme(tmp_path, "Mine", dict(DARK, window="#000000"))       # overwrites its own file
    assert len(list(tmp_path.glob("Mine*.json"))) == 1
    delete_theme(tmp_path, "Mine")
    assert "Mine" not in load_themes(tmp_path)
    with pytest.raises(ValueError):
        save_theme(tmp_path, "Dark", DARK)
    assert blend("#000000", "#ffffff", 0.5) == "#808080"


def test_drop_never_eats_entries_above(tmp_path):
    """The reported case: Lunch dropped between a gap and the entry after it."""
    from datetime import timedelta
    from tstime.store import drop_times
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "18:42:00", "18:42:00", "Testing", "DevOps"),
                   Entry(WORK, "18:42:00", "18:42:00", "Meeting", "DevOps"),
                   Entry(WORK, "18:48:00", "18:59:00", "Testing", "Docs"),
                   Entry(LUNCH, "18:59:00", "19:39:00"),
                   Entry(WORK, "19:39:00", None, "Testing", "DevOps")]
    lunch = day.entries[3]
    start, end = drop_times(D, day.entries[1], day.entries[2], timedelta(minutes=40), at(19, 40))
    assert (start, end) == (at(18, 42), at(19, 22))      # starts where Meeting ends: nothing above is touched
    new = Entry(LUNCH, "18:42:00", "19:22:00")
    # Shorten: Docs (18:48-18:59) lies completely under it, so it goes
    assert [(e.project, e.start) for e in st.move(D, lunch, new, at(19, 40), dry_run=True)] == [("Docs", "18:48:00")]
    st.move(D, lunch, new, at(19, 40))
    assert [(e.activity or e.kind, e.start[:5], (e.end or "run")[:5]) for e in day.entries] == [
        ("Testing", "18:42", "18:42"), ("Meeting", "18:42", "18:42"), (LUNCH, "18:42", "19:22"),
        ("Testing", "19:22", "run")]   # the running Testing moves up: no gap


def test_shorten_only_shortens(tmp_path):
    """The reported case: Lunch at the end of the day dropped into Meeting with
    Shorten. Meeting is split around it; nothing is stretched into the slot
    Lunch left."""
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "08:00:00", "11:00:00", "Documentation", "IT"),
                   Entry(WORK, "11:00:00", "18:01:00", "Meeting", "IT"),
                   Entry(LUNCH, "18:01:00", "18:19:00")]
    st.move(D, day.entries[2], Entry(LUNCH, "13:00:00", "14:00:00"), at(18, 25))
    assert [(e.kind, e.start[:5], e.end[:5]) for e in day.entries] == [
        (WORK, "08:00", "11:00"), (WORK, "11:00", "13:00"), (LUNCH, "13:00", "14:00"), (WORK, "14:00", "18:01")]


def test_shorten_next_entry_follows_up(tmp_path):
    """The reported case: Lunch 13-14 dragged up to 10:30 with Shorten. The
    Meeting after it moves up into 13-14 instead of leaving a gap."""
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "09:00:00", "10:30:00", "Documentation", "IT"),
                   Entry(WORK, "10:30:00", "13:00:00", "Meeting", "IT"),
                   Entry(LUNCH, "13:00:00", "14:00:00"),
                   Entry(WORK, "14:00:00", "18:01:00", "Meeting", "IT")]
    st.move(D, day.entries[2], Entry(LUNCH, "10:30:00", "11:30:00"), at(18, 25))
    assert [(e.kind, e.start[:5], e.end[:5]) for e in day.entries] == [
        (WORK, "09:00", "10:30"), (LUNCH, "10:30", "11:30"), (WORK, "11:30", "18:01")]


def test_add_into_entry(tmp_path):
    """Adding an entry over others (entry=None) shortens or moves them."""
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "11:00:00", "18:01:00", "Meeting", "IT")]
    lunch = Entry(LUNCH, "13:01:00", "14:01:00")
    assert [e.activity for e in st.overlaps(D, None, lunch)] == ["Meeting"]
    st.move(D, None, lunch, at(18, 25))
    assert [(e.start[:5], e.end[:5]) for e in day.entries] == [("11:00", "13:01"), ("13:01", "14:01"), ("14:01", "18:01")]
    day.entries = [Entry(WORK, "11:00:00", "13:00:00", "A"), Entry(WORK, "13:00:00", "14:00:00", "B")]
    st.move(D, None, Entry(LUNCH, "12:00:00", "12:30:00"), push=True)
    assert [(e.activity or e.kind, e.start[:5], e.end[:5]) for e in day.entries] == [
        ("A", "11:00", "12:00"), (LUNCH, "12:00", "12:30"), ("A", "12:30", "13:30"), ("B", "13:30", "14:30")]


def test_parse_typed():
    from tstime.store import parse_typed
    ok = {"930": time(9, 30), "0930": time(9, 30), "9": time(9, 0), "14": time(14, 0), "1430": time(14, 30),
          "9:30": time(9, 30), "14.5": time(14, 5), " 7,15 ": time(7, 15), "0": time(0, 0), "2359": time(23, 59)}
    for text, t in ok.items():
        assert parse_typed(text) == t, text
    for text in ["", "24", "960", "2400", "12345", "ab", "9:", ":30", "1:2:3", "9:300"]:
        assert parse_typed(text) is None or text == "9:", text


def test_drop_times():
    from datetime import timedelta
    from tstime.store import drop_times
    a, b = Entry(WORK, "08:00:00", "10:00:00"), Entry(WORK, "12:00:00", "13:00:00")
    h = timedelta(hours=1)
    assert drop_times(D, a, b, h) == (at(11, 0), at(12, 0))           # fits in the gap: ends where b starts
    assert drop_times(D, a, b, 3 * h) == (at(10, 0), at(13, 0))       # longer than the gap: starts at a's end
    assert drop_times(D, None, a, h) == (at(7, 0), at(8, 0))          # at the top
    run = Entry(WORK, "10:00:00", None)
    assert drop_times(D, run, None, h, at(15, 0)) == (at(14, 0), at(15, 0))   # below the running entry
    assert drop_times(D, a, b, 3 * h, at(11, 0)) == (at(10, 0), at(11, 0))    # never ends after now


def _day_view(day):
    return [(e.activity or e.kind, e.start[:5], (e.end or "run")[:5]) for e in day.entries]


def test_move_push_later(tmp_path):
    """The reported case, answered with "Move later entries"."""
    from datetime import timedelta
    from tstime.store import drop_times
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "18:42:00", "18:42:00", "Testing", "DevOps"),
                   Entry(WORK, "18:42:00", "18:42:00", "Meeting", "DevOps"),
                   Entry(WORK, "18:48:00", "18:59:00", "Testing", "Docs"),
                   Entry(LUNCH, "18:59:00", "19:39:00"),
                   Entry(WORK, "19:39:00", None, "Testing", "DevOps")]
    lunch = day.entries[3]
    # dropped under the gap row: starts after the gap
    start, end = drop_times(D, day.entries[1], day.entries[2], timedelta(minutes=40), at(19, 40), after_gap=True)
    assert (start, end) == (at(18, 48), at(19, 28))
    new = Entry(LUNCH, "18:48:00", "19:28:00")
    assert [e.activity for e in st.overlaps(D, lunch, new)] == ["Testing"]
    st.move(D, lunch, new, at(19, 40), push=True)
    assert _day_view(day) == [
        ("Testing", "18:42", "18:42"), ("Meeting", "18:42", "18:42"), (LUNCH, "18:48", "19:28"),
        ("Testing", "19:28", "19:39"), ("Testing", "19:39", "run")]


def test_push_splits_and_stops_at_gaps(tmp_path):
    st = TimeStore(tmp_path / "t.json")
    day = st.day(D)
    day.entries = [Entry(WORK, "08:00:00", "12:00:00", "A"), Entry(WORK, "12:00:00", "13:00:00", "B"),
                   Entry(WORK, "14:00:00", "15:00:00", "C"), Entry(LUNCH, "15:00:00", "15:30:00")]
    # a forgotten lunch at 11:30 splits A; the rest of A and B move later, C is far enough away
    st.move(D, day.entries[3], Entry(LUNCH, "11:30:00", "12:15:00"), push=True)
    assert _day_view(day) == [("A", "08:00", "11:30"), (LUNCH, "11:30", "12:15"), ("A", "12:15", "12:45"),
                              ("B", "12:45", "13:45"), ("C", "14:00", "15:00")]
    # pushing past now is refused, and nothing changes
    before = _day_view(day)
    with pytest.raises(ValueError, match="past now"):
        st.move(D, day.entries[1], Entry(LUNCH, "13:30:00", "14:30:00"), at(15, 10), push=True)
    assert _day_view(day) == before


def test_rounding_keeps_all_time():
    """Like the reported day, with seconds: nothing is dropped at 1 minute, and at 5
    minutes the short entries hand their time to the next row."""
    from tstime.store import left_out
    day = Day(D.isoformat(), [Entry(WORK, "22:04:05", "22:04:50", "Meeting"),
                              Entry(WORK, "22:04:50", "22:06:30", "Testing"),
                              Entry(LUNCH, "22:06:30", "22:26:40"),
                              Entry(WORK, "22:26:40", "22:32:10", "Testing")], locked=True)
    rows = lambda step: [(r.code, r.start, r.end, r.activity) for r in flex_rows(day, step, "A", "L")]
    assert rows(1) == [("A", "22:04", "22:05", "Meeting"), ("A", "22:05", "22:07", "Testing"),
                       ("L", "22:07", "22:27", ""), ("A", "22:27", "22:32", "Testing")]
    assert left_out(day, 1) == []
    assert rows(5) == [("L", "22:05", "22:25", ""), ("A", "22:25", "22:30", "Testing")]
    assert [e.activity for e in left_out(day, 5)] == ["Meeting", "Testing"]


def test_short_entry_alone_gets_a_minute():
    day = Day(D.isoformat(), [Entry(WORK, "09:00:00", "10:00:00", "A"),
                              Entry(WORK, "10:30:10", "10:30:40", "B"),     # 30 s, gaps on both sides
                              Entry(WORK, "11:00:00", "17:09:50", "C")], locked=True)
    assert [(r.start, r.end, r.activity) for r in flex_rows(day, 1, "W", "L")] == [
        ("09:00", "10:00", "A"), ("10:30", "10:31", "B"), ("11:00", "17:10", "C")]   # 17:09:50 -> 17:10


def test_update_catalog(tmp_path):
    from tstime.config import Config, update_catalog
    cfg = Config(tmp_path / "c.json")
    cfg["flex_activities"], cfg["flex_projects"] = ["1 - A", "2 - B"], ["10 - X", "11 - Y", "12 - Z", "13 - W"]
    note = update_catalog(cfg, ["1 - A", "2 - B", "3 - C"], ["10 - X"])
    assert cfg["flex_activities"] == ["1 - A", "2 - B", "3 - C"] and "1 new" in note
    assert cfg["flex_projects"] == ["10 - X", "11 - Y", "12 - Z", "13 - W"] and "kept the 4 projects" in note
    assert Config(tmp_path / "c.json")["flex_activities"] == ["1 - A", "2 - B", "3 - C"]   # saved


def test_entries_from_flex_and_import(tmp_path):
    from tstime.store import FlexRow, compare_rows, entries_from_flex
    rows = [FlexRow("Arbetstid", "08:00", "12:00", "15 - Testing", "57 - DevOps", "x"),
            FlexRow("Lunch/Rast", "12:00", "13:00"), FlexRow("Semester", "13:00", "17:00")]
    entries, other = entries_from_flex(rows, "Arbetstid", "Lunch/Rast")
    assert [(e.kind, e.start, e.end, e.activity, e.project, e.comment) for e in entries] == [
        (WORK, "08:00:00", "12:00:00", "Testing", "DevOps", "x"), (LUNCH, "12:00:00", "13:00:00", "", "", "")]
    assert [r.code for r in other] == ["Semester"]
    ours = [FlexRow("Arbetstid", "08:00", "12:00", "Testing", "DevOps"), FlexRow("Lunch/Rast", "12:00", "13:30")]
    only_ours, only_flex = compare_rows(ours, rows[:2])          # names match despite Flex's codes
    assert [r.end for r in only_ours] == ["13:30"] and [r.end for r in only_flex] == ["13:00"]

    st = TimeStore(tmp_path / "t.json")
    st.start(at(8, 0), WORK, "Meeting", "IT")
    st.import_day(D, entries)
    day = st.day(D)
    assert day.locked and day.synced_at and [e.activity for e in day.entries] == ["Testing", ""]
    st.undo()                                                    # an import can be undone
    assert [e.activity for e in st.day(D).entries] == ["Meeting"] and not st.day(D).synced_at
    st.mark_sent(D, True)
    assert st.day(D).synced_at and st.day(D).locked
    st.mark_sent(D, False)
    assert not st.day(D).synced_at


def test_recent_weeks():
    from tstime.store import recent_weeks
    days = recent_weeks(date(2026, 12, 16), 2)                # a Wednesday
    assert days[0] == date(2026, 12, 7) and days[-1] == date(2026, 12, 18) and len(days) == 10
    assert all(d.weekday() < 5 for d in days)


def test_record_saldo_keeps_one_reading_a_day():
    from datetime import datetime
    from tstime.config import record_saldo
    cfg = {}
    sal = lambda f: {"period": "december 2026", "values": {"Utgående Flextid": f, "Utgående Komptid": 27.67}}
    record_saldo(cfg, sal(9.1), datetime(2026, 12, 8, 9))
    record_saldo(cfg, sal(8.0), datetime(2026, 12, 8, 17))          # same day: replaces the reading
    record_saldo(cfg, sal(7.6), datetime(2026, 12, 11, 12))
    assert [(h["date"], h["flex"]) for h in cfg["saldo_history"]] == [("2026-12-08", 8.0), ("2026-12-11", 7.6)]
    assert cfg["saldo"]["values"]["Utgående Flextid"] == 7.6 and cfg["saldo"]["read_at"] == "2026-12-11T12:00:00"


def test_start_where_previous_ended_is_not_an_overlap():
    from tstime.store import check_overlaps, snap_to_neighbours
    prev = Entry(WORK, "08:00:00", "10:15:37", "Meeting")
    nxt = Entry(WORK, "11:00:12", "12:00:00", "Testing")
    day = Day(D.isoformat(), [prev, nxt])
    # typed as whole minutes: 10:15 (where prev ends) to 11:00 (where nxt starts)
    new = Entry(WORK, "10:15:00", "11:00:00", "VR")
    day.entries.append(snap_to_neighbours(day, None, new))
    day.sort()
    assert (new.start, new.end) == ("10:15:37", "11:00:12")
    assert check_overlaps(day) is None
    # a minute earlier is still a real overlap
    late = Entry(WORK, "10:14:00", "10:15:00")
    assert snap_to_neighbours(day, None, late).start == "10:14:00"
