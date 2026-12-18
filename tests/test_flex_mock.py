"""Drive the mock Flex page with the real driver (headless Chromium)."""
from datetime import date

import pytest

from mock_flex import ACT_DIM, CHOICES, EMP, PROJ_DIM, serve
from tstime.config import Config
from tstime.flex import FlexError, FlexSession, sync_days
from tstime.store import FlexRow

D = date(2026, 12, 10)
ROWS = [
    FlexRow("Arbetstid", "08:15", "08:30", "Meeting", "General development"),
    FlexRow("Arbetstid", "08:30", "12:00", "Testing", "DevOps"),
    FlexRow("Lunch/Rast", "12:00", "13:00"),
    FlexRow("Arbetstid", "13:00", "17:10", "Testing", "DevOps", "release check"),
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("TSTIME_FLEX_PASSWORD", "secret")
    srv, state, url = serve()
    cfg = Config(tmp_path / "config.json")
    cfg.flex.update(base_url=url, username="user", browser_channel="", headless=True,
                    slow_mo_ms=0, login_timeout_s=40)
    yield cfg, state
    srv.shutdown()


def test_login_fill_and_save(env):
    cfg, state = env
    log, done = [], []
    sync_days(cfg, [(D, ROWS)], log.append, lambda *a: True,
              lambda d, ok, msg: done.append((d, ok, msg)))
    assert done == [(D, True, "saved")], log
    assert state.logins == 1
    assert cfg.flex["anstallning_id"] == EMP          # learned from the Dagvy link
    saved = state.saved[D.isoformat()]
    assert [(r["code"], r["start"], r["end"], r["activity"], r["project"]) for r in saved] == [
        ("Arbetstid", "08:15", "08:30", "7 - Meeting", "55 - General development"),
        ("Arbetstid", "08:30", "12:00", "15 - Testing", "57 - DevOps"),
        ("Lunch/Rast", "12:00", "13:00", "", ""),
        ("Arbetstid", "13:00", "17:10", "15 - Testing", "57 - DevOps"),
    ]
    assert saved[3]["comment"] == "release check"

    # Sending again: Flex already has exactly these rows.
    done.clear()
    sync_days(cfg, [(D, ROWS)], log.append, lambda *a: True,
              lambda d, ok, msg: done.append((d, ok, msg)))
    assert done == [(D, True, "already in Flex")]


def test_declining_review_saves_nothing(env):
    cfg, state = env
    done = []
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: False,
              lambda d, ok, msg: done.append((d, ok, msg)))
    assert done == [(D, False, "skipped")]
    assert D.isoformat() not in state.saved


def test_refuses_day_with_other_rows(env):
    cfg, state = env
    state.saved[D.isoformat()] = [{"code": "Semester", "start": "", "end": "", "activity": "",
                                   "project": "", "comment": ""}]
    with FlexSession(cfg, print) as s:
        with pytest.raises(FlexError, match="already has 1 row"):
            s.fill_day(D, ROWS)


def test_unknown_activity_is_reported(env):
    cfg, _ = env
    with FlexSession(cfg, print) as s:
        with pytest.raises(FlexError, match="not in Flex"):
            s.fill_day(D, [FlexRow("Arbetstid", "08:00", "09:00", "Programing typo", "DevOps")])


def test_picks_exact_project_among_similar_names(env):
    cfg, state = env
    rows = [FlexRow("Arbetstid", "08:00", "09:00", "Testing", "Website"),
            FlexRow("Arbetstid", "09:00", "10:00", "Testing", "Customer Portal")]
    sync_days(cfg, [(D, rows)], print, lambda *a: True, lambda *a: None)
    assert [r["project"] for r in state.saved[D.isoformat()]] == ["Website - Website", "2025-60 - Customer Portal"]


def test_klarmarkera_after_save(env):
    cfg, state = env
    cfg.flex["mark_ready"] = True
    done = []
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True, lambda d, ok, msg: done.append((ok, msg)))
    assert done == [(True, "saved, marked ready")]
    assert D.isoformat() in state.ready
    # already saved and ready: nothing to do, still fine
    done.clear()
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True, lambda d, ok, msg: done.append((ok, msg)))
    assert done == [(True, "already in Flex, marked ready")]


def test_klarmarkera_off_by_default(env):
    cfg, state = env
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True, lambda *a: None)
    assert D.isoformat() in state.saved and not state.ready


def test_mfa_code_is_asked_for_when_headless(env):
    cfg, state = env
    state.mfa = True
    asked, done = [], []
    answers = iter(["000000", "123456"])     # a wrong code first

    def ask_input(text, png, field, option=None):
        asked.append((field, text, png is not None))
        return next(answers)

    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True,
              lambda d, ok, msg: done.append((d, ok, msg)), ask_input=ask_input)
    assert done == [(D, True, "saved")]
    assert state.mfa_codes == ["000000", "123456"]
    assert asked[0][0] == "code" and "login code" in asked[0][1] and asked[0][2]   # with a screenshot
    assert "not accepted" in asked[1][1]


