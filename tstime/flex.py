"""FlexHRM browser automation (Playwright).

The Tidrapport day view lives at /Tid/Dagredovisning?anstallningId=<id>&datum=<YYYY-MM-DD>.
Its grid is plain HTML: each `.flexGrid .body > .row` has

    .cell.Tidkod          input.ui-autocomplete-input   (jQuery UI autocomplete)
    .cell.FromKlockslag   input[type=text]
    .cell.TomKlockslag    input[type=text]
    .cell.Kontering[data-dimensionsid=<id>]  input.ui-autocomplete-input
                          (one per dimension; the header cell's title says which:
                           Tidsartikel / Aktivitet / Projekt)
    .cell.InternKommentar textarea

Each autocomplete has a sibling hidden input [data-autocomplete-hiddenfield] that
holds the chosen item's id, so we can check that Flex really accepted a value.
Spara is #ButtonSave; "Infoga rad" is #insertButton.

Run `python -m tstime.flex probe` to check the page and dump it for debugging.
"""
from __future__ import annotations

import argparse
import re
import sys
import time as _time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse

from .catalog import name_of, title_for
from .config import Config, browser_profile_dir, data_dir, get_password
from .store import FlexRow, fmt_day

EMPTY_ID = "00000000-0000-0000-0000-000000000000"
ROWS = ".flexGrid .body > .row"

Log = Callable[[str], None]
Ask = Callable[..., bool]   # (title, text[, picture PNG]) -> yes/no
# (text, screenshot PNG or None, field) -> what the user typed, "" = just continue,
# None = cancel. field is "username", "password" or "code" (how to show the input).
AskInput = Callable[[str, "bytes | None", str], "str | None"]

# Reads every choice of a jQuery UI autocomplete (an Aktivitet/Projekt picker) by
# asking its source the way the picker does while you type: first with an empty
# term, and if that gives nothing (the server wants a term), once per character.
CHOICES_JS = r"""async (sel) => {
  const $ = window.jQuery, inp = document.querySelector(sel);
  if (!$ || !inp) return null;
  let w = null;
  try { w = $(inp).autocomplete('instance'); } catch (e) {}
  w = w || $(inp).data('ui-autocomplete') || $(inp).data('autocomplete');
  if (!w || typeof w.source !== 'function') return null;
  const ask = term => new Promise(done => {
    const t = setTimeout(() => done([]), 10000);
    try { w.source.call(w, {term}, items => { clearTimeout(t); done(items || []); }); }
    catch (e) { clearTimeout(t); done([]); }
  });
  const label = it => typeof it === 'string' ? it : (it.label || it.value || '');
  let all = await ask('');
  if (!all.length) {
    const chars = 'abcdefghijklmnopqrstuvwxyzåäö0123456789'.split('');
    for (let i = 0; i < chars.length; i += 6)  // a few at a time, to go easy on Flex
      all = all.concat(...await Promise.all(chars.slice(i, i + 6).map(ask)));
  }
  return [...new Set(all.map(label).map(s => String(s).trim()).filter(Boolean))];
}"""

# Finds the username / e-mail field of a login page and returns a selector for it.
# With withPassword false, only on a page that doesn't show the password yet
# (Visma Connect asks for the e-mail first).
USER_INPUT_JS = r"""(withPassword) => {
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const ins = [...document.querySelectorAll('input')].filter(vis);
  if (!withPassword && ins.some(i => (i.type || '').toLowerCase() === 'password')) return null;
  const hit = ins.find(i => {
    const t = (i.type || 'text').toLowerCase();
    return t === 'email' || (t === 'text' && /user|e-?mail|login/i.test([i.name, i.id, i.autocomplete].join(' ')));
  });
  if (!hit) return null;
  if (!hit.id) hit.id = '__tstime_user';
  return '#' + CSS.escape(hit.id);
}"""

# Finds a visible one-time-code field (MFA step): {input, remember, rememberLabel}
# with selectors, or null. "remember" is a "don't ask again for 30 days" checkbox,
# if the page has one. Never on Flex's own pages (their Tidkod field is no MFA code).
MFA_INPUT_JS = r"""() => {
  if (document.querySelector('.flexGrid')) return null;
  const words = s => String(s || '').replace(/([a-zåäö])([A-ZÅÄÖ])/g, '$1 $2');   // TwoFactorCode -> Two Factor Code
  const re = /(^|[^a-zåäö])(code|kod)([^a-zåäö]|$)|otp|totp|mfa|2fa|verif|engångs/i;
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const skip = ['password', 'hidden', 'checkbox', 'radio', 'submit', 'button', 'search'];
  const text = i => (i.labels && i.labels[0] ? i.labels[0].innerText
                     : (i.closest('label') || i.parentElement || {}).innerText || '').trim();
  const label = i => words([i.name, i.id, i.placeholder, i.getAttribute('aria-label') || '', text(i)].join(' '));
  const inputs = [...document.querySelectorAll('input')].filter(vis);
  const hit = inputs.find(i => !skip.includes((i.type || 'text').toLowerCase())
      && (i.autocomplete === 'one-time-code' || re.test(label(i))
          || (i.inputMode === 'numeric' && i.maxLength > 0 && i.maxLength <= 8)));
  if (!hit) return null;
  if (!hit.id) hit.id = '__tstime_mfa';
  const rem = inputs.find(i => (i.type || '').toLowerCase() === 'checkbox'
      && /30|remember|kom ihåg|lita på|trust|fråga inte|don.?t ask|dagar|days/i.test(text(i) + ' ' + label(i)));
  if (rem && !rem.id) rem.id = '__tstime_remember';
  return {input: '#' + CSS.escape(hit.id), remember: rem ? '#' + CSS.escape(rem.id) : null,
          rememberLabel: rem ? text(rem).slice(0, 90) : ''};
}"""
# Page text that suggests a second login step without a code field (approve on phone, …).
MFA_TEXT = re.compile(r"tvåstegs|two.?step|two.?factor|2fa|\bmfa\b|multi.?factor|engångskod|"
                      r"one.?time (pass)?code|verification code|verifieringskod|säkerhetskod|security code|"
                      r"godkänn (din |den )?inloggning|approve (the |your )?sign.?in|approve (the )?request|"
                      r"authenticator|bankid", re.I)


