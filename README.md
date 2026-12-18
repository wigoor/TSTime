# TSTime

Track your work day with buttons, then let TSTime type it into FlexHRM's
**Tid > Tidrapport (Dagvy)**. Flex has no API, so TSTime drives a real browser
window (Playwright + the Edge that comes with Windows).

## Install (Windows)

1. Install Python 3.10 or newer from python.org (tick **Add python.exe to PATH**).
2. Copy this folder to the PC and double-click **`setup.bat`** (only needed once).
3. Start the app with **`run.bat`**.
4. Open **Settings** and enter your Flex username and password. The password goes
   into Windows Credential Manager, not into a file.

Edge is used by default. To use Playwright's own Chromium instead, set Browser to
empty in Settings and run `.venv\Scripts\python -m playwright install chromium`.

## Install (Linux)

Run **`./run.sh`**. The first time, it creates `.venv` (with `uv` if you have it,
otherwise `python3 -m venv`), installs TSTime and downloads Playwright's Chromium.
After that it just starts the app. Edge isn't used on Linux, so leave Browser
empty in Settings. The password is stored in your keyring (GNOME Keyring or
KWallet).

## Themes

**Settings > Theme** switches between Dark, Light, Tenstar (Tenstar Simulation's colors, led by Tenstar Green) and your own themes. The app
changes as soon as you pick one; Cancel switches back.

To make your own, press **Edit themes…**, pick a theme to start from and press
**New copy…**. Then click any color (backgrounds, panels, buttons, borders, text,
the activity/lunch/project accents, each day-card state, …) to change it. TSTime
shows the result right away. Built-in themes can only be copied.

Your themes are saved as JSON files in the `themes` folder inside the data folder
(the **Folder** button opens it). To share a theme, send its file; put a file you
got in that folder and it shows up in the list. Colors a file leaves out come from
Dark.

## Fonts

Every font file in `tstime/fonts/` (`.ttf`, `.otf`, `.ttc`, `.otc`) is loaded at
startup, and its family shows up under **Settings > Font**. To add a font, drop
its files in that folder and restart TSTime.

## App icon

`tstime/icons/tstime.svg` is the icon: a stopwatch in Tenstar colors. On Linux,
`run.sh` keeps a launcher (`~/.local/share/applications/tstime.desktop`) that
gives the window its icon and puts TSTime in the app menu. For a Windows shortcut,
use `tstime/icons/tstime.ico`. After changing the SVG, rebuild the PNGs and the
.ico with `.venv/bin/python tools/make_icons.py tstime/icons`.

## Daily use

| You press | What happens |
|---|---|
| An **Activity** button, or one from **Other activity…** | The day starts (or the running activity ends) and a new segment starts with the selected project. |
| A **Project** button, or one from **Other project…** | Selects the project. While working, the activity continues under the new project from now. |
| **Lunch** | Starts a break. It's sent as `Lunch/Rast` with no activity or project. Press an activity to go back to work. |
| **End day** | Stops the running segment and locks the day. **Reopen day** unlocks it. |
| **+ Add entry** / double-click a row / **Del** | Add, edit or remove entries on any day that isn't locked. Right-click a row for more. Deleting today's newest entry continues the one before it, if that one ended less than 10 minutes ago (Settings). |
| **Drag** an entry to another place in the list | Moves it, e.g. a lunch you forgot to press. TSTime suggests times from where you dropped it and lets you change them; entries above the drop line are never touched. If there isn't room, you choose: **Move later entries** (everything after it keeps its length and starts later, until a gap, such as the slot the moved entry left, takes up the push) or **Shorten them** (they lose the overlapping time; the entry that ran before the moved one takes over the slot it left). |
| **Ctrl+Z** / **Ctrl+Y** (or Ctrl+Shift+Z) | Undo / redo the last change to your entries: tracking buttons, edits, deletes, moves, End/Reopen day. History lasts until you close TSTime. A send to Flex clears it, so a sent day can't be undone by accident. |
| A **gap** row (time between two entries) | Click it to stretch the entry before up to the next one, or move the next one back. |
| **Send day / Send week to Flex** | Fills every ended, unsent day into Flex. |

For the first 2 minutes after an entry starts (Settings), pressing another
activity, project or Lunch changes that entry instead of starting a new one, so
you can finish setting it up. The status line shows until when.

Back-to-back entries with the same activity and project are merged automatically.

Tracking buttons always act on **today**. Click a day card to view or edit
another day. If you forget to press End day, TSTime asks for the stop time the
next time it starts.

The "Other" pickers hold Flex's full activity and project lists. Click one (or
start typing on it) and type to search: every word must appear, in any order,
in the code or name. Enter picks the top match.
Each time TSTime connects to Flex, it reads Flex's current activity and project
lists and keeps them (`flex_activities`, `flex_projects` in `config.json`), so the
pickers match Flex; the log says what changed. If Flex can't be read, or a list
comes back less than half its old size, the old list is kept. Until the first
connection the lists come from `tstime/catalog.py`.

The activity buttons are set in Settings. The Project bar holds 2–6 projects
(Settings). A project picked from **Other project…** joins it; when the bar is
full, it takes the slot of the project you used longest ago.

