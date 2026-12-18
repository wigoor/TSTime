"""A tiny stand-in for FlexHRM's Tidrapport day view, for testing the driver.

It copies the class names / ids the driver relies on (taken from a saved copy of
the real page): login redirect, autocomplete menus with hidden id fields,
"Infoga rad", and Spara posting the rows back.
"""
from __future__ import annotations

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ACT_DIM = "00000001-aaaa"
PROJ_DIM = "00000002-bbbb"
ART_DIM = "00000003-cccc"
CHOICES = {
    "tidkod": ["Arbetstid", "Lunch/Rast", "Semester", "Sjuk"],
    ACT_DIM: ["7 - Meeting", "15 - Testing", "10 - Programming", "Meeting customer"],
    PROJ_DIM: ["55 - General development", "57 - DevOps", "58 - Internal tools", "Website (Mobile) - Website (Mobile)",
               "Website - Website", "2025-60 - Customer Portal", "2025-25 - Customer Portal full feature"],
    ART_DIM: ["Normal"],
}
EMP = "emp-123"

PAGE = """<!DOCTYPE html><html><head><title>Tidrapport - Dagvy</title>
<style>.hidden{display:none} ul.ui-autocomplete{position:absolute;background:#fff;border:1px solid #999;
list-style:none;margin:0;padding:0} .row{display:flex} .cell{min-width:120px}</style></head><body>
<a id="dagVyLinkButton" href="/Tid/Dagredovisning?anstallningId=EMP&amp;datum=DATE">Dagvy</a>
<button id="ButtonSave">Spara</button>
<ul><li class="toolbarButtonWithMenu"><button class="toolbarBtn"><span class="textToolbarBtn dropDown">Status: STATUS</span></button>
<nav class="verticalSubmenu" style="display:none"><ul><li title="Klarmarkera dag"><a class="granskningbutton checkDirtyNew"
 data-verb="VERB" data-fromdatum="DATE" href="#">VERB dag</a></li></ul></nav></li></ul>
<div class="ui-dialog" id="readyDialog" style="display:none"><p>Vill du klarmarkera dagen?</p>
 <button id="readyNo">Avbryt</button><button id="readyYes">Klarmarkera</button></div>
<input id="CurrentDatum" value="DATE">
<div class="flexGrid"><div class="head"><div class="row">
 <div class="cell rownumber"></div><div class="cell Tidkod" title="Tidkod">Tidkod</div>
 <div class="cell FromKlockslag" title="Fr.o.m. klockslag">Fr.o.m.</div>
 <div class="cell TomKlockslag" title="T.o.m. klockslag">T.o.m.</div><div class="cell Tid">Tid</div>
 <div class="cell Kontering" title="Tidsartikel" data-dimensionsid="ART">Tidsartikel</div>
 <div class="cell Kontering" title="Aktivitet" data-dimensionsid="ACT">Aktivitet</div>
 <div class="cell Kontering" title="Projekt" data-dimensionsid="PROJ">Projekt</div>
 <div class="cell InternKommentar" title="Intern kommentar">Intern kommentar</div>
</div></div><div class="bodyWrapper"><div class="body">ROWS</div></div></div>
<a id="insertButton" href="">Infoga rad</a>
<div id="periodinformation" class="sideInfo"><div class="sideInfoContent"><div class="header"><div class="title">
 <span class="text">Periodinformation PERIOD</span></div></div><div class="saldoTableWrapper"><table>SALDO_LIST</table></div></div></div>
<ul class="ui-autocomplete" style="display:none"></ul>
<script>
const CHOICES = CHOICES_JSON; let dirty = false; let n = 0;
// enough of jQuery UI for the pickers' sources (the real page has jQuery UI)
window.jQuery = el => ({
  autocomplete: cmd => cmd !== 'instance' ? null : {source(req, resp) {
    const q = (req.term || '').toLowerCase();
    const opts = (NEEDS_TERM && !q) ? [] : CHOICES[el.dataset.kind].filter(o => o.toLowerCase().includes(q));
    setTimeout(() => resp(opts.map(o => ({label: o, value: o}))), 30); }},
  data: () => null});
function ac(kind, v) { return `<div class="textBoxWrapper autoCompleteWrapper"><input class="ui-autocomplete-input"
  data-kind="${kind}" value="${v}"><input type="hidden" data-autocomplete-hiddenfield
  value="${v ? 'id-' + v : '00000000-0000-0000-0000-000000000000'}"></div>`; }
function rowHtml(r) { r = r || {}; n++; const k = (d) => r[d] || '';
  return `<div class="row"><input type="hidden" name="Tidrapportdag.Tidrader.Index" value="k${n}">
   <div class="cell rownumber">${n}</div><div class="cell Tidkod">${ac('tidkod', r.code || '')}</div>
   <div class="cell FromKlockslag"><input type="text" class="relativeTimeField" value="${r.start || ''}"></div>
   <div class="cell TomKlockslag"><input type="text" class="relativeTimeField" value="${r.end || ''}"></div>
   <div class="cell Tid readonly"><span></span></div>
   <div class="cell Kontering" style="display:none"></div>
   <div class="cell Kontering" data-dimensionsid="ART">${ac('ART', '')}</div>
   <div class="cell Kontering" data-dimensionsid="ACT">${ac('ACT', r.activity || '')}</div>
   <div class="cell Kontering utokatProjekt" data-dimensionsid="PROJ">${ac('PROJ', r.project || '')}</div>
   <div class="cell InternKommentar"><textarea>${r.comment || ''}</textarea></div></div>`; }
const body = document.querySelector('.flexGrid .body');
body.innerHTML = (SAVED.length ? SAVED : [null]).map(rowHtml).join('');
const menu = document.querySelector('ul.ui-autocomplete'); let target = null;
let pending = null;
function choose(t, value) {  // what picking a suggestion does
  t.value = value; t.nextElementSibling.value = 'id-' + value; menu.style.display = 'none';
  // choosing a Tidkod re-renders the row (Flex does an ajax round trip here)
  if (t.dataset.kind === 'tidkod') { const row = t.closest('.row');
    const vals = {code: value}; const tmp = document.createElement('div');
    setTimeout(() => { tmp.innerHTML = rowHtml(vals); row.replaceWith(tmp.firstElementChild); }, 100); } }
// leaving a picker: the search is cancelled and an exact name is taken (like Flex)
document.addEventListener('focusout', e => {
  const t = e.target; if (!t.classList || !t.classList.contains('ui-autocomplete-input')) return;
  clearTimeout(pending); menu.style.display = 'none';
  if (!QUICK_TAB || !t.value) return;
  const hit = CHOICES[t.dataset.kind].find(o => o.toLowerCase() === t.value.trim().toLowerCase());
  if (hit && t.nextElementSibling.value !== 'id-' + hit) choose(t, hit); });
menu.addEventListener('mousedown', e => e.preventDefault());  // clicking the list keeps focus
document.addEventListener('input', e => {
  const t = e.target; if (!t.classList.contains('ui-autocomplete-input')) return;
  dirty = true; target = t; t.nextElementSibling.value = '00000000-0000-0000-0000-000000000000';
  const q = t.value.toLowerCase(); const opts = CHOICES[t.dataset.kind].filter(o => o.toLowerCase().includes(q));
  // answer "asynchronously", like the real ajax lookup
  clearTimeout(pending);
  pending = setTimeout(() => { if (!opts.length || !q) { menu.style.display = 'none'; return; }
    const r = t.getBoundingClientRect();
    menu.style.left = r.left + 'px'; menu.style.top = (r.bottom + window.scrollY) + 'px';
    menu.innerHTML = opts.map(o => `<li class="ui-menu-item"><a>${o}</a></li>`).join('');
    menu.style.display = 'block'; }, 150);
});
menu.addEventListener('click', e => { const li = e.target.closest('li'); if (!li || !target) return;
  choose(target, li.innerText.trim()); });
document.addEventListener('change', e => { if (e.target.classList.contains('relativeTimeField')) {
  dirty = true; const m = e.target.value.match(/^(\\d{1,2})[:.]?(\\d{2})$/);
  e.target.classList.toggle('invalidTime', !m);
  if (m) e.target.value = m[1].padStart(2, '0') + ':' + m[2]; } });
document.querySelector('#insertButton').addEventListener('click', e => { e.preventDefault();
  body.insertAdjacentHTML('beforeend', rowHtml()); });
window.addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
const menu2 = document.querySelector('.verticalSubmenu');
document.querySelector('.toolbarButtonWithMenu').addEventListener('mouseenter', () => menu2.style.display = 'block');
document.querySelector('a.granskningbutton').addEventListener('click', e => { e.preventDefault();
  if (e.target.closest('a').dataset.verb === 'Klarmarkera') document.querySelector('#readyDialog').style.display = 'block'; });
document.querySelector('#readyYes').addEventListener('click', async () => {
  await fetch('/ready?datum=DATE', {method: 'POST', body: '1'}); location.reload(); });
document.querySelector('#ButtonSave').addEventListener('click', async () => {
  const v = (r, s) => { const c = r.querySelector(s); if (!c) return '';
    const i = c.querySelector('input.ui-autocomplete-input, input[type=text], textarea'); return i ? i.value : ''; };
  const rows = [...body.children].map(r => ({code: v(r, '.cell.Tidkod'), start: v(r, '.cell.FromKlockslag'),
    end: v(r, '.cell.TomKlockslag'), activity: v(r, '.cell.Kontering[data-dimensionsid="ACT"]'),
    project: v(r, '.cell.Kontering[data-dimensionsid="PROJ"]'), comment: v(r, '.cell.InternKommentar')}))
    .filter(r => r.code || r.start);
  await fetch('/save?datum=DATE', {method: 'POST', body: JSON.stringify(rows)});
  dirty = false; location.reload(); });
</script></body></html>"""