class FlexError(Exception):
    pass


@dataclass
class GridRow:
    code: str = ""
    start: str = ""
    end: str = ""
    activity: str = ""
    project: str = ""
    comment: str = ""

    @property
    def filled(self) -> bool:
        return bool(self.code or self.start or self.end)

    def __str__(self) -> str:
        bits = [self.code, f"{self.start}-{self.end}", self.activity, self.project]
        return " | ".join(b for b in bits if b and b != "-")


READ_ROWS_JS = """
([actDim, projDim]) => {
  const val = (row, sel) => {
    const cell = row.querySelector(sel);
    if (!cell) return '';
    const inp = cell.querySelector('input.ui-autocomplete-input, input[type=text], textarea');
    return ((inp ? inp.value : cell.innerText) || '').trim();
  };
  return [...document.querySelectorAll('.flexGrid .body > .row')].map(r => ({
    code: val(r, '.cell.Tidkod'),
    start: val(r, '.cell.FromKlockslag'),
    end: val(r, '.cell.TomKlockslag'),
    activity: actDim ? val(r, `.cell.Kontering[data-dimensionsid="${actDim}"]`) : '',
    project: projDim ? val(r, `.cell.Kontering[data-dimensionsid="${projDim}"]`) : '',
    comment: val(r, '.cell.InternKommentar'),
  }));
}
"""

PROBLEMS_JS = """
() => {
  const shown = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const out = [];
  const bad = '.markInvalid, .invalidTime, .invalidStarttimeGreaterThanEndtime, ' +
              '.invalidBothOrNoneKlockslagRequired, .invalidDecimalFormat';
  document.querySelectorAll('.flexGrid ' + bad.split(', ').join(', .flexGrid ')).forEach(e => {
    const row = e.closest('.row');
    const idx = row ? [...row.parentNode.children].indexOf(row) + 1 : '?';
    out.push(`Row ${idx}: invalid value ${e.value !== undefined ? '"' + e.value + '"' : ''} (${e.className})`);
  });
  document.querySelectorAll('[data-role=warningmessages], .ui-dialog').forEach(e => {
    const t = (e.innerText || '').trim();
    if (t && shown(e)) out.push(t.replace(/\\s+/g, ' ').slice(0, 300));
  });
  return out;
}
"""

# The "Periodinformation" side panel: the month's Saldon (Flextid, Komptid, ...).
SALDO_JS = r"""() => {
  const p = document.querySelector('#periodinformation');
  if (!p) return null;
  const t = p.querySelector('.header .title .text, .header .text, .header');
  const head = ((t ? t.textContent : '').match(/Periodinformation\s+(.+)/) || [, ''])[1].trim();
  const rows = [...p.querySelectorAll('tr.saldoname')].map(tr => {
    const n = tr.querySelector('td.name'), v = tr.querySelector('td.value');
    return n ? [n.textContent.trim(), v ? v.textContent.trim() : ''] : null; }).filter(Boolean);
  return {period: head, rows};
}"""


def parse_hours(text: str) -> float | None:
    """Flex's '-18,98' as -18.98; empty means nothing booked (None)."""
    t = text.strip().replace("\u2212", "-").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return float(t) if t else None
    except ValueError:
        return None


SETTLED_JS = """
() => {
  if (window.jQuery && jQuery.active > 0) return false;
  const u = document.querySelector('#UpdateProgress');
  if (u && u.getClientRects().length > 0 && getComputedStyle(u).visibility !== 'hidden'
      && getComputedStyle(u).display !== 'none') return false;
  return true;
}
"""

# Resolves once the autocomplete input's hidden id field holds a chosen id
# (at once if it has none), or after a second.
PICKED_JS = """
(inp, empty) => new Promise(done => {
  let h = inp.nextElementSibling;  // as xpath following-sibling::input[@data-autocomplete-hiddenfield]
  while (h && !(h.tagName === 'INPUT' && h.hasAttribute('data-autocomplete-hiddenfield'))) h = h.nextElementSibling;
  const t0 = Date.now();
  const check = () => {
    if (!h || (h.value && h.value !== empty) || Date.now() - t0 > 1000) return done(true);
    setTimeout(check, 20);
  };
  check();
})
"""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _norm_time(s: str) -> str:
    m = re.match(r"^\s*(\d{1,2})[:.]?(\d{2})\s*$", s or "")
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else (s or "").strip()


def pick(options: list[str], *wanted: str) -> int | None:
    """Best autocomplete item for any of `wanted` (e.g. '57 - DevOps', 'DevOps').

    Tiers: exact; ends with ' - <name>' or ' <name>'; starts with; contains.
    """
    opts = [_norm(o) for o in options]
    ws = [_norm(w) for w in wanted if w and w.strip()]
    tests = (lambda o, w: o == w,
             lambda o, w: o.endswith(" - " + w) or o.endswith(" " + w),
             lambda o, w: o.startswith(w),
             lambda o, w: w in o)
    for test in tests:
        for w in ws:
            hits = [i for i, o in enumerate(opts) if test(o, w)]
            if hits:
                return hits[0]
    return None