def test_visma_login_asks_for_what_is_missing(env, monkeypatch):
    """E-mail page, then password page, then MFA; nothing saved in Settings."""
    cfg, state = env
    state.visma = state.mfa = True
    cfg.flex["username"] = ""
    monkeypatch.delenv("TSTIME_FLEX_PASSWORD")
    asked, done = [], []
    answers = {"username": "user@example.com", "password": "secret", "code": "123456"}

    def ask_input(text, png, field, option=None):
        asked.append(field)
        return answers[field]

    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True,
              lambda d, ok, msg: done.append((d, ok, msg)), ask_input=ask_input)
    assert done == [(D, True, "saved")]
    assert asked == ["username", "password", "code"]


def test_visma_login_uses_saved_details(env):
    cfg, state = env
    state.visma = True
    cfg.flex["username"] = "user@example.com"
    done = []
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True,
              lambda d, ok, msg: done.append((d, ok, msg)), ask_input=lambda *a: pytest.fail("asked"))
    assert done == [(D, True, "saved")] and state.logins == 1


def test_mfa_cancel_and_no_prompt(env):
    cfg, state = env
    state.mfa = True
    done = []
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True,
              lambda d, ok, msg: done.append((d, ok, msg)), ask_input=lambda text, png, field, *option: None)
    assert done and not done[0][1] and "cancelled" in done[0][2]
    with pytest.raises(FlexError, match="headless"):
        with FlexSession(cfg) as s:      # nobody to ask
            s.open_day(D)


def test_review_shows_what_flex_has(env):
    cfg, state = env
    asked, log = [], []

    def ask(title, text, png=None):
        asked.append((title, text, png))
        return True

    sync_days(cfg, [(D, ROWS[2:])], log.append, ask, lambda d, ok, msg: None)
    title, text, png = asked[0]
    assert "read these rows back" in text and "Lunch/Rast | 12:00-13:00" in text
    assert png and png[:4] == b"\x89PNG"                      # headless: a picture of the grid
    assert any("checked after Spara: Flex has exactly these 2 row(s)" in line for line in log)


@pytest.mark.parametrize("needs_term", [False, True])
def test_reads_activity_and_project_lists(env, needs_term):
    from mock_flex import ACT_DIM, CHOICES, PROJ_DIM
    cfg, state = env
    state.needs_term = needs_term          # True: asked per character instead
    got = []
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True, lambda *a: None,
              on_catalog=lambda acts, projs: got.append((acts, projs)))
    assert len(got) == 1                    # once per session
    acts, projs = got[0]
    assert sorted(acts) == sorted(CHOICES[ACT_DIM]) and sorted(projs) == sorted(CHOICES[PROJ_DIM])


def test_flex_adding_a_break_is_shown_as_a_difference(env):
    cfg, state = env
    state.schema_break = True
    done = []
    rows = [FlexRow("Arbetstid", "08:00", "09:00", "Meeting", "DevOps"), FlexRow("Lunch/Rast", "09:00", "10:00"),
            FlexRow("Arbetstid", "10:00", "18:00", "Testing", "DevOps")]
    sync_days(cfg, [(D, rows)], print, lambda *a: True, lambda d, ok, msg: done.append((d, ok, msg)))
    ok, msg = done[0][1], done[0][2]
    assert not ok and "Spara went through" in msg
    assert "   − Arbetstid | 10:00-18:00" in msg and "(sent, not in Flex)" in msg
    assert "   + Lunch/Rast | 12:00-13:00" in msg and "   + Arbetstid | 10:00-12:00" in msg
    assert "Flex added a break by itself (Lunch/Rast 12:00–13:00)" in msg
    assert "   + Arbetstid | 08:00-09:00" not in msg                   # rows that match aren't listed


def test_mfa_offers_the_remember_box(env):
    cfg, state = env
    state.mfa = True
    asked = []

    def ask_input(text, png, field, option=None):
        asked.append(option)
        return ("123456", True) if option else "123456"

    done = []
    sync_days(cfg, [(D, ROWS[:1])], print, lambda *a: True, lambda d, ok, msg: done.append(ok),
              ask_input=ask_input)
    assert done == [True]
    assert asked == ["Fråga inte igen på den här enheten i 30 dagar"] and state.remembered


def test_code_detector_ignores_flex_pages(env):
    from tstime.flex import MFA_INPUT_JS
    cfg, state = env
    with FlexSession(cfg) as s:
        s.open_day(D)
        assert s.page.evaluate(MFA_INPUT_JS) is None             # the grid's Tidkod field is no MFA code
        s.page.set_content('<input name="Tidrader[0].Tidkod"><input name="Search">')
        assert s.page.evaluate(MFA_INPUT_JS) is None             # "Tidkod" isn't the word "kod"
        s.page.set_content('<label for="x">Kod</label><input id="x" name="TwoFactorCode">')
        assert s.page.evaluate(MFA_INPUT_JS)["input"] == "#x"