### Day cards

Each card shows your balance against the target: `-8:00` before you start,
counting up to `+0:00` and beyond. ▶ marks the day with something running.
Hover for the hours worked and when you'll reach the target.

| Color | Meaning |
|---|---|
| Grey | nothing tracked |
| Light blue | in progress, under your target hours |
| Green | target reached, day still open |
| Yellow | day ended under the target |
| Dark green | day ended, target reached |
| Light red | more than 1 hour past the target (Settings): a hint to stop for today |
| Deep blue | sent to Flex |

## Sending to Flex

* Times are rounded to the nearest **minute** (Settings; Flex takes whole minutes).
  No time is dropped: back-to-back entries stay back-to-back, an entry too short for
  a row of its own (under a minute) adds its time to the next row, and one with a
  gap after it is sent as one minute. Neighbouring rows with the same activity and
  project are merged. The send dialog lists any entry that doesn't get its own row.
* A browser window opens. TSTime logs in with your saved username (e-mail) and
  password; Flex's Visma login asks for them on separate pages, then for an MFA
  code. With the browser visible, type whatever is missing there; the app waits.
  The login is remembered in TSTime's own browser profile.
* **Headless** (hidden browser): if Settings has no username or password, TSTime
  asks for them before it starts (and can save them). During the login it asks in
  a dialog for anything else Flex wants, such as the MFA code, with a picture of
  what the hidden browser shows. If Flex wants you to approve the sign-in on your
  phone, approve it and press OK with the field empty.
* If Flex shows no progress (no new page, no login step) for 60 seconds, TSTime
  gives up and tells you (`login_timeout_s` in `config.json`).
* For each day TSTime opens `/Tid/Dagredovisning?datum=…`, fills the rows
  (Tidkod, Fr.o.m., T.o.m., Aktivitet, Projekt, comment) and checks that Flex
  accepted each value. Then it **asks you** to look at the browser before it presses
  **Spara**. Once you trust it, tick *Press Spara without asking me first*.
* Optional (Settings, off by default): **Klarmarkera the day after saving** also
  presses Status > *Klarmarkera dag*, and checks that the status is no longer
  *Preliminär*. If that step fails, the rows stay saved and you're told.
* If Flex already has **different** rows on that day, TSTime stops and touches
  nothing. If it already has **exactly** your rows, the day is just marked as sent.

The Activity and Project names in Settings are typed into Flex's autocomplete,
so they must match Flex's names (case doesn't matter). If a name isn't found,
the log shows what Flex suggested.

## Getting data from Flex

If something was typed into Flex directly, **Get from Flex** (top right, next to
Settings) reads this day or this week from Flex and compares it with TSTime. Flex
is never changed. You get a summary per day before anything happens:

* not in TSTime yet: import it (it's then marked as sent)
* the same in both: mark it as sent, if it wasn't
* different: the differing rows are shown (red: TSTime only, green: Flex only), and
  you can replace TSTime's entries with Flex's
* marked as sent in TSTime but empty in Flex: mark it as not sent

**On first start** TSTime asks for your Flex login (e-mail and password; the
password goes to the system keyring), then offers to get **last week and this
week** from Flex this way (*Get them*, *Later* or *Don't ask again*). It keeps
offering at startup until a read has worked. To do it any
time from the command line, start TSTime with `--get-from-flex`
(`./run.sh --get-from-flex` or `run.bat --get-from-flex`).

Flex rows with other Tidkoder (Semester, Sjuk, …) are listed but not imported:
TSTime only tracks work and lunch. Ctrl+Z undoes what you applied.

## Saldo

**Saldo** (top right) shows your **Flextid** and **Komptid** as Flex's
*Periodinformation* has them: the balance now (Utgående), at the start of the month
and the change this month, plus how much each moved since the last reading on an
earlier day. *Refresh from Flex* reads them; TSTime also reads them whenever it sends
or gets a day of the current month, so they stay up to date without an extra login.
Hover over the button to see the last values. Flex isn't changed.

## Memory

TSTime itself uses about 60 MB. Sending to Flex runs in a separate helper process
(`tstime.flex_child`) with its own browser, which together take a few hundred MB
for as long as the send lasts. When the send ends, the helper and the browser exit,
and that memory is given back.

## Troubleshooting / sending me data

`probe.bat [YYYY-MM-DD]` opens Flex, lists the rows on that day and saves an HTML
dump and a screenshot under `%APPDATA%\TSTime\debug\`. Those files show what the
automation saw. They contain your name and employee id, so share them with care.

Files:
* `%APPDATA%\TSTime\tstime.log`: what the Flex automation did (the status bar shows the latest line)
* `%APPDATA%\TSTime\config.json`: settings (safe to edit while the app is closed)
* `%APPDATA%\TSTime\timelog.json`: your tracked time
* `%LOCALAPPDATA%\TSTime\browser\`: the browser profile holding the Flex login

## Development

```
python -m venv .venv && .venv\Scripts\pip install -e .[dev]
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m pytest
```

The tests drive `tests/mock_flex.py`, a small copy of the Tidrapport page built
from the real page's markup (same classes, ids and autocomplete behaviour).