def _matches(have: str, want: str) -> bool:
    h, w = _norm(have), _norm(want)
    return h == w or (bool(w) and w in h)


def rows_match(have: list[GridRow], want: list[FlexRow]) -> bool:
    have = sorted((r for r in have if r.filled), key=lambda r: _norm_time(r.start))
    want = sorted(want, key=lambda r: r.start)
    if len(have) != len(want):
        return False
    for h, w in zip(have, want):
        if _norm_time(h.start) != w.start or _norm_time(h.end) != w.end:
            return False
        if not _matches(h.code, w.code):
            return False
        if w.activity and not _matches(h.activity, w.activity):
            return False
        if w.project and not _matches(h.project, w.project):
            return False
    return True


def _row_ok(h: GridRow, w: FlexRow) -> bool:
    return (_norm_time(h.start) == w.start and _norm_time(h.end) == w.end and _matches(h.code, w.code)
            and (not w.activity or _matches(h.activity, w.activity))
            and (not w.project or _matches(h.project, w.project)))


def diff_rows(have: list[GridRow], want: list[FlexRow], lunch_code: str = "Lunch/Rast") -> str:
    """What differs: '   − row' sent but not in Flex, '   + row' in Flex but not sent."""
    left = [r for r in have if r.filled]
    missing = []
    for w in want:
        m = next((h for h in left if _row_ok(h, w)), None)
        if m is None:
            missing.append(w)
        else:
            left.remove(m)
    lines = [f"   − {GridRow(w.code, w.start, w.end, w.activity, w.project)}   (sent, not in Flex)" for w in missing]
    lines += [f"   + {h}   (in Flex, not sent)" for h in left]
    added_breaks = [h for h in left if _matches(h.code, lunch_code)]
    if added_breaks and not any(_matches(w.code, lunch_code) for w in missing):
        b = added_breaks[0]
        lines.append(f"Flex added a break by itself ({b.code} {_norm_time(b.start)}–{_norm_time(b.end)}), "
                     "probably the lunch in your schedule (Dagschema).")
    return "\n".join(lines)