def test_sync_in_a_separate_process(env):
    """What the app does: the helper process gets the job on stdin and talks JSON lines."""
    import json, os, subprocess, sys
    from pathlib import Path
    cfg, state = env
    proc = subprocess.Popen([sys.executable, "-m", "tstime.flex_child"], cwd=str(Path(__file__).parent.parent),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=dict(os.environ))
    job = {"cfg": dict(cfg), "username": None, "password": None,
           "plan": [[D.isoformat(), [vars(r) for r in ROWS[2:]]]]}
    proc.stdin.write(json.dumps(job) + "\n"); proc.stdin.flush()
    kinds, done, settings = [], [], []
    for line in proc.stdout:
        m = json.loads(line)
        kinds.append(m["t"])
        if m["t"] == "ask":                       # the review before Spara, with its picture
            assert m["png"]
            proc.stdin.write(json.dumps({"answer": True}) + "\n"); proc.stdin.flush()
        elif m["t"] == "done":
            done.append((m["d"], m["ok"], m["msg"]))
        elif m["t"] == "settings":
            settings.append(m["flex"])
    assert proc.wait(timeout=30) == 0, proc.stderr.read()
    assert done == [(D.isoformat(), True, "saved")]
    assert {"anstallning_id": EMP} in settings      # learned, for the app to save
    assert "catalog" in kinds and "log" in kinds
    assert not cfg.flex.get("anstallning_id")        # the helper never writes the app's settings itself


def test_fetch_days_reads_what_flex_has(env):
    from tstime.flex import fetch_days
    cfg, state = env
    state.saved[D.isoformat()] = [
        {"code": "Arbetstid", "start": "08:00", "end": "12:00", "activity": "15 - Testing", "project": "57 - DevOps",
         "comment": "c"},
        {"code": "Lunch/Rast", "start": "12:00", "end": "13:00", "activity": "", "project": "", "comment": ""}]
    got, failed = {}, {}
    fetch_days(cfg, [D, date(2026, 12, 11)], print, lambda d, rows: got.__setitem__(d, rows),
               lambda d, msg: failed.__setitem__(d, msg))
    assert not failed
    assert [(r.code, r.start, r.end, r.activity, r.project, r.comment) for r in got[D]] == [
        ("Arbetstid", "08:00", "12:00", "15 - Testing", "57 - DevOps", "c"), ("Lunch/Rast", "12:00", "13:00", "", "", "")]
    assert got[date(2026, 12, 11)] == []
    assert state.saved.get("2026-12-11") is None                 # nothing was written


def test_read_saldo(env):
    from tstime.flex import fetch_saldo, parse_hours
    cfg, state = env
    got = []
    fetch_saldo(cfg, print, got.append)
    assert got[0]["period"] == "december 2026"
    v = got[0]["values"]
    assert v["Utgående Flextid"] == 7.60 and v["Flextid"] == -18.98 and v["Komptid"] is None
    assert v["Utgående Komptid"] == 27.67
    assert parse_hours("−18,98") == -18.98 and parse_hours(" ") is None


def test_saldo_job_in_the_helper(env):
    """The app's Saldo button: helper job mode "saldo" sends the Saldon back."""
    import json, os, subprocess, sys
    from pathlib import Path
    cfg, state = env
    proc = subprocess.Popen([sys.executable, "-m", "tstime.flex_child"], cwd=str(Path(__file__).parent.parent),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=dict(os.environ))
    proc.stdin.write(json.dumps({"cfg": dict(cfg), "mode": "saldo", "days": [], "plan": []}) + "\n")
    proc.stdin.flush()
    msgs = [json.loads(l) for l in proc.stdout]
    assert proc.wait(timeout=30) == 0
    saldo = [m["saldo"] for m in msgs if m["t"] == "saldo"]
    assert saldo and saldo[0]["values"]["Utgående Flextid"] == 7.6
    assert not [m for m in msgs if m["t"] == "failed"]


@pytest.mark.parametrize("quick_tab", [True, False])
def test_quick_pick_with_tab_or_falls_back_to_the_list(env, monkeypatch, quick_tab):
    """Type the whole Flex name and Tab out; if Flex doesn't take it, use the list."""
    from tstime.flex import FlexSession
    cfg, state = env
    state.quick_tab = quick_tab
    cfg["flex_activities"] = CHOICES[ACT_DIM]
    cfg["flex_projects"] = CHOICES[PROJ_DIM]
    results = []
    real = FlexSession._quick_pick
    misses = []
    def spy(self, *a):
        results.append(real(self, *a))
        misses.append(self._quick_misses)
        return results[-1]
    monkeypatch.setattr(FlexSession, "_quick_pick", spy)
    done = []
    rows = ROWS + [FlexRow("Arbetstid", "17:10", "17:30", "Meeting", "Website")]   # Website, not Website (Mobile)
    sync_days(cfg, [(D, rows)], print, lambda *a: True, lambda d, ok, msg: done.append((d, ok, msg)))
    assert done == [(D, True, "saved")]
    saved = state.saved[D.isoformat()]
    assert [(r["code"], r["activity"], r["project"]) for r in saved][-1] == ("Arbetstid", "7 - Meeting", "Website - Website")
    if quick_tab:
        assert results and all(results)            # every picker took the quick way
    else:
        assert not any(results) and max(misses) == 3   # tried 3 times, then went straight to the list