class State:
    def __init__(self):
        self.saved: dict[str, list[dict]] = {}
        self.logins = 0
        self.mfa = False          # ask for a one-time code after the password
        self.visma = False        # Visma Connect style: e-mail page first, then password page
        self.mfa_codes: list[str] = []
        self.needs_term = False   # the pickers' source gives nothing for an empty term
        self.schema_break = False  # on Spara, add the schedule's 12-13 lunch into a work row across it
        self.remembered = False    # the MFA "remember for 30 days" box was ticked
        self.quick_tab = True      # leaving a picker takes an exact name (no list needed)
        self.ready: set[str] = set()
        # the Periodinformation Saldon (name -> text as Flex shows it)
        self.saldo = {"Närvaro": "61,02", "Ingående Flextid": "26,58", "Flextid": "-18,98",
                      "Utgående Flextid": "7,60", "Ingående Komptid": "27,67", "Komptid": "",
                      "Utgående Komptid": "27,67"}


def make_handler(state: State):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body="", ctype="text/html", headers=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body.encode())

        def _authed(self):
            return "session=ok" in (self.headers.get("Cookie") or "")

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/login" and state.visma:
                return self._send(200, '<form method="post" action="/login/email"><label>E-postadress</label>'
                                       '<input type="email" name="Username" id="Username">'
                                       '<input type="checkbox" name="RememberUsername">'
                                       '<input type="submit" id="LoginButton" value="Nästa"></form>')
            if u.path == "/login/password":
                return self._send(200, '<form method="post" action="/login"><input type="hidden" name="user" '
                                       f'value="{html.escape(q.get("u", [""])[0])}"><label>Lösenord</label>'
                                       '<input type="password" name="pw"><button>Logga in</button></form>')
            if u.path == "/login":
                return self._send(200, '<form method="post" action="/login"><input name="user">'
                                       '<input type="password" name="pw"><button>Logga in</button></form>')
            if u.path == "/mfa" and "session=pending" in (self.headers.get("Cookie") or ""):
                return self._send(200, '<h1>Tvåstegsverifiering</h1><form method="post" action="/mfa">'
                                       '<label for="c">Engångskod</label>'
                                       '<input id="c" name="otp" autocomplete="one-time-code" inputmode="numeric">'
                                       '<label><input type="checkbox" name="remember" value="1"> '
                                       'Fråga inte igen på den här enheten i 30 dagar</label>'
                                       '<button>Verifiera</button></form>')
            if not self._authed():
                return self._send(302, headers={"Location": "/login"})
            if u.path == "/start":
                return self._send(200, "<h1>Start</h1>")
            if u.path == "/Tid/Dagredovisning":
                d = q.get("datum", ["2026-12-10"])[0]
                page = PAGE
                # dimension ids in markup/selectors; the JS keeps ACT/PROJ/ART as choice keys
                for key, dim in (("ACT", ACT_DIM), ("PROJ", PROJ_DIM), ("ART", ART_DIM)):
                    page = page.replace(f'data-dimensionsid="{key}"', f'data-dimensionsid="{dim}"')
                choices = {"tidkod": CHOICES["tidkod"], "ACT": CHOICES[ACT_DIM],
                           "PROJ": CHOICES[PROJ_DIM], "ART": CHOICES[ART_DIM]}
                page = (page.replace("ROWS", "").replace("CHOICES_JSON", json.dumps(choices))
                        .replace("SAVED", json.dumps(state.saved.get(d, [])))
                        .replace("STATUS", "Klarmarkerad" if d in state.ready else "Preliminär")
                        .replace("VERB", "Ta bort klarmarkering" if d in state.ready else "Klarmarkera")
                        .replace("PERIOD", "december 2026")
                        .replace("SALDO_LIST", "".join(
                            f'<tr class="row saldoname"><td class="name cell"><div class="valueWrapper">{html.escape(k)}'
                            f'</div></td><td class="value cell saldovalue textRight">{html.escape(v)}</td></tr>'
                            '<tr class="row saldoname separator"></tr>' for k, v in state.saldo.items()))
                        .replace("DATE", html.escape(d)).replace("EMP", EMP)
                        .replace("NEEDS_TERM", "true" if state.needs_term else "false")
                        .replace("QUICK_TAB", "true" if state.quick_tab else "false"))
                return self._send(200, page)
            self._send(404, "not found")

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n).decode()
            if u.path == "/login/email":
                user = parse_qs(data).get("Username", [""])[0]
                if user == "user@example.com":  # the field is type=email: it must look like one
                    return self._send(302, headers={"Location": "/login/password?u=user"})
                return self._send(302, headers={"Location": "/login"})
            if u.path == "/login":
                f = parse_qs(data)
                if f.get("user") == ["user"] and f.get("pw") == ["secret"]:
                    state.logins += 1
                    if state.mfa:
                        return self._send(302, headers={"Location": "/mfa",
                                                        "Set-Cookie": "session=pending; Path=/"})
                    return self._send(302, headers={"Location": "/start", "Set-Cookie": "session=ok; Path=/"})
                return self._send(302, headers={"Location": "/login"})
            if u.path == "/mfa":
                form = parse_qs(data)
                code = form.get("otp", [""])[0]
                state.mfa_codes.append(code)
                state.remembered = form.get("remember") == ["1"]
                if code == "123456":
                    return self._send(302, headers={"Location": "/start", "Set-Cookie": "session=ok; Path=/"})
                return self._send(302, headers={"Location": "/mfa"})
            if u.path == "/ready" and self._authed():
                state.ready.add(parse_qs(u.query)["datum"][0])
                return self._send(200, "{}", "application/json")
            if u.path == "/save" and self._authed():
                rows = json.loads(data)
                if state.schema_break:  # Flex puts the scheduled lunch into a work row across it
                    out = []
                    for r in rows:
                        if r["code"] == "Arbetstid" and r["start"] < "12:00" and r["end"] > "13:00":
                            out += [dict(r, end="12:00"), dict(code="Lunch/Rast", start="12:00", end="13:00",
                                    activity="", project="", comment=""), dict(r, start="13:00")]
                        else:
                            out.append(r)
                    rows = out
                state.saved[parse_qs(u.query)["datum"][0]] = rows
                return self._send(200, "{}", "application/json")
            self._send(404)

    return H


def serve() -> tuple[ThreadingHTTPServer, State, str]:
    state = State()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state, f"http://127.0.0.1:{srv.server_port}"