class FlexSession:
    def __init__(self, cfg: Config, log: Log = print, password: str | None = None,
                 ask_input: AskInput | None = None, username: str | None = None,
                 on_catalog: Callable[[list[str], list[str]], None] | None = None,
                 on_saldo: Callable[[dict], None] | None = None):
        self.cfg = cfg
        self.on_saldo = on_saldo       # gets the current month's Saldon when a day of it is open
        self.f = cfg.flex
        self.log = log
        self.ask_input = ask_input
        self.on_catalog = on_catalog   # gets Flex's activity and project lists, once a session
        self._catalog_read = False
        self.username = username or self.f.get("username", "")
        self.password = password if password is not None else get_password(self.username)
        self._pw = None
        self.ctx = None
        self.page = None
        self.act_dim = self.proj_dim = ""
        self._quick_misses = 0         # quick picks (type + Tab) that Flex didn't take

    # ---- browser lifecycle -----------------------------------------------------

    def __enter__(self) -> "FlexSession":
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        kw = dict(
            user_data_dir=str(browser_profile_dir()),
            headless=bool(self.f.get("headless")),
            slow_mo=int(self.f.get("slow_mo_ms", 0)),
            locale="sv-SE",
        )
        if kw["headless"]:
            kw["viewport"] = {"width": 1700, "height": 1000}
        else:
            kw["no_viewport"] = True
            kw["args"] = ["--start-maximized"]
        channel = self.f.get("browser_channel") or None
        try:
            self.ctx = self._pw.chromium.launch_persistent_context(channel=channel, **kw)
        except Exception as e:
            if not channel:
                raise FlexError(f"Could not start the browser: {e}\n"
                                "Run:  python -m playwright install chromium") from e
            self.log(f"Could not start '{channel}' ({str(e).splitlines()[0]}); trying Playwright's Chromium.")
            try:
                self.ctx = self._pw.chromium.launch_persistent_context(**kw)
            except Exception as e2:
                raise FlexError(f"Could not start a browser: {e2}\n"
                                "Run:  python -m playwright install chromium") from e2
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(15000)
        # Leaving a page with unsaved rows raises a beforeunload prompt: accept it.
        self.page.on("dialog", self._on_dialog)
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    def _on_dialog(self, dialog) -> None:
        if dialog.message:
            self.log(f"Browser dialog: {dialog.message}")
        dialog.accept()

    # ---- helpers ------------------------------------------------------------------

    def _settle(self, timeout: int = 20000) -> None:
        """Wait until Flex is done: no ajax running and no progress spinner."""
        self.page.wait_for_timeout(20)  # let a request that an action starts get going
        try:
            self.page.wait_for_function(SETTLED_JS, timeout=timeout, polling=50)
        except Exception:
            pass

    def _safe_count(self, selector: str) -> int:
        try:
            return self.page.locator(selector).count()
        except Exception:
            return 0   # page is navigating

    def _on_grid(self) -> bool:
        return self._safe_count(".flexGrid .head") > 0 and self._safe_count("#CurrentDatum") > 0

    def day_url(self, d: date) -> str:
        q = {}
        if self.f.get("anstallning_id"):
            q["anstallningId"] = self.f["anstallning_id"]
        q["datum"] = d.isoformat()
        return f"{self.f['base_url'].rstrip('/')}/Tid/Dagredovisning?{urlencode(q)}"

    # ---- login / navigation ------------------------------------------------------

    def _eval(self, js: str, arg=None):
        try:
            return self.page.evaluate(js, arg)
        except Exception:
            return None   # page is navigating

    def _login_stage(self) -> tuple[str, str] | None:
        """("password", selector) or ("username", selector) on a login page, else None."""
        if self._safe_count("input[type=password]:visible"):
            return "password", "input[type=password]:visible"
        sel = self._eval(USER_INPUT_JS, False)
        return ("username", sel) if sel else None

    def _page_text(self, limit: int = 600) -> str:
        text = self._eval("() => document.body ? document.body.innerText : ''") or ""
        return re.sub(r"\s*\n\s*", "\n", text).strip()[:limit]

    def _looks_like_mfa(self) -> bool:
        return bool(MFA_TEXT.search(self._page_text(3000)))

    def _screenshot(self) -> bytes | None:
        try:
            return self.page.screenshot()
        except Exception:
            return None

    def _ask(self, text: str, field: str, option: str | None = None):
        """Ask the user (headless only). Raises FlexError on cancel. With `option` (the
        label of a checkbox to offer) the answer is (text, ticked)."""
        if self.ask_input is None:
            raise FlexError("Flex wants a login step, but the browser is headless and TSTime can't ask "
                            "you here. Turn off 'headless' in Settings for this login.")
        shot = self._screenshot()
        page = "" if shot else self._page_text(300)   # the picture shows the page better
        if page:
            text += f"\n\nThe page says:\n{page}"
        answer = (self.ask_input(text, shot, field, option) if option
                  else self.ask_input(text, shot, field))
        tick = None
        if isinstance(answer, tuple):
            answer, tick = answer
        if answer is None:
            raise FlexError("Login cancelled.")
        answer = answer.strip() if field != "password" else answer
        return (answer, bool(tick)) if option else answer

    def _submit(self, selector: str | None, value: str) -> None:
        """Type `value` into the field (or where the focus is) and press Enter."""
        if selector:
            inp = self.page.locator(selector).first
            inp.fill(value)
            inp.press("Enter")
        else:
            self.page.keyboard.type(value)
            self.page.keyboard.press("Enter")
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=20000)
        except Exception:
            pass
        self.page.wait_for_timeout(300)

    def _ensure_on_grid(self, url: str) -> None:
        """Wait for the Tidrapport grid, getting through the login on the way:
        e-mail, password and MFA code, each on its own page (Visma Connect) or
        together. Saved details are filled in by themselves. With the browser
        visible you type the rest there; headless, TSTime asks you in a dialog.
        Gives up after login_timeout_s without any progress."""
        timeout = float(self.f.get("login_timeout_s") or 60)
        headless = bool(self.f.get("headless"))
        known = {"username": self.username or "", "password": self.password or ""}
        tries = {"username": 0, "password": 0, "code": 0}   # what we sent, per step
        asks = {"username": 0, "password": 0, "code": 0, "page": 0}
        last_sent = ""          # step we sent last; seeing it again means it was refused
        in_login = told_login = told_nav = renavigated = False
        last_url, last_progress = "", _time.monotonic()

        def progress() -> None:
            nonlocal last_progress
            last_progress = _time.monotonic()

        while _time.monotonic() - last_progress < timeout:
            if self._on_grid():
                return
            try:
                cur_url = self.page.url
            except Exception:
                cur_url = last_url
            if cur_url != last_url:
                last_url = cur_url
                progress()
            stage = self._login_stage()
            mfa = None if stage or not in_login else self._eval(MFA_INPUT_JS)
            step, sel = stage if stage else (("code", mfa["input"]) if mfa else (None, None))

            if step:
                in_login = True
                refused = last_sent == step
                labels = {"username": "e-mail address (username)", "password": "password", "code": "login code"}
                if step != "code" and known[step] and tries[step] == 0:
                    # saved details: fill them in
                    if step == "password":  # some pages show the username again
                        user = self._eval(USER_INPUT_JS, True)
                        if user and known["username"] and not self.page.locator(user).first.input_value():
                            self.page.locator(user).first.fill(known["username"])
                    self.log(f"Logging in to Flex ({labels[step]}) …")
                    tries[step] += 1
                    last_sent = step
                    self._submit(sel, known[step])
                    progress()
                    continue
                if headless:
                    if asks[step] >= 3:
                        raise FlexError(f"Flex did not accept the {labels[step]} (3 tries).")
                    asks[step] += 1
                    if step == "code":
                        text = ("Flex asks for a login code (MFA)." + (" The last code was not accepted."
                                if refused else "") + "\n\nEnter the code from your authenticator app, "
                                "text message or e-mail.")
                    else:
                        text = (f"Flex asks for your {labels[step]}."
                                + (f" The last one was not accepted." if refused else "")
                                + ("\n\nTip: save it in Settings to skip this next time."
                                   if step == "username" or not known[step] else ""))
                    remember = mfa.get("remember") if step == "code" and mfa else None
                    value = self._ask(text, step, (mfa.get("rememberLabel") or "Don't ask again on this computer")
                                      if remember else None)
                    if isinstance(value, tuple):   # (code, tick the "remember" box)
                        value, tick = value
                        if tick and remember:
                            try:
                                self.page.locator(remember).first.check()
                            except Exception:
                                pass
                    progress()
                    if value:
                        known[step] = value
                        tries[step] += 1
                        last_sent = step
                        self.log(f"Sending the {labels[step]} to Flex …")
                        self._submit(sel, value)
                        progress()
                    renavigated = False
                    continue
                if not told_login:  # visible browser: the user does it there
                    told_login = True
                    self.log("Log in to Flex in the browser window (the app waits). "
                             "The login is remembered for next time.")
                if step == "code":
                    renavigated = False
                self.page.wait_for_timeout(500)
                continue

            last_sent = ""
            idle = _time.monotonic() - last_progress
            if (in_login or told_login) and not renavigated and idle > 1.5 and not self._looks_like_mfa():
                # Logged in but landed on the start page (no new page for a moment): go to the day.
                renavigated = True
                try:
                    self.page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                if not self._login_stage() and not self._on_grid():
                    self.page.goto(url, wait_until="domcontentloaded")
                progress()
                continue
            if headless and asks["page"] < 3 and (idle > 20 or (in_login and idle > 3 and self._looks_like_mfa())):
                # headless and stuck on a page we don't know (e.g. "approve on your phone"): show it
                asks["page"] += 1
                value = self._ask("Flex shows a page TSTime doesn't recognise (see the picture). If it asks "
                                  "for a code, type it here. If you approved the sign-in somewhere else, "
                                  "leave the field empty and press OK.", "code")
                if value:
                    self._submit(None, value)
                else:
                    self.page.wait_for_timeout(1500)
                renavigated = False
                progress()
                continue
            if not told_nav and not headless and idle > 20:
                told_nav = True
                self.log("Can't find the Tidrapport grid. In the browser, open Tid > Tidrapport "
                         "(Dagvy) and the app will continue.")
            self.page.wait_for_timeout(500)
        raise FlexError(f"Gave up: Flex showed no progress for {int(timeout)} s"
                        + (" (the browser is headless; turn that off in Settings to see what it shows)."
                           if headless else "."))

    def _learn_anstallning_id(self) -> None:
        href = ""
        try:
            href = self.page.locator("#dagVyLinkButton").get_attribute("href", timeout=2000) or ""
        except Exception:
            pass
        aid = parse_qs(urlparse(href).query).get("anstallningId", [""])[0]
        if aid and aid != self.f.get("anstallning_id"):
            self.f["anstallning_id"] = aid
            self.cfg.save()
            self.log("Saved your Flex employee id for direct links.")

    def _find_dimensions(self) -> None:
        dims = self.page.eval_on_selector_all(
            ".flexGrid .head .cell.Kontering",
            "els => els.map(e => [(e.getAttribute('title') || e.innerText || '').trim(),"
            " e.getAttribute('data-dimensionsid') || ''])")
        by_title = {_norm(t): i for t, i in dims if i}
        self.act_dim = by_title.get(_norm(self.f["activity_column"]), "")
        self.proj_dim = by_title.get(_norm(self.f["project_column"]), "")
        if not self.act_dim or not self.proj_dim:
            raise FlexError("Could not find the Aktivitet/Projekt columns. Columns found: "
                            + ", ".join(t for t, _ in dims))

    def open_day(self, d: date) -> None:
        self.log(f"Opening {d} in Flex …")
        url = self.day_url(d)
        self.page.goto(url, wait_until="domcontentloaded")
        self._ensure_on_grid(url)
        self._settle()
        self._learn_anstallning_id()
        datum = self.page.locator("#CurrentDatum")
        if datum.input_value() != d.isoformat():
            # We got here by a manual navigation, so the date may be different.
            self.page.goto(self.day_url(d), wait_until="domcontentloaded")
            self._ensure_on_grid(url)
            self._settle()
            if datum.input_value() != d.isoformat():
                raise FlexError(f"Flex shows {datum.input_value()}, not {d}.")
        self._find_dimensions()
        if self.on_catalog and not self._catalog_read:
            self._catalog_read = True
            self._read_catalog()

    def read_choices(self, dim: str) -> list[str] | None:
        """Every choice Flex offers in the picker of dimension `dim` ('57 - DevOps', …)."""
        sel = f'.cell.Kontering[data-dimensionsid="{dim}"] input.ui-autocomplete-input'
        if not self._safe_count(sel):
            return None
        return self.page.evaluate(CHOICES_JS, sel)

    def _read_catalog(self) -> None:
        """Pass Flex's current activity and project lists to on_catalog. Never fatal."""
        try:
            acts, projs = self.read_choices(self.act_dim), self.read_choices(self.proj_dim)
        except Exception as e:
            self.log(f"Could not read the activity/project lists from Flex: {str(e).splitlines()[0]}")
            return
        if not acts or not projs:
            self.log("Could not read the activity/project lists from Flex; keeping the ones TSTime has.")
            return
        self.on_catalog(acts, projs)

    # ---- grid ---------------------------------------------------------------------

    def read_rows(self) -> list[GridRow]:
        raw = self.page.evaluate(READ_ROWS_JS, [self.act_dim, self.proj_dim])
        return [GridRow(**r) for r in raw]

    def problems(self) -> list[str]:
        return self.page.evaluate(PROBLEMS_JS)

    def _empty_row_index(self) -> int:
        for attempt in range(2):
            for i, r in enumerate(self.read_rows()):
                if not r.filled:
                    return i
            if attempt == 0:
                self.log("Adding a row (Infoga rad) …")
                self.page.locator("#insertButton").click()
                self._settle()
        raise FlexError("Could not get an empty row in Flex.")

    QUICK_MISSES = 3  # after this many, stop trying quick picks this session

    def _quick_pick(self, inp, value: str, title: str | None) -> bool:
        """Type the whole name and Tab out: Flex takes an exact name without the list.
        True only if Flex filled in its id and shows exactly the wanted name."""
        if self._quick_misses >= self.QUICK_MISSES:
            return False
        inp.focus()  # not click(): its checks that the field is ready cost ~0.15 s a field
        inp.fill(title or value)
        inp.press("Tab")
        self._settle()
        # Flex fills in the hidden id a moment after Tab: watch for it in the page
        try:
            inp.evaluate(PICKED_JS, EMPTY_ID)
        except Exception:
            pass  # not within a second: the checks below fail and the list is used
        hidden = inp.locator("xpath=following-sibling::input[@data-autocomplete-hiddenfield]")
        text = _norm(inp.input_value())
        named = text in (_norm(title or value), _norm(value)) or _norm(name_of(text)) == _norm(value)
        ok = named and (not hidden.count() or (hidden.input_value() or EMPTY_ID) != EMPTY_ID)
        if not ok:
            self._quick_misses += 1
        return ok

    def _autocomplete(self, inp, value: str, what: str, titles: list[str] | None = None) -> None:
        inp.wait_for(state="visible")
        if self._quick_pick(inp, value, title_for(value, titles or [])):
            return
        inp.click()
        inp.fill("")
        # All but the last letter at once, then a real key press: that is what makes
        # the autocomplete search (one search, for the whole name).
        if len(value) > 1:
            inp.fill(value[:-1])
        inp.press_sequentially(value[-1:])
        items = self.page.locator("ul.ui-autocomplete:visible li.ui-menu-item")
        try:
            items.first.wait_for(state="visible", timeout=8000)
        except Exception:
            inp.press("Escape")
            raise FlexError(f"{what} '{value}' is not in Flex (no suggestions). "
                            "Check the spelling in Settings.")
        self._settle()  # let the list finish refreshing after the last keystroke
        texts = [t.strip() for t in items.all_inner_texts()]
        title = title_for(value, titles or [])
        idx = pick(texts, *([title] if title else []), value)
        if idx is None:
            inp.press("Escape")
            raise FlexError(f"{what} '{value}' is not in Flex. Suggestions were: {', '.join(texts)}")
        items.nth(idx).click()
        self._settle()
        hidden = inp.locator("xpath=following-sibling::input[@data-autocomplete-hiddenfield]")
        if hidden.count():
            for _ in range(30):
                if (hidden.input_value() or EMPTY_ID) != EMPTY_ID:
                    return
                self.page.wait_for_timeout(100)
            raise FlexError(f"Flex did not accept {what} '{value}'.")

    def _type_time(self, inp, hhmm: str, what: str) -> None:
        # Choosing a Tidkod makes Flex redraw the row a moment later, which can wipe
        # a time typed too soon: check, and type it again if so.
        got = ""
        for attempt in range(4):
            if attempt:
                self.page.wait_for_timeout(150 * attempt)
            inp.focus()
            inp.fill(hhmm)
            inp.press("Tab")
            self._settle()
            got = _norm_time(inp.input_value())
            if got == hhmm:
                return
        raise FlexError(f"{what} shows '{got}' in Flex, expected {hhmm}.")

    def _fill_row(self, i: int, row: FlexRow) -> None:
        self.log(f"  {row.code}  {row.start}–{row.end}  {row.activity}  {row.project}".rstrip())
        r = self.page.locator(ROWS).nth(i)
        r.evaluate("row => { window.__tstimeRow = row; }")
        self._autocomplete(r.locator(".cell.Tidkod input.ui-autocomplete-input"), row.code, "Tidkod")
        # Choosing a Tidkod makes Flex redraw the row: a lookup, a short pause, then
        # a second request (~0.3 s in all). A time typed before the redraw is wiped,
        # and "no request running" can land in the pause: wait for the new row.
        try:
            self.page.wait_for_function("() => !window.__tstimeRow || !window.__tstimeRow.isConnected",
                                        timeout=2000, polling=20)
        except Exception:
            pass  # no redraw this time: the times are checked as they are typed
        self._settle()
        # nth(i) is looked up again on each use, so it finds the new row.
        self._type_time(r.locator(".cell.FromKlockslag input[type=text]"), row.start, "Fr.o.m.")
        self._type_time(r.locator(".cell.TomKlockslag input[type=text]"), row.end, "T.o.m.")
        if row.activity:
            self._autocomplete(
                r.locator(f'.cell.Kontering[data-dimensionsid="{self.act_dim}"] input.ui-autocomplete-input'),
                row.activity, "Aktivitet", self.cfg.get("flex_activities"))
        if row.project:
            self._autocomplete(
                r.locator(f'.cell.Kontering[data-dimensionsid="{self.proj_dim}"] input.ui-autocomplete-input'),
                row.project, "Projekt", self.cfg.get("flex_projects"))
        if row.comment:
            r.locator(".cell.InternKommentar textarea").fill(row.comment)

    def fill_day(self, d: date, rows: list[FlexRow]) -> str:
        """Type `rows` into the day. Returns 'filled', or 'already' if Flex already has exactly them."""
        self.open_day(d)
        existing = [r for r in self.read_rows() if r.filled]
        if existing:
            if rows_match(existing, rows):
                return "already"
            raise FlexError(f"Flex already has {len(existing)} row(s) on {d} that differ from yours:\n"
                            f"{diff_rows(existing, rows, self.f.get('lunch_code', 'Lunch/Rast'))}\n"
                            "Nothing was changed. Clear the day in Flex (Rensa dag) or fix it by hand.")
        for row in rows:
            self._fill_row(self._empty_row_index(), row)
        probs = self.problems()
        if probs:
            raise FlexError("Flex reports problems:\n  " + "\n  ".join(probs))
        if not rows_match(self.read_rows(), rows):
            raise FlexError("The rows in Flex don't match what was typed (nothing is saved):\n"
                            + diff_rows(self.read_rows(), rows, self.f.get("lunch_code", "Lunch/Rast")))
        return "filled"

    def save(self, d: date, rows: list[FlexRow]) -> None:
        self.log(f"Saving {d} (Spara) …")
        self.page.locator("#ButtonSave").click()
        self._settle(30000)
        self.page.wait_for_timeout(200)
        self._settle(30000)
        probs = self.problems()
        if probs:
            raise FlexError("Flex reports problems after Spara:\n  " + "\n  ".join(probs))
        # read the day back from Flex and compare with what was sent
        if not (self._on_grid() and self.page.locator("#CurrentDatum").input_value() == d.isoformat()):
            self.open_day(d)
        self._find_dimensions()
        have = [r for r in self.read_rows() if r.filled]
        if not rows_match(have, rows):
            raise FlexError("Spara went through, but Flex changed the rows, so the day isn't marked as "
                            "sent:\n" + diff_rows(have, rows, self.f.get("lunch_code", "Lunch/Rast")))
        self.log(f"{d}: checked after Spara: Flex has exactly these {len(have)} row(s).")

    def grid_picture(self) -> bytes | None:
        """A screenshot of the Tidrapport grid (the whole page if that fails)."""
        try:
            return self.page.locator(".flexGrid").first.screenshot()
        except Exception:
            try:
                return self.page.screenshot()
            except Exception:
                return None

    # ---- Klarmarkera (Status: Preliminär -> ready) ---------------------------------

    def read_saldo(self) -> dict | None:
        """The open month's Saldon: {"period": "december 2026", "values": {name: hours}}."""
        try:
            got = self._eval(SALDO_JS)
        except Exception:
            return None
        if not got or not got.get("rows"):
            return None
        return {"period": got.get("period", ""),
                "values": {name: parse_hours(v) for name, v in got["rows"]}}

    def report_saldo(self, d: date) -> None:
        """If day d is in this month, pass this month's Saldon on (TSTime keeps an eye on them)."""
        today = date.today()
        if not self.on_saldo or (d.year, d.month) != (today.year, today.month):
            return
        saldo = self.read_saldo()
        if saldo:
            self.on_saldo(saldo)

    def status_text(self) -> str:
        loc = self.page.locator(".textToolbarBtn.dropDown", has_text="Status")
        try:
            return loc.first.inner_text(timeout=3000).strip() if loc.count() else ""
        except Exception:
            return ""

    def _confirm_dialog(self) -> None:
        """If Flex pops up a confirmation, press its Klarmarkera/OK/Ja button."""
        dialog = self.page.locator(".ui-dialog:visible").last
        try:
            dialog.wait_for(state="visible", timeout=2500)
        except Exception:
            return  # no dialog: the click did it directly
        buttons = dialog.locator("button:visible, input[type=button]:visible, input[type=submit]:visible")
        texts = [(t or "").strip() for t in buttons.all_inner_texts()]
        if not any(texts):  # <input> buttons carry their text in value
            texts = [buttons.nth(i).get_attribute("value") or "" for i in range(buttons.count())]
        for i, t in enumerate(texts):
            if re.fullmatch(r"(klarmarkera( dag)?|ok|ja|bekräfta|spara)", t.strip(), re.I):
                buttons.nth(i).click()
                return
        text = re.sub(r"\s+", " ", dialog.inner_text())[:300]
        raise FlexError(f"Flex asked something I don't know how to answer: {text}")

    def mark_ready(self, d: date) -> None:
        """Press Status > Klarmarkera dag for the open day."""
        link = self.page.locator(
            f'a.granskningbutton[data-verb="Klarmarkera"][data-fromdatum="{d.isoformat()}"]')
        if link.count() == 0:
            st = self.status_text()
            if not st or "prelimin" in st.lower():
                raise FlexError(f"Couldn't find 'Klarmarkera dag' in Flex ({st or 'no Status menu'}).")
            self.log(f"{d}: already '{st}'.")
            return
        self.log(f"Marking {d} as ready (Klarmarkera) …")
        try:
            self.page.locator(".textToolbarBtn.dropDown", has_text="Status").first.hover()
            link.first.click(timeout=3000)
        except Exception:
            link.first.evaluate("el => el.click()")  # menu didn't open on hover
        self._settle()
        self._confirm_dialog()
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
        self._settle(30000)
        probs = self.problems()
        if probs:
            raise FlexError("Flex reports problems after Klarmarkera:\n  " + "\n  ".join(probs))
        st = self.status_text()
        if "prelimin" in st.lower():
            raise FlexError(f"Klarmarkera didn't take effect: Flex still shows '{st}'.")
        self.log(f"{d}: {st or 'marked ready'}.")

    def dump(self, folder) -> list:
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        html = folder / f"flex-{stamp}.html"
        png = folder / f"flex-{stamp}.png"
        html.write_text(self.page.content(), encoding="utf-8")
        self.page.screenshot(path=str(png), full_page=True)
        return [html, png]


def sync_days(cfg: Config, plan: list[tuple[date, list[FlexRow]]], log: Log, ask: Ask,
              on_done: Callable[[date, bool, str], None], ask_input: AskInput | None = None,
              username: str | None = None, password: str | None = None,
              on_catalog: Callable[[list[str], list[str]], None] | None = None,
              on_saldo: Callable[[dict], None] | None = None) -> None:
    """Fill (and save) each day in `plan` in one browser session."""
    auto = bool(cfg.flex.get("auto_save"))
    ready = bool(cfg.flex.get("mark_ready"))
    with FlexSession(cfg, log, password=password, ask_input=ask_input, username=username,
                     on_catalog=on_catalog, on_saldo=on_saldo) as s:

        def finish(d: date, msg: str) -> None:
            """The rows are in Flex; Klarmarkera if asked to, then report."""
            if ready:
                try:
                    s.mark_ready(d)
                    msg += ", marked ready"
                except FlexError as e:
                    log(f"{d}: {e}")
                    msg += f", but not marked ready: {e}"
                    if not s.f.get("headless"):
                        ask(f"Flex problem on {d}", f"The rows are saved, but Klarmarkera failed:\n\n{e}\n\n"
                            "The browser stays open so you can look. Press OK to continue.")
            s.report_saldo(d)
            on_done(d, True, msg)

        for d, rows in plan:
            try:
                result = s.fill_day(d, rows)
                if result == "already":
                    log(f"{d}: Flex already has these rows.")
                    finish(d, "already in Flex")
                    continue
                headless = bool(s.f.get("headless"))
                have = "\n".join(f"   {r}" for r in s.read_rows() if r.filled)
                if not auto and not ask(
                        f"Check {d} in Flex",
                        f"{len(rows)} row(s) are filled in for {fmt_day(d, True)}"
                        + (" (the browser is hidden: this is what it shows)." if headless
                           else " in the browser window.")
                        + f"\n\nTSTime read these rows back from Flex, and they match what it sent:\n{have}"
                        + "\n\nNot saved yet:\n  Yes = press Spara"
                        + (" and Klarmarkera" if ready else "") + " and mark the day as sent\n"
                        "  No = skip this day (nothing is saved)",
                        s.grid_picture() if headless else None):
                    log(f"{d}: skipped, not saved.")
                    on_done(d, False, "skipped")
                    continue
                s.save(d, rows)
                log(f"{d}: saved in Flex.")
                finish(d, "saved")
            except FlexError as e:
                log(f"{d}: {e}")
                on_done(d, False, str(e))
                if not s.f.get("headless"):
                    ask(f"Flex problem on {d}",
                        f"{e}\n\nThe browser stays open so you can look. Press OK to continue.")
            except Exception as e:  # Playwright errors: report and stop this day
                log(f"{d}: unexpected error: {e}")
                on_done(d, False, f"unexpected error: {e}")


def fetch_days(cfg: Config, days: list[date], log: Log, on_rows: Callable[[date, list[FlexRow]], None],
               on_fail: Callable[[date, str], None], ask_input: AskInput | None = None,
               username: str | None = None, password: str | None = None,
               on_catalog: Callable[[list[str], list[str]], None] | None = None,
               on_saldo: Callable[[dict], None] | None = None) -> None:
    """Read what Flex has on each day (changes nothing in Flex)."""
    with FlexSession(cfg, log, password=password, ask_input=ask_input, username=username,
                     on_catalog=on_catalog, on_saldo=on_saldo) as s:
        for d in days:
            try:
                s.open_day(d)
                s.report_saldo(d)
                rows = [FlexRow(r.code, _norm_time(r.start), _norm_time(r.end), r.activity, r.project, r.comment)
                        for r in s.read_rows() if r.filled]
                log(f"{d}: Flex has {len(rows)} row(s).")
                on_rows(d, rows)
            except FlexError as e:
                log(f"{d}: {e}")
                on_fail(d, str(e))


def fetch_saldo(cfg: Config, log: Log, on_saldo: Callable[[dict], None], ask_input: AskInput | None = None,
                username: str | None = None, password: str | None = None,
                on_catalog: Callable[[list[str], list[str]], None] | None = None) -> None:
    """Open today in Flex and read this month's Saldon (changes nothing in Flex)."""
    with FlexSession(cfg, log, password=password, ask_input=ask_input, username=username,
                     on_catalog=on_catalog) as s:
        s.open_day(date.today())
        saldo = s.read_saldo()
        if not saldo:
            raise FlexError("Couldn't find the Saldon (Periodinformation) on the day page.")
        log(f"Read the Saldon for {saldo['period'] or 'this month'}.")
        on_saldo(saldo)


# ---- command line (for testing and for sending page dumps) ---------------------

def _cli() -> None:
    ap = argparse.ArgumentParser(prog="python -m tstime.flex", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe", help="open a day, list its rows, save an HTML dump + screenshot")
    p.add_argument("--date", default=date.today().isoformat())
    p = sub.add_parser("fill", help="fill a tracked day into Flex without saving, then wait")
    p.add_argument("--date", default=date.today().isoformat())
    p.add_argument("--save", action="store_true", help="press Spara afterwards")
    args = ap.parse_args()
    d = date.fromisoformat(args.date)
    cfg = Config()

    def console_input(text: str, _png, field: str) -> str | None:
        import getpass
        print(text)
        try:
            return getpass.getpass("Password: ") if field == "password" else input(f"{field} (empty = continue): ")
        except EOFError:
            return None

    with FlexSession(cfg, ask_input=console_input) as s:
        if args.cmd == "probe":
            s.open_day(d)
            print(f"Aktivitet dimension: {s.act_dim}\nProjekt dimension:   {s.proj_dim}")
            for i, r in enumerate(s.read_rows(), 1):
                print(f"Row {i}: {r if r.filled else '(empty)'}")
            for p in s.dump(data_dir() / "debug"):
                print(f"Saved {p}")
        else:
            from .store import TimeStore, flex_rows
            store = TimeStore(data_dir() / "timelog.json")
            f = cfg.flex
            rows = flex_rows(store.day(d), cfg["round_minutes"], f["work_code"], f["lunch_code"])
            print(f"{s.fill_day(d, rows)}: {len(rows)} row(s)")
            if args.save:
                s.save(d, rows)
                print("Saved.")
        input("Press Enter to close the browser … ")


if __name__ == "__main__":
    try:
        _cli()
    except FlexError as e:
        sys.exit(f"Error: {e}")
