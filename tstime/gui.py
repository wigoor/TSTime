"""TSTime main window (PySide6)."""
from __future__ import annotations

import sys
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import (
    QByteArray, QEvent, QPoint, QSortFilterProxyModel, Qt, QThread, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QDesktopServices, QFont, QFontDatabase, QIcon, QKeySequence, QPainter, QPalette,
    QPen, QPixmap, QShortcut, QStandardItem, QStandardItemModel, QValidator,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QInputDialog,
    QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListView, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QSpinBox, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from .catalog import name_of
from .config import (
    FLEX_OUT, KOMP_OUT, SLOTS_MAX, SLOTS_MIN, Config, data_dir, fit_bar, get_password, log_path,
    record_saldo, remember_project, set_password, themes_dir, update_catalog,
)
from .theme import BUILTIN, DEFAULT, ROLES, T, blend, delete_theme, load_themes, readable_on, save_theme, set_current
from .store import FlexRow
from .store import (
    ACTIVE, DONE, EMPTY, LUNCH, OVER, REACHED, SHORT, SYNCED, WORK, Day, Entry, TimeStore,
    check_overlaps, compare_rows, snap_to_neighbours, drop_times, entries_from_flex, flex_rows, gap_before, left_out, fmt_balance, fmt_date, fmt_day, fmt_dur, fmt_t, parse_t,
    parse_typed,
    recent_weeks, week_days,
)

# day state -> theme role of the card (its text color is role + "_text")
STATE_ROLE = {EMPTY: "card_empty", ACTIVE: "card_active", REACHED: "card_reached",
              SHORT: "card_short", DONE: "card_done", OVER: "card_over", SYNCED: "card_synced"}
STATE_TIP = {EMPTY: "nothing tracked", ACTIVE: "under target", REACHED: "target reached",
             SHORT: "ended under target", DONE: "ended, target reached", OVER: "well past the target: time to stop",
             SYNCED: "sent to Flex"}
FONTS_DIR = Path(__file__).parent / "fonts"
ICONS_DIR = Path(__file__).parent / "icons"
FONT_FILES = ("*.ttf", "*.otf", "*.ttc", "*.otc")
# "System" plus every family found in FONTS_DIR; filled by load_fonts().
FONT_CHOICES = ["System"]
# Base point size per font, so each one looks about as large as the others.
# Fonts not listed here use DEFAULT_PT.
FONT_PT = {"System": 10, "Dosis": 11, "ToxiUI": 10}
DEFAULT_PT = 10
_ui = {"family": "Dosis", "system": ""}


def bring_to_front(win: QWidget) -> None:
    """Put the window in front so the user sees a question from a Flex job.

    Windows won't let a background program take focus (it only plays the sound), so
    briefly share input with the window that has focus (the Flex browser, usually),
    which makes Windows allow the switch. The taskbar button flashes in any case."""
    if win.isMinimized():
        win.showNormal()
    win.show()
    win.raise_()
    if sys.platform == "win32":
        try:
            import ctypes
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            hwnd = int(win.winId())
            fg = u32.GetForegroundWindow()
            if fg and fg != hwnd:
                fg_thread = u32.GetWindowThreadProcessId(fg, None)
                me = k32.GetCurrentThreadId()
                attached = fg_thread != me and u32.AttachThreadInput(me, fg_thread, True)
                try:
                    u32.BringWindowToTop(hwnd)
                    u32.SetForegroundWindow(hwnd)
                finally:
                    if attached:
                        u32.AttachThreadInput(me, fg_thread, False)
        except Exception:
            pass
    win.activateWindow()
    QApplication.alert(win, 0)


def ui_font(delta: int = 0, weight: QFont.Weight | None = None) -> QFont:
    """A font in the chosen UI family, `delta` points above the base size."""
    fam = _ui["family"]
    f = QFont(_ui["system"] if fam == "System" else fam, FONT_PT.get(fam, DEFAULT_PT) + delta)
    if weight is not None:
        f.setWeight(weight)
    elif fam == "Dosis":
        f.setWeight(QFont.Medium)  # Dosis Regular is thin
    return f


def apply_font(app: QApplication, family: str) -> None:
    """Switch the whole UI to `family`.

    Done with an application style sheet: widgets that have their own style sheet
    ignore QApplication.setFont, but they all follow the app sheet.
    """
    if not _ui["system"]:
        _ui["system"] = QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()
    fam = family if family in FONT_CHOICES else "Dosis" if "Dosis" in FONT_CHOICES else "System"
    _ui["family"] = fam
    face = _ui["system"] if fam == "System" else fam
    pt = FONT_PT.get(fam, DEFAULT_PT)
    weight = "500" if fam == "Dosis" else "normal"
    app.setFont(ui_font())
    app.setStyleSheet(
        f'* {{ font-family: "{face}"; font-size: {pt}pt; font-weight: {weight}; }}'
        f"QLabel#cardName {{ font-weight: bold; }}"
        f"QLabel#cardBalance {{ font-size: {pt + 8}pt; font-weight: bold; }}"
        f"QLabel#weekLabel {{ font-size: {pt + 2}pt; font-weight: bold; }}"
        f"QLabel#caption {{ font-weight: bold; color: {T['text_dim']}; }}"
        f"QHeaderView::section {{ font-weight: bold; }}")


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def btn_css(accent: str) -> str:
    return (f"QPushButton {{ padding: 6px 12px; border-radius: 5px; background: {T['button']};"
            f" color: {T['text']}; border: 1px solid {T['border']}; font-weight: 600; }}"
            f"QPushButton:hover {{ border-color: {T['border_hover']}; }}"
            f"QPushButton:checked {{ background: {accent}; color: {T['on_accent']}; border-color: {accent}; }}"
            f"QPushButton:disabled {{ color: {T['text_faint']}; }}")


def pick_css(accent: str | None) -> str:
    border = accent or T["border"]
    return (f"QPushButton {{ padding: 6px 10px; border-radius: 5px; border: 1px solid {border};"
            f" background: {blend(T['button'], accent, 0.18) if accent else T['button']};"
            f" color: {T['text'] if accent else T['text_dim']}; font-weight: 600; text-align: left; }}"
            + ("" if accent else f"QPushButton:hover {{ border-color: {T['border_hover']}; }}")
            + f"QPushButton:disabled {{ color: {T['text_faint']}; }}")


# ---- small dialogs ------------------------------------------------------------

def ask_time(parent, title: str, text: str, default: time) -> time | None:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    lay = QVBoxLayout(dlg)
    lay.addWidget(QLabel(text))
    te = TimeBox(default)
    lay.addWidget(te)
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    if dlg.exec() != QDialog.Accepted:
        return None
    return te.time()


class TimeBox(QAbstractSpinBox):
    """An HH:MM field you can type into freely: '930' becomes 09:30, '14' 14:00.
    Left empty (or not a time), it goes back to what it was. The arrows and the
    Up/Down keys step the hours or the minutes, whichever the cursor is in."""

    def __init__(self, t: time, parent=None):
        super().__init__(parent)
        self._t = t.replace(second=0, microsecond=0)
        self.setCorrectionMode(QAbstractSpinBox.CorrectToPreviousValue)
        self.lineEdit().setText(fmt_t(self._t))
        self.editingFinished.connect(self._commit)

    def time(self) -> time:
        """The typed time if the text is one, else the last good one."""
        return parse_typed(self.lineEdit().text()) or self._t

    def setTime(self, t: time) -> None:
        self._t = t.replace(second=0, microsecond=0)
        self.lineEdit().setText(fmt_t(self._t))

    def _commit(self) -> None:
        self.setTime(self.time())

    def validate(self, text: str, pos: int):
        if parse_typed(text) is not None:
            return QValidator.Acceptable, text, pos
        # on the way to a time: empty, digits, one separator
        partial = text.replace(" ", "")
        ok = len(partial) <= 5 and all(c.isdigit() or c in ".,;:" for c in partial) \
            and sum(c in ".,;:" for c in partial) <= 1
        return (QValidator.Intermediate if ok else QValidator.Invalid), text, pos

    def fixup(self, text: str) -> str:
        return fmt_t(self.time())

    def stepEnabled(self):
        return QAbstractSpinBox.StepUpEnabled | QAbstractSpinBox.StepDownEnabled

    def stepBy(self, steps: int) -> None:
        text = self.lineEdit().text()
        cur = self.time()
        sep = next((i for i, c in enumerate(text) if not c.isdigit()), None)
        on_hours = self.lineEdit().cursorPosition() <= (sep if sep is not None else 2)
        mins = cur.hour * 60 + cur.minute + steps * (60 if on_hours else 1)
        mins = max(0, min(23 * 60 + 59, mins))
        self.setTime(time(mins // 60, mins % 60))
        # keep the cursor in the part being stepped
        self.lineEdit().setCursorPosition(1 if on_hours else 4)


class _WordFilter(QSortFilterProxyModel):
    """Keeps the rows whose text contains every typed word, in any order."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.words: list[str] = []

    def set_text(self, text: str) -> None:
        self.words = text.lower().split()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent) -> bool:
        text = (self.sourceModel().index(row, 0, parent).data() or "").lower()
        return all(w in text for w in self.words)


class PickPopup(QFrame):
    """Search box over a PickButton's list. Typing filters; Enter or a click picks."""

    def __init__(self, owner: "PickButton"):
        super().__init__(owner, Qt.Popup)
        self.owner = owner
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setObjectName("pickPopup")
        self.setStyleSheet(f"#pickPopup {{ background: {T['panel']}; border: 1px solid {T['border']};"
                           " border-radius: 6px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(5)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Type to search…")
        self.search.setClearButtonEnabled(True)
        self.proxy = _WordFilter(self)
        self.proxy.setSourceModel(owner.model)
        self.list = QListView()
        self.list.setModel(self.proxy)
        self.list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.list.setUniformItemSizes(True)
        self.list.setFocusPolicy(Qt.NoFocus)  # keep typing in the search box
        self.empty = QLabel("No match. Press Enter to use the text as typed.")
        self.empty.setStyleSheet(f"color: {T['text_faint']};")
        self.empty.hide()
        lay.addWidget(self.search)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.empty)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._pick_current)
        self.search.installEventFilter(self)
        self.list.clicked.connect(self._pick)
        self._filter("")

    def _filter(self, text: str) -> None:
        self.proxy.set_text(text)
        has = self.proxy.rowCount() > 0
        self.empty.setVisible(not has and bool(text.strip()))
        if has:
            self.list.setCurrentIndex(self.proxy.index(0, 0))

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.search and ev.type() == QEvent.KeyPress and ev.key() in (
                Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
            QApplication.sendEvent(self.list, ev)  # arrows move through the list
            return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(ev)

    def _pick_current(self) -> None:
        idx = self.list.currentIndex()
        if idx.isValid() and self.proxy.rowCount():
            self._pick(idx)
            return
        text = self.search.text().strip()
        if text:  # free text: sent to Flex as typed
            self.close()
            self.owner.picked.emit(text)

    def _pick(self, idx) -> None:
        name = idx.data(Qt.UserRole)
        self.close()
        self.owner.picked.emit(name)


class PickButton(QPushButton):
    """"Other …" picker over Flex titles ('57 - DevOps'). Click it (or start typing
    on it) to search. Emits the chosen name ('DevOps'), '' for the none item, or
    free text as typed."""
    picked = Signal(str)

    def __init__(self, titles: list[str], placeholder: str, none_label: str | None = None):
        super().__init__()
        self.placeholder, self.none_label = placeholder, none_label
        self.model = QStandardItemModel(self)
        if none_label:
            self._add(none_label, "")
        for t in titles:
            self._add(t, name_of(t))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click and type to search")
        self.clicked.connect(self.open_popup)
        self.show_value(None)

    def _add(self, text: str, name: str) -> None:
        item = QStandardItem(text)
        item.setData(name, Qt.UserRole)
        self.model.appendRow(item)

    def open_popup(self) -> PickPopup:
        pop = PickPopup(self)
        w, h = max(self.width(), 380), 340
        area = self.screen().availableGeometry()
        pos = self.mapToGlobal(QPoint(0, self.height() + 2))
        if pos.y() + h > area.bottom():
            pos.setY(self.mapToGlobal(QPoint(0, 0)).y() - h - 2)
        pos.setX(max(area.left(), min(pos.x(), area.right() - w)))
        pop.setGeometry(pos.x(), pos.y(), w, h)
        pop.show()
        pop.search.setFocus()
        return pop

    def keyPressEvent(self, ev) -> None:
        if ev.text().strip() and not ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            self.open_popup().search.setText(ev.text())
        else:
            super().keyPressEvent(ev)

    def show_value(self, name: str | None) -> None:
        """Show `name` as the current choice, or the placeholder (None)."""
        if name is None:
            text = self.placeholder
        elif name == "" and self.none_label:
            text = self.none_label
        else:
            text = name
        self.setText(f"{text}  ▾")


class EntryTable(QTableWidget):
    """The day's entries. Rows can be dragged to another place: `moved` gets the
    dragged row and the row it was dropped before (rowCount() = at the end)."""
    moved = Signal(int, int)

    def __init__(self, rows: int, cols: int):
        super().__init__(rows, cols)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDropIndicatorShown(False)  # drawn below, as a line between rows
        self._drag_row = -1
        self._drop_y: int | None = None

    def startDrag(self, actions) -> None:
        self._drag_row = self.currentRow()
        super().startDrag(actions)
        self._drag_row = -1

    def _target(self, y: int) -> int:
        row = self.rowAt(y)
        if row < 0:
            return self.rowCount() if y > 0 else 0
        rect = self.visualRect(self.model().index(row, 0))
        return row + 1 if y > rect.center().y() else row

    def _line_y(self, target: int) -> int:
        if self.rowCount() == 0:
            return 0
        if target >= self.rowCount():
            return self.visualRect(self.model().index(self.rowCount() - 1, 0)).bottom()
        return self.visualRect(self.model().index(target, 0)).top()

    def dragEnterEvent(self, ev) -> None:
        if ev.source() is self and self._drag_row >= 0:
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragMoveEvent(self, ev) -> None:
        if ev.source() is not self or self._drag_row < 0:
            ev.ignore()
            return
        ev.acceptProposedAction()
        target = self._target(ev.position().toPoint().y())
        # dropping right above or below itself changes nothing: no line
        self._drop_y = None if target in (self._drag_row, self._drag_row + 1) else self._line_y(target)
        self.viewport().update()

    def dragLeaveEvent(self, ev) -> None:
        self._drop_y = None
        self.viewport().update()

    def dropEvent(self, ev) -> None:
        self._drop_y = None
        self.viewport().update()
        if ev.source() is not self or self._drag_row < 0:
            ev.ignore()
            return
        # Copy, not Move: a Move would make Qt clear the dragged cells itself.
        ev.setDropAction(Qt.CopyAction)
        ev.accept()
        src, target = self._drag_row, self._target(ev.position().toPoint().y())
        if target not in (src, src + 1):
            QTimer.singleShot(0, lambda: self.moved.emit(src, target))

    def paintEvent(self, ev) -> None:
        super().paintEvent(ev)
        if self._drop_y is not None:
            p = QPainter(self.viewport())
            p.setPen(QPen(QColor(T["project"]), 2))
            y = max(1, self._drop_y)
            p.drawLine(0, y, self.viewport().width(), y)
            p.end()


class KeepColorDelegate(QStyledItemDelegate):
    """Selected rows keep their text color instead of turning white."""

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        fg = index.data(Qt.ForegroundRole)
        option.palette.setBrush(QPalette.HighlightedText,
                                QBrush(fg) if fg is not None else option.palette.brush(QPalette.Text))


class EntryDialog(QDialog):
    """Add or edit an entry. `activities`/`projects` are Flex titles ('57 - DevOps')
    or plain names; the pickers search them and keep the name."""

    def __init__(self, parent, entry: Entry, activities: list[str], projects: list[str],
                 can_run: bool, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        e = self.orig = entry
        form = QFormLayout(self)
        self.kind = QComboBox()
        self.kind.addItems(["Work", "Lunch"])
        self.kind.setCurrentIndex(1 if e.kind == LUNCH else 0)
        self.act_name, self.proj_name = e.activity, e.project
        self.activity = PickButton(activities, "Choose activity…")
        self.activity.picked.connect(self._act_picked)
        self.activity.show_value(e.activity or None)
        self.activity.setStyleSheet(pick_css(None))
        self.project = PickButton(projects, "Choose project…", none_label="(no project)")
        self.project.picked.connect(self._proj_picked)
        self.project.show_value(e.project)
        self.project.setStyleSheet(pick_css(None))
        self.start = TimeBox(parse_t(e.start))
        self.end = TimeBox(parse_t(e.end) if e.end else now().time())
        self.running = QCheckBox("Still running")
        self.running.setEnabled(can_run)
        self.running.setChecked(e.end is None)
        self.running.toggled.connect(lambda on: self.end.setEnabled(not on))
        self.end.setEnabled(e.end is not None)
        self.comment = QLineEdit(e.comment)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        form.addRow("Type", self.kind)
        form.addRow("Activity", self.activity)
        form.addRow("Project", self.project)
        form.addRow("Start", self.start)
        end_row = QHBoxLayout()
        end_row.addWidget(self.end)
        end_row.addWidget(self.running)
        form.addRow("End", end_row)
        form.addRow("Comment", self.comment)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self._kind_changed()
        self.result_entry: Entry | None = None

    def _act_picked(self, name: str) -> None:
        if name:
            self.act_name = name
            self.activity.show_value(name)

    def _proj_picked(self, name: str) -> None:
        self.proj_name = name
        self.project.show_value(name)

    def _kind_changed(self) -> None:
        work = self.kind.currentIndex() == 0
        self.activity.setEnabled(work)
        self.project.setEnabled(work)

    def _time(self, edit: TimeBox, orig: str | None) -> str:
        """The edited time as 'HH:MM:SS'. Left on the same minute, it keeps the
        seconds it was tracked with."""
        hm = fmt_t(edit.time())
        return orig if orig and fmt_t(orig) == hm else f"{hm}:00"

    def _ok(self) -> None:
        start = self._time(self.start, self.orig.start)
        end = None
        if not self.running.isChecked():
            end = self._time(self.end, self.orig.end)
            if parse_t(end) <= parse_t(start):
                QMessageBox.warning(self, "TSTime", "End must be after start.")
                return
        work = self.kind.currentIndex() == 0
        self.result_entry = Entry(
            kind=WORK if work else LUNCH, start=start, end=end,
            activity=self.act_name.strip() if work else "",
            project=self.proj_name.strip() if work else "",
            comment=self.comment.text().strip())
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, parent, cfg: Config, preview=None):
        super().__init__(parent)
        self.cfg = cfg
        self.preview = preview or (lambda colors: None)
        f = cfg.flex
        self.setWindowTitle("Settings")
        self.setMinimumWidth(480)
        form = QFormLayout(self)
        self.target = QDoubleSpinBox()
        self.target.setRange(0, 24)
        self.target.setSingleStep(0.25)
        self.target.setValue(cfg["target_hours"])
        self.over = QDoubleSpinBox()
        self.over.setRange(0, 12)
        self.over.setSingleStep(0.25)
        self.over.setValue(cfg.get("overwork_hours", 1.0))
        self.over.setSuffix(" h")
        self.over.setSpecialValueText("never")
        self.over.setToolTip("A day this far past the target turns light red: a hint to stop for today.")
        self.round = QSpinBox()
        self.round.setRange(1, 60)
        self.round.setToolTip("Times sent to Flex are rounded to the nearest this many minutes. "
                              "No time is dropped: an entry too short for its own row adds its time "
                              "to the next one.")
        self.round.setValue(cfg["round_minutes"])
        self.round.setSuffix(" min")
        self.font_box = QComboBox()
        for fam in FONT_CHOICES:
            self.font_box.addItem(fam)
            # show each choice in its own font
            self.font_box.setItemData(self.font_box.count() - 1,
                                      QFont(_ui["system"] if fam == "System" else fam, 11), Qt.FontRole)
        self.font_box.setCurrentText(_ui["family"])  # the font in use, even if the saved one is gone
        self.theme_box = QComboBox()
        self.themes: dict[str, dict[str, str]] = {}
        self._fill_themes(cfg.get("theme", DEFAULT))
        self.theme_box.currentTextChanged.connect(self._theme_picked)
        edit_themes = QPushButton("Edit themes…")
        edit_themes.clicked.connect(self._edit_themes)
        theme_row = QHBoxLayout()
        theme_row.addWidget(self.theme_box, 1)
        theme_row.addWidget(edit_themes)
        self.activities = QLineEdit(", ".join(cfg["activities"]))
        self.projects = QLineEdit(", ".join(cfg["projects"]))
        self.slots = QSpinBox()
        self.slots.setRange(SLOTS_MIN, SLOTS_MAX)
        self.slots.setValue(project_slots(cfg))
        self.slots.setSuffix(" projects")
        self.adjust = QSpinBox()
        self.adjust.setRange(0, 15)
        self.adjust.setValue(cfg["adjust_minutes"])
        self.adjust.setSuffix(" min")
        self.adjust.setToolTip("Pressing another activity or project this soon after starting an entry "
                               "changes that entry instead of starting a new one.")
        self.resume = QSpinBox()
        self.resume.setRange(0, 60)
        self.resume.setValue(cfg["resume_minutes"])
        self.resume.setSuffix(" min")
        self.resume.setToolTip("Deleting today's newest entry continues the entry before it, "
                               "if that one ended less than this long ago. 0 = never.")
        self.username = QLineEdit(f["username"])
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("saved" if get_password(f["username"]) else "not saved")
        self.channel = QComboBox()
        self.channel.setEditable(True)
        self.channel.addItems(["msedge", "chrome", ""])
        self.channel.setCurrentText(f["browser_channel"])
        self.headless = QCheckBox("Hide the browser window (headless)")
        self.headless.setChecked(f["headless"])
        self.auto_save = QCheckBox("Press Spara without asking me first")
        self.auto_save.setChecked(f["auto_save"])
        self.mark_ready = QCheckBox("Klarmarkera the day after saving")
        self.mark_ready.setChecked(f.get("mark_ready", False))
        self.mark_ready.setToolTip("Also press Status > 'Klarmarkera dag' in Flex, so the day "
                                   "is no longer Preliminär.")
        self.work_code = QLineEdit(f["work_code"])
        self.lunch_code = QLineEdit(f["lunch_code"])
        form.addRow("Theme", theme_row)
        form.addRow("Font", self.font_box)
        form.addRow("Target hours / day", self.target)
        form.addRow("Warn when over target by", self.over)
        form.addRow("Round times sent to Flex to", self.round)
        form.addRow("Activity buttons", self.activities)
        form.addRow("Project buttons", self.projects)
        form.addRow("Project bar holds", self.slots)
        note = QLabel("<small>Comma separated names, as in Flex. Everything else is in the 'Other' "
                      "pickers. A project picked there joins the Project bar; when the bar is full it "
                      "replaces the project you used longest ago.</small>")
        note.setWordWrap(True)
        form.addRow(note)
        form.addRow("Adjust a new entry for", self.adjust)
        form.addRow("Continue after a delete within", self.resume)
        form.addRow(QLabel("<b>FlexHRM</b>"))
        form.addRow("Username", self.username)
        form.addRow("Password", self.password)
        form.addRow("Browser", self.channel)
        form.addRow("", self.headless)
        form.addRow("", self.auto_save)
        form.addRow("", self.mark_ready)
        form.addRow("Tidkod for work", self.work_code)
        form.addRow("Tidkod for lunch", self.lunch_code)
        form.addRow(QLabel(f"<small>Data folder: {data_dir()}</small>"))
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _fill_themes(self, select: str) -> None:
        self.themes = load_themes(themes_dir())
        self.theme_box.blockSignals(True)
        self.theme_box.clear()
        self.theme_box.addItems(list(self.themes))
        self.theme_box.setCurrentText(select if select in self.themes else DEFAULT)
        self.theme_box.blockSignals(False)

    def _theme_picked(self, name: str) -> None:
        if name in self.themes:
            self.preview(self.themes[name])

    def _edit_themes(self) -> None:
        dlg = ThemeDialog(self, self.theme_box.currentText(), self.preview)
        chosen = dlg.chosen if dlg.exec() == QDialog.Accepted else self.theme_box.currentText()
        self._fill_themes(chosen)
        self.preview(self.themes[self.theme_box.currentText()])

    def reject(self) -> None:
        # undo the preview: back to the saved theme
        self.preview(load_themes(themes_dir()).get(self.cfg.get("theme", DEFAULT), BUILTIN[DEFAULT]))
        super().reject()

    def _save(self) -> None:
        split = lambda s: [x.strip() for x in s.split(",") if x.strip()]
        c, f = self.cfg, self.cfg.flex
        c["font"] = self.font_box.currentText()
        c["theme"] = self.theme_box.currentText()
        c["target_hours"] = self.target.value()
        c["overwork_hours"] = self.over.value()
        c["round_minutes"] = self.round.value()
        c["activities"] = split(self.activities.text())
        c["project_slots"] = self.slots.value()
        c["projects"] = fit_bar(split(self.projects.text()), c.get("recent_projects", []), c["project_slots"])
        c["adjust_minutes"] = self.adjust.value()
        c["resume_minutes"] = self.resume.value()
        f["username"] = self.username.text().strip()
        f["browser_channel"] = self.channel.currentText().strip()
        f["headless"] = self.headless.isChecked()
        f["auto_save"] = self.auto_save.isChecked()
        f["mark_ready"] = self.mark_ready.isChecked()
        f["work_code"] = self.work_code.text().strip() or "Arbetstid"
        f["lunch_code"] = self.lunch_code.text().strip() or "Lunch/Rast"
        if self.password.text():
            if not f["username"]:
                QMessageBox.warning(self, "TSTime", "Enter a username to save the password with.")
                return
            try:
                set_password(f["username"], self.password.text())
            except Exception as e:
                QMessageBox.warning(self, "TSTime", f"Could not store the password: {e}")
                return
        c.save()
        self.accept()


# ---- theme editor ---------------------------------------------------------------

class ColorButton(QPushButton):
    """A swatch showing its color; click it to pick another. Emits every change."""
    changed = Signal(str)

    def __init__(self, label: str):
        super().__init__()
        self.label = label
        self.color = "#000000"
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(110)
        self.clicked.connect(self._pick)

    def set_color(self, color: str) -> None:
        self.color = color
        self.setText(color)
        self.setStyleSheet(f"QPushButton {{ background: {color}; color: {readable_on(color)};"
                           f" border: 1px solid {T['border']}; border-radius: 4px; padding: 3px 10px; }}"
                           "QPushButton:disabled { border-style: dashed; }")

    def _emit(self, color: str) -> None:
        if color != self.color:
            self.set_color(color)
            self.changed.emit(color)

    def _pick(self) -> None:
        before = self.color
        dlg = QColorDialog(QColor(before), self)
        dlg.setWindowTitle(self.label)
        dlg.currentColorChanged.connect(lambda c: self._emit(c.name()))  # live preview
        if dlg.exec() == QDialog.Accepted:
            self._emit(dlg.selectedColor().name())
        else:
            self._emit(before)


class ThemeDialog(QDialog):
    """Pick a theme, copy it into a new one, and change its colors. The app shows
    the theme being edited as you go. Built-in themes can only be copied."""

    def __init__(self, parent, start: str, preview):
        super().__init__(parent)
        self.setWindowTitle("Themes")
        self.setMinimumSize(460, 560)
        self.preview = preview
        self.folder = themes_dir()
        self.themes = load_themes(self.folder)
        self.dirty: set[str] = set()     # themes to write
        self.removed: set[str] = set()   # theme files to delete
        self.chosen = start if start in self.themes else DEFAULT

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.pick = QComboBox()
        self.pick.addItems(list(self.themes))
        new_btn = QPushButton("New copy…")
        self.rename_btn = QPushButton("Rename…")
        self.delete_btn = QPushButton("Delete")
        folder_btn = QPushButton("Folder")
        folder_btn.setToolTip(f"Open the themes folder: {self.folder}\n"
                              "Theme files (.json) put there show up here.")
        new_btn.clicked.connect(self._new)
        self.rename_btn.clicked.connect(self._rename)
        self.delete_btn.clicked.connect(self._delete)
        folder_btn.clicked.connect(self._open_folder)
        top.addWidget(self.pick, 1)
        for b in (new_btn, self.rename_btn, self.delete_btn, folder_btn):
            top.addWidget(b)
        lay.addLayout(top)
        self.note = QLabel()
        self.note.setWordWrap(True)
        lay.addWidget(self.note)

        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setColumnStretch(0, 1)
        self.buttons: dict[str, ColorButton] = {}
        row, group = 0, None
        for role, label, grp in ROLES:
            if grp != group:
                group = grp
                head = QLabel(f"<b>{grp}</b>")
                head.setContentsMargins(0, 8 if row else 0, 0, 2)
                grid.addWidget(head, row, 0, 1, 2)
                row += 1
            b = ColorButton(label)
            b.changed.connect(lambda c, r=role: self._changed(r, c))
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(b, row, 1)
            self.buttons[role] = b
            row += 1
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.pick.currentTextChanged.connect(self._show)
        self.pick.setCurrentText(self.chosen)
        self._show(self.chosen)

    def _name(self) -> str:
        return self.pick.currentText()

    def _show(self, name: str) -> None:
        if name not in self.themes:
            return
        builtin = name in BUILTIN
        for role, b in self.buttons.items():
            b.set_color(self.themes[name][role])
            b.setEnabled(not builtin)
        self.rename_btn.setEnabled(not builtin)
        self.delete_btn.setEnabled(not builtin)
        self.note.setText("<small>Built-in themes can't be changed. Press <b>New copy…</b> to make "
                          "your own from this one.</small>" if builtin else
                          "<small>Click a color to change it. TSTime shows the result right away.</small>")
        self.preview(self.themes[name])

    def _changed(self, role: str, color: str) -> None:
        name = self._name()
        if name in BUILTIN:
            return
        self.themes[name][role] = color
        self.dirty.add(name)
        self.preview(self.themes[name])

    def _ask_name(self, title: str, text: str, current: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, text, text=current)
        name = name.strip()
        if not ok or not name or name == current:
            return None
        if name.lower() in (n.lower() for n in self.themes):
            QMessageBox.warning(self, "TSTime", f"There already is a theme called '{name}'.")
            return None
        return name

    def _new(self) -> None:
        base = self._name()
        name = self._ask_name("New theme", f"Name of the new theme (a copy of {base}):")
        if name:
            self.themes[name] = dict(self.themes[base])
            self.dirty.add(name)
            self.removed.discard(name)
            self.pick.addItem(name)
            self.pick.setCurrentText(name)

    def _rename(self) -> None:
        old = self._name()
        if old in BUILTIN:
            return
        name = self._ask_name("Rename theme", "New name:", old)
        if name:
            self.themes[name] = self.themes.pop(old)
            self.removed.add(old)
            self.dirty.discard(old)
            self.dirty.add(name)
            self.pick.setItemText(self.pick.currentIndex(), name)

    def _delete(self) -> None:
        name = self._name()
        if name in BUILTIN or QMessageBox.question(
                self, "TSTime", f"Delete the theme '{name}'?") != QMessageBox.Yes:
            return
        del self.themes[name]
        self.removed.add(name)
        self.dirty.discard(name)
        self.pick.removeItem(self.pick.currentIndex())
        self.pick.setCurrentText(DEFAULT)

    def _open_folder(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def _save(self) -> None:
        try:
            for name in self.removed:
                delete_theme(self.folder, name)
            for name in self.dirty:
                save_theme(self.folder, name, self.themes[name])
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "TSTime", f"Could not save the themes: {e}")
            return
        self.chosen = self._name()
        self.accept()


# ---- send to Flex ---------------------------------------------------------------

class SendDialog(QDialog):
    """What will be filled into Flex, day by day, with each day's totals."""

    COLS = ["Day / time", "Hours", "± Target", "Tidkod", "Activity", "Project", "Comment"]
    HOURS, BAL = 1, 2

    def __init__(self, parent, plan, skipped: list[str], short: dict, cfg: Config):
        super().__init__(parent)
        f = cfg.flex
        self.setWindowTitle("Send to Flex")
        self.resize(860, 700)
        lay = QVBoxLayout(self)
        rnd = cfg["round_minutes"]
        head = QLabel(f"<b>Fill {len(plan)} day(s) into FlexHRM?</b><br>"
                      + ("You'll check each day before it is saved." if not f["auto_save"]
                         else "Each day is saved (Spara) without asking.")
                      + (" Each saved day is also marked ready (Klarmarkera)." if f.get("mark_ready") else "")
                      + (f"<br>Times are rounded to the nearest {rnd} minutes (Settings)." if rnd > 1 else ""))
        head.setWordWrap(True)
        lay.addWidget(head)

        target, over = cfg["target_hours"] * 3600, cfg.get("overwork_hours", 1.0) * 3600
        lunch_code = f["lunch_code"]
        tree = QTreeWidget()
        tree.setColumnCount(len(self.COLS))
        tree.setHeaderLabels(self.COLS)
        for c in (self.HOURS, self.BAL):  # numbers and their headers on the same side
            tree.headerItem().setTextAlignment(c, Qt.AlignRight | Qt.AlignVCenter)
        tree.setRootIsDecorated(False)
        tree.setIndentation(14)
        tree.setUniformRowHeights(True)
        tree.setSelectionMode(QAbstractItemView.NoSelection)
        tree.setFocusPolicy(Qt.NoFocus)
        tree.header().setStretchLastSection(True)
        tree.setStyleSheet("QTreeView::item { padding: 1px 8px; } QHeaderView::section { padding: 2px 8px; }")
        bold = ui_font(0, QFont.Bold)
        day_bg = QColor(blend(T["base"], T["text"], 0.07))
        right = Qt.AlignRight | Qt.AlignVCenter
        week_work = 0.0
        for d, rows in plan:
            work = sum(r.hours for r in rows if r.code != lunch_code) * 3600
            week_work += work
            bal = work - target
            day_item = QTreeWidgetItem(tree, [fmt_day(d, True), f"{work / 3600:.2f}", fmt_balance(bal)])
            for c in range(len(self.COLS)):
                day_item.setBackground(c, day_bg)
                day_item.setFont(c, bold)
            day_item.setTextAlignment(self.HOURS, right)
            day_item.setTextAlignment(self.BAL, right)
            # like the day cards: overworked light red, target reached green, under it plain
            color = T["card_over"] if over > 0 and bal > over else T["activity"] if bal >= -30 else T["text"]
            day_item.setForeground(self.BAL, QColor(color))
            day_item.setToolTip(self.BAL, f"{fmt_balance(bal)} against the {fmt_dur(target)} target")
            for r in rows:
                it = QTreeWidgetItem(day_item, [f"{r.start}–{r.end}", f"{r.hours:.2f}", "", r.code,
                                                r.activity, r.project, r.comment])
                it.setTextAlignment(self.HOURS, right)
                if r.code == lunch_code:
                    for c in range(len(self.COLS)):
                        it.setForeground(c, QColor(T["lunch"]))
            for e in short.get(d, []):
                it = QTreeWidgetItem(day_item, [f"No row of its own (its time goes to the next row): "
                                                f"{e.label()} {fmt_t(e.start)}–{fmt_t(e.end)}"])
                it.setFirstColumnSpanned(True)
                it.setForeground(0, QColor(T["text_faint"]))
        tree.expandAll()
        for c in range(len(self.COLS)):
            tree.resizeColumnToContents(c)
            tree.setColumnWidth(c, tree.columnWidth(c) + 18)
        lay.addWidget(tree, 1)

        week_target = target * len(plan)
        foot = (f"<b>Total: {week_work / 3600:.2f} h of {week_target / 3600:g} h"
                f"  ({fmt_balance(week_work - week_target)})</b>")
        if skipped:
            foot += "<br><span style='color:%s'>Not sent: %s</span>" % (
                T["text_dim"], "; ".join(s.replace("&", "&amp;").replace("<", "&lt;") for s in skipped))
        footer = QLabel(foot)
        footer.setWordWrap(True)
        lay.addWidget(footer)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Send")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


# ---- get from Flex ----------------------------------------------------------------

class ImportDialog(QDialog):
    """What Flex has on each day compared with TSTime, and what to do about it.
    `actions` (after OK): ("import", day, entries) / ("sent", day) / ("unsent", day)."""

    def __init__(self, parent, store: TimeStore, days: list[date], fetched: dict, failed: dict, cfg: Config):
        super().__init__(parent)
        f = cfg.flex
        work, lunch = f["work_code"], f["lunch_code"]
        self.setWindowTitle("Get from Flex")
        self.resize(760, 620)
        self.actions: list[tuple] = []
        self._choices: list[tuple[QCheckBox, tuple]] = []
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>What Flex has, compared with TSTime.</b> Nothing in Flex is changed. "
                             "Ctrl+Z undoes what you apply here."))
        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setSpacing(4)
        esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;")
        fmt = lambda r: esc(" | ".join(x for x in (r.code, f"{r.start}–{r.end}", r.activity, r.project) if x))
        for d in days:
            day = store.day(d)
            head = QLabel(f"<b>{fmt_day(d, True)}</b>")
            head.setContentsMargins(0, 8, 0, 0)
            col.addWidget(head)
            lines, choice = [], None
            if d.isoformat() in failed:
                lines.append(f"Couldn't read it: {esc(failed[d.isoformat()])}")
            else:
                rows = [FlexRow(**r) for r in fetched.get(d.isoformat(), [])]
                entries, other = entries_from_flex(rows, work, lunch)
                tracked = [r for r in rows if r not in other]
                try:
                    ours = flex_rows(day, cfg["round_minutes"], work, lunch) if day.entries else []
                    ours_err = ""
                except ValueError as e:
                    ours, ours_err = None, str(e)
                if not rows:
                    if day.entries and day.synced_at:
                        lines.append("Marked as sent in TSTime, but Flex has nothing.")
                        choice = ("Mark it as not sent", False, ("unsent", d))
                    elif day.entries:
                        lines.append("Only in TSTime (not sent yet).")
                    else:
                        lines.append("Empty in both.")
                elif not day.entries:
                    lines.append(f"Not in TSTime yet: Flex has {len(rows)} row(s).")
                    lines += [f"   {fmt(r)}" for r in tracked]
                    if entries:
                        choice = ("Import it (and mark it as sent)", True, ("import", d, entries))
                else:
                    only_ours, only_flex = compare_rows(ours, tracked) if ours is not None else ([], tracked)
                    if ours is not None and not only_ours and not only_flex:
                        lines.append("Same as TSTime." + ("" if day.synced_at else " Not marked as sent yet."))
                        if not day.synced_at:
                            choice = ("Mark it as sent", True, ("sent", d))
                    else:
                        lines.append("Differs from TSTime" + (f" ({esc(ours_err)})" if ours_err else "") + ":")
                        lines += [f'<span style="color:#ff6b6b">   − {fmt(r)}   (TSTime only)</span>' for r in only_ours]
                        lines += [f'<span style="color:{T["activity"]}">   + {fmt(r)}   (Flex only)</span>'
                                  for r in only_flex]
                        if entries:
                            choice = ("Replace TSTime's entries with Flex's", False, ("import", d, entries))
                if other:
                    lines.append("Flex rows TSTime doesn't track (left out): "
                                 + ", ".join(f"{esc(r.code)} {r.start}–{r.end}" for r in other))
            body = QLabel("<br>".join(lines))
            body.setTextFormat(Qt.RichText)
            body.setStyleSheet("padding-left: 12px;")
            body.setWordWrap(True)
            col.addWidget(body)
            if choice:
                box = QCheckBox(choice[0])
                box.setChecked(choice[1])
                box.setStyleSheet("margin-left: 12px;")
                col.addWidget(box)
                self._choices.append((box, choice[2]))
        col.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Apply" if self._choices else "Close")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self) -> None:
        self.actions = [action for box, action in self._choices if box.isChecked()]
        self.accept()


# ---- saldo ----------------------------------------------------------------------

def fmt_hours(v: float | None, sign: bool = False) -> str:
    """Hours the way Flex shows them: 7,60 / -18,98 (with sign=True: +1,50 / −1,50)."""
    v = v or 0.0
    text = f"{abs(v):.2f}".replace(".", ",")
    if v < -0.004:
        return "−" + text
    return ("+" + text) if sign and v > 0.004 else text


def fmt_hm(v: float | None) -> str:
    m = round(abs(v or 0.0) * 60)
    return f"{'−' if (v or 0) < -0.004 else ''}{m // 60} h {m % 60:02d} min"


class SaldoDialog(QDialog):
    """Flextid and Komptid as Flex's Periodinformation shows them, and how they moved."""
    NEG = "#e5534b"

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Saldo")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        boxes = QHBoxLayout()
        self.boxes = {}
        for key, name in (("Flextid", "Flextid"), ("Komptid", "Komptid")):
            frame = QFrame(objectName="saldoBox")
            frame.setStyleSheet(f"QFrame#saldoBox {{ background: {T['panel']}; border-radius: 8px; }}")
            col = QVBoxLayout(frame)
            col.setContentsMargins(16, 12, 16, 12)
            title = QLabel(name)
            title.setStyleSheet("font-size: 13pt; font-weight: bold;")
            big = QLabel()
            big.setStyleSheet("font-size: 26pt; font-weight: bold;")
            small = QLabel()
            small.setTextFormat(Qt.RichText)
            small.setStyleSheet(f"color: {T['text_faint']};")
            for w in (title, big, small):
                col.addWidget(w)
            boxes.addWidget(frame, 1)
            self.boxes[key] = (big, small)
        lay.addLayout(boxes)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        note = QLabel("TSTime also reads them whenever it sends or gets a day of this month.")
        note.setStyleSheet(f"color: {T['text_faint']};")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        self.refresh_btn = bb.addButton("Refresh from Flex", QDialogButtonBox.ActionRole)
        self.refresh_btn.clicked.connect(win.fetch_saldo)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        win.saldo_changed.connect(self.show_saldo)
        self.show_saldo()

    def show_saldo(self) -> None:
        cfg = self.win.cfg
        s = cfg.get("saldo") or {}
        v = s.get("values") or {}
        busy = bool(self.win.worker and self.win.worker.isRunning())
        self.refresh_btn.setEnabled(not busy)
        if busy and getattr(self.win.worker, "mode", "") == "saldo":
            self.status.setText("Reading from Flex …")
        elif getattr(self.win, "saldo_error", ""):
            self.status.setText(f'<span style="color:{self.NEG}">Couldn\'t read them: '
                                f'{self.win.saldo_error.replace("<", "&lt;")}</span>')
        else:
            self.status.setText("")
        if not v:
            self.head.setText("<b>Your Flextid and Komptid in Flex.</b> Not read yet: "
                              "press <i>Refresh from Flex</i>.")
            for big, small in self.boxes.values():
                big.setText("–")
                small.setText("")
            return
        when = datetime.fromisoformat(s["read_at"])
        self.head.setText(f"<b>Periodinformation {s.get('period') or ''}</b>"
                          f"<br>Read from Flex {fmt_day(when.date(), True)} at {when:%H:%M}.")
        today = when.date().isoformat()
        prev = next((h for h in reversed(cfg.get("saldo_history", [])) if h.get("date", "") < today), None)
        for key, hist_key in (("Flextid", "flex"), ("Komptid", "komp")):
            big, small = self.boxes[key]
            out = v.get(f"Utgående {key}")
            big.setText(f"{fmt_hours(out)} h")
            big.setStyleSheet("font-size: 26pt; font-weight: bold;"
                              + (f" color: {self.NEG};" if (out or 0) < -0.004 else ""))
            lines = [fmt_hm(out),
                     f"Start of month: {fmt_hours(v.get(f'Ingående {key}'))}",
                     f"This month: {fmt_hours(v.get(key), sign=True)}"]
            if prev and prev.get(hist_key) is not None:
                change = (out or 0) - prev[hist_key]
                lines.append(f"Since {fmt_day(date.fromisoformat(prev['date']))}: {fmt_hours(change, sign=True)}")
            small.setText("<br>".join(lines))


# ---- day card -----------------------------------------------------------------

class DayCard(QFrame):
    clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.d: date | None = None
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(0)
        self.name = QLabel(objectName="cardName")
        self.balance = QLabel(objectName="cardBalance")
        for w in (self.name, self.balance):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            lay.addWidget(w)

    def mousePressEvent(self, ev):
        self.clicked.emit(self.d)

    def show_day(self, day: Day, target: float, selected: bool, is_today: bool, over: float = 1.0) -> None:
        self.d = day.d
        st = day.status(target, over_hours=over)
        bg, fg = T[STATE_ROLE[st]], T[STATE_ROLE[st] + "_text"]
        border = T["card_selected"] if selected else "transparent"
        self.setStyleSheet(f"DayCard {{ background: {bg}; border: 2px solid {border}; border-radius: 7px; }}"
                           f"QLabel {{ color: {fg}; background: transparent; }}")
        worked = day.worked_seconds()
        self.name.setText(fmt_day(day.d) + ("  today" if is_today else "") + ("  ▶" if day.running else ""))
        self.balance.setText(fmt_balance(worked - target * 3600))
        tip = f"{fmt_dur(worked)} worked of {fmt_dur(target * 3600)} · {STATE_TIP[st]}"
        if day.running:
            left = target * 3600 - worked
            tip += f"\n▶ {day.running.label()} since {fmt_t(day.running.start)}"
            if day.running.kind == WORK and left > 0 and is_today:
                tip += f"\nTarget reached at {now() + timedelta(seconds=left):%H:%M}"
        self.setToolTip(tip)


# ---- Flex worker ------------------------------------------------------------------

class FlexWorker(QThread):
    log = Signal(str)
    ask_req = Signal(str, str, bytes)
    code_req = Signal(str, bytes, str, str)
    catalog = Signal(list, list)
    settings = Signal(dict)
    rows = Signal(str, list)          # fetch mode: what Flex has on a day
    saldo = Signal(dict)              # this month's Saldon
    failed = Signal(str)              # the whole job stopped
    day_done = Signal(str, bool, str)

    def __init__(self, cfg: Config, plan, username: str | None = None, password: str | None = None,
                 mode: str = "send"):
        super().__init__()
        self.cfg, self.plan, self.mode = cfg, plan, mode   # mode: send, fetch or saldo
        self.username, self.password = username, password
        self._answer = False
        self._code: str | None = None
        self._ticked = False
        self._event = threading.Event()

    def answer(self, yes: bool) -> None:
        self._answer = yes
        self._event.set()

    def answer_code(self, code: str | None, ticked: bool = False) -> None:
        self._code, self._ticked = code, ticked
        self._event.set()

    def _ask_input(self, text: str, png: bytes | None, field: str, option: str | None = None):
        """Runs in the worker thread: ask the user (in the GUI thread) for a login detail.
        With `option` (a checkbox label) the answer is (text, ticked)."""
        self._event.clear()
        self.code_req.emit(text, png or b"", field, option or "")
        self._event.wait()
        return (self._code, self._ticked) if option else self._code

    def _ask(self, title: str, text: str, png: bytes | None = None) -> bool:
        self._event.clear()
        self.ask_req.emit(title, text, png or b"")
        self._event.wait()
        return self._answer

    def run(self) -> None:
        """Run the sync in a separate process (tstime.flex_child) and relay its messages.
        Playwright and the browser live and die there, so the app stays small."""
        import base64
        import json
        import subprocess
        import sys
        job = {"cfg": dict(self.cfg), "username": self.username, "password": self.password,
               "plan": [[d.isoformat(), [vars(r) for r in rows]] for d, rows in self.plan]}
        if self.mode != "send":
            job.update(mode=self.mode, days=[d.isoformat() for d, _ in self.plan], plan=[])
        reported: set[str] = set()
        err_tail: list[str] = []
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "tstime.flex_child"], cwd=str(Path(__file__).resolve().parent.parent),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", bufsize=1,
                creationflags=0x08000000 if sys.platform == "win32" else 0)   # no console window
        except OSError as e:
            self.log.emit(f"Could not start the Flex helper: {e}")
            for d, _ in self.plan:
                self.day_done.emit(d.isoformat(), False, str(e))
            return

        def drain_stderr() -> None:  # keep the end of any traceback for the report
            for line in proc.stderr:
                err_tail.append(line.rstrip())
                del err_tail[:-20]
        threading.Thread(target=drain_stderr, daemon=True).start()

        def reply(msg: dict) -> None:
            try:
                proc.stdin.write(json.dumps(msg) + "\n")
                proc.stdin.flush()
            except OSError:
                pass

        reply(job)
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            kind = m.get("t")
            png = base64.b64decode(m["png"]) if m.get("png") else None
            if kind == "log":
                self.log.emit(m["m"])
            elif kind == "ask":
                reply({"answer": self._ask(m["title"], m["text"], png)})
            elif kind == "input":
                option = m.get("option") or None
                got = self._ask_input(m["text"], png, m["field"], option)
                reply({"answer": got[0], "ticked": got[1]} if option else {"answer": got})
            elif kind == "done":
                reported.add(m["d"])
                self.day_done.emit(m["d"], bool(m["ok"]), m["msg"])
            elif kind == "catalog":
                self.catalog.emit(m["activities"], m["projects"])
            elif kind == "settings":
                self.settings.emit(m["flex"])
            elif kind == "rows":
                self.rows.emit(m["d"], m["rows"])
            elif kind == "saldo":
                self.saldo.emit(m["saldo"])
            elif kind == "failed":
                self.failed.emit(m["msg"])
        proc.wait()
        if proc.returncode and not self.plan:   # (with days, the check below reports it)
            self.failed.emit(f"the Flex helper stopped: {next((l for l in reversed(err_tail) if l.strip()), '')}")
        missing = [d for d, _ in self.plan if d.isoformat() not in reported]
        if missing:  # the helper died before reporting these days
            why = next((l for l in reversed(err_tail) if l.strip()), f"exit code {proc.returncode}")
            self.log.emit("The Flex helper stopped unexpectedly:\n" + "\n".join(err_tail[-8:]))
            for d in missing:
                self.day_done.emit(d.isoformat(), False, f"the Flex helper stopped: {why}")


# ---- main window ----------------------------------------------------------------

COLS = ["Activity", "Project", "Start", "End", "Time"]


class MainWindow(QMainWindow):
    saldo_changed = Signal()   # new Saldon, or a Saldo read started / ended

    def __init__(self, cfg: Config, store: TimeStore, fetch_on_start: bool = False):
        super().__init__()
        self.cfg, self.store = cfg, store
        self.view: date = date.today()
        self.project_sel: str = cfg["projects"][0] if cfg["projects"] else ""
        running = store.day(date.today()).running
        if running and running.kind == WORK:
            self.project_sel = running.project  # pick up where the app left off
        self.worker: FlexWorker | None = None
        self.failures: list[str] = []
        self.setWindowTitle("TSTime")
        self.resize(900, 620)
        geo = cfg.get("window_geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        # save size/position shortly after the last resize or move
        self.geo_timer = QTimer(self, singleShot=True, interval=800, timeout=self.save_geometry)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(7)

        # week bar
        bar = QHBoxLayout()
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        self.today_btn = QPushButton("Today")
        self.week_label = QLabel(objectName="weekLabel")
        settings_btn = QPushButton("Settings")
        for b in (self.prev_btn, self.next_btn):
            b.setFixedWidth(34)
        self.prev_btn.clicked.connect(lambda: self.go(self.view - timedelta(days=7)))
        self.next_btn.clicked.connect(lambda: self.go(self.view + timedelta(days=7)))
        self.today_btn.clicked.connect(lambda: self.go(date.today()))
        settings_btn.clicked.connect(self.open_settings)
        bar.addWidget(self.prev_btn)
        bar.addWidget(self.week_label)
        bar.addWidget(self.next_btn)
        bar.addWidget(self.today_btn)
        bar.addStretch()
        self.get_btn = QPushButton("Get from Flex")
        self.get_btn.setToolTip("Read what Flex has and bring it into TSTime (Flex isn't changed)")
        get_menu = QMenu(self.get_btn)
        get_menu.addAction("This day", lambda: self.fetch([self.view]))
        get_menu.addAction("This week", lambda: self.fetch(week_days(self.view)))
        self.get_btn.setMenu(get_menu)
        bar.addWidget(self.get_btn)
        self.saldo_btn = QPushButton("Saldo")
        self.saldo_btn.clicked.connect(self.open_saldo)
        bar.addWidget(self.saldo_btn)
        bar.addWidget(settings_btn)
        self.pin_btn = QPushButton("Pin")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setToolTip("Keep TSTime on top of other windows")
        self.pin_btn.setChecked(bool(cfg.get("pin_on_top")))
        self.pin_btn.toggled.connect(self.set_pinned)
        if self.pin_btn.isChecked():
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)  # before the window is shown
        bar.addWidget(self.pin_btn)
        root.addLayout(bar)

        cards = QHBoxLayout()
        cards.setSpacing(6)
        self.cards = [DayCard() for _ in range(5)]
        for c in self.cards:
            c.clicked.connect(self.go)
            cards.addWidget(c)
        root.addLayout(cards)

        # tracking buttons (rebuilt when settings change)
        self.track_box = QFrame()
        self.track_box.setObjectName("track")
        self.track_lay = QVBoxLayout(self.track_box)
        self.track_lay.setContentsMargins(8, 8, 8, 8)
        self.track_lay.setSpacing(5)
        root.addWidget(self.track_box)
        self.build_tracking()

        # day breakdown; the last row is "+" to add an entry
        self.table = EntryTable(0, len(COLS))
        self.table.moved.connect(self._entry_dropped)
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setStyleSheet("QTableWidget { border: none; } QTableWidget::item { padding: 3px 6px; }")
        self.table.setItemDelegate(KeepColorDelegate(self.table))
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Stretch)
        for col in (2, 3, 4):
            hh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.cellDoubleClicked.connect(self._cell_double_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.row_map: list[tuple[str, int]] = []  # table row -> ("entry", i) / ("gap", i)
        self.table.cellClicked.connect(self._cell_clicked)
        QShortcut(QKeySequence.Delete, self.table, self.delete_entry,
                  context=Qt.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(Qt.Key_Return), self.table, self.edit_entry,
                  context=Qt.WidgetWithChildrenShortcut)
        root.addWidget(self.table, 1)
        QApplication.instance().installEventFilter(self)  # a click elsewhere drops the row selection
        for keys, fn in ((QKeySequence.Undo, self.undo), (QKeySequence("Ctrl+Y"), self.redo),
                         (QKeySequence("Ctrl+Shift+Z"), self.redo)):
            QShortcut(keys, self, fn, context=Qt.WindowShortcut)
        self.add_btn = QPushButton("+  Add entry")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.clicked.connect(lambda: self._entry_dialog(None))
        root.addWidget(self.add_btn)

        foot = QHBoxLayout()
        self.end_btn = QPushButton("End day")
        self.reopen_btn = QPushButton("Reopen day")
        self.send_day_btn = QPushButton("Send day to Flex")
        self.send_week_btn = QPushButton("Send week to Flex")
        self.end_btn.clicked.connect(self.end_day)
        self.reopen_btn.clicked.connect(self.reopen_day)
        self.send_day_btn.clicked.connect(lambda: self.send([self.view]))
        self.send_week_btn.clicked.connect(lambda: self.send(week_days(self.view)))
        self.status = QLabel()
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status_timer = QTimer(self, singleShot=True, timeout=self.status.clear)
        foot.addWidget(self.end_btn)
        foot.addWidget(self.reopen_btn)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.send_day_btn)
        foot.addWidget(self.send_week_btn)
        root.addLayout(foot)

        self.restyle()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.refresh()
        QTimer.singleShot(200, self.check_forgotten)
        QTimer.singleShot(600, lambda: self.offer_first_fetch(fetch_on_start))

    # ---- theme ----------------------------------------------------------------

    def restyle(self) -> None:
        """Colors of the widgets that have their own style sheet."""
        self.track_box.setStyleSheet(f"#track {{ background: {T['panel']}; border-radius: 7px; }}")
        self.add_btn.setStyleSheet(
            f"QPushButton {{ padding: 5px; border: 1px dashed {T['border']}; border-radius: 5px;"
            f" background: transparent; color: {T['text_dim']}; font-weight: bold; }}"
            f"QPushButton:hover {{ border-color: {T['project']}; color: {T['text']};"
            f" background: {blend(T['panel'], T['project'], 0.1)}; }}")
        self.end_btn.setStyleSheet(
            f"QPushButton {{ background: {T['end_day']}; color: {T['end_day_text']}; padding: 6px 16px;"
            f" font-weight: bold; border-radius: 5px; }} QPushButton:disabled {{"
            f" background: {blend(T['button'], T['end_day'], 0.3)}; color: {T['text_faint']}; }}")
        self.status.setStyleSheet(f"color: {T['text_dim']};")
        self.pin_btn.setStyleSheet(btn_css(T["project"]))

    def set_pinned(self, on: bool) -> None:
        """Keep the window above other windows, or stop doing so; remembered."""
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.show()  # changing a window flag hides the window
        self.cfg["pin_on_top"] = on
        self.cfg.save()

    def apply_theme(self, colors: dict[str, str]) -> None:
        """Switch the whole app to `colors` (also used to preview while editing)."""
        set_current(colors)
        app = QApplication.instance()
        apply_palette(app)
        apply_font(app, _ui["family"])
        self.restyle()
        self.build_tracking()
        self.refresh()

    # ---- tracking section ----------------------------------------------------

    def build_tracking(self) -> None:
        _clear_layout(self.track_lay)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        cfg = self.cfg

        grid.addWidget(_caption("Activity"), 0, 0)
        self.act_btns: dict[str, QPushButton] = {}
        col = 1
        for name in cfg["activities"]:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setStyleSheet(btn_css(T["activity"]))
            b.clicked.connect(lambda _=False, n=name: self.start_activity(n))
            grid.addWidget(b, 0, col)
            self.act_btns[name] = b
            col += 1
        self.act_other = PickButton(cfg["flex_activities"], "Other activity…")
        self.act_other.picked.connect(lambda n: n and self.start_activity(n))
        grid.addWidget(self.act_other, 0, col)
        self.lunch_btn = QPushButton("Lunch")
        self.lunch_btn.setCheckable(True)
        self.lunch_btn.setStyleSheet(btn_css(T["lunch"]))
        self.lunch_btn.clicked.connect(self.start_lunch)
        grid.addWidget(self.lunch_btn, 0, col + 1)

        grid.addWidget(_caption("Project"), 1, 0)
        cfg["projects"] = fit_bar(cfg["projects"], cfg.get("recent_projects", []), project_slots(cfg))
        self.proj_btns: dict[str, QPushButton] = {}
        col = 1
        for name in cfg["projects"]:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setStyleSheet(btn_css(T["project"]))
            b.clicked.connect(lambda _=False, n=name: self.choose_project(n))
            grid.addWidget(b, 1, col)
            self.proj_btns[name] = b
            col += 1
        self.proj_other = PickButton(cfg["flex_projects"], "Other project…", none_label="(no project)")
        self.proj_other.picked.connect(self.choose_project)
        grid.addWidget(self.proj_other, 1, col, 1, max(1, len(cfg["activities"]) + 2 - col))
        self.track_lay.addLayout(grid)

    def _today_open(self) -> bool:
        if self.store.day(date.today()).locked:
            QMessageBox.information(self, "TSTime", "Today is ended. Press 'Reopen day' to keep tracking.")
            self.refresh()
            return False
        return True

    def _start(self, kind: str, activity: str = "", project: str = "") -> None:
        """Start (or, while it is still being set up, change) today's running entry."""
        adjust = self.cfg["adjust_minutes"] * 60
        try:
            e = self.store.start(now(), kind, activity, project, adjust_seconds=adjust)
        except ValueError as err:
            QMessageBox.warning(self, "TSTime", str(err))
            return
        if e and adjust:
            until = datetime.combine(date.today(), parse_t(e.start)) + timedelta(seconds=adjust)
            if until > now():
                self.hint(f"{e.label()} from {fmt_t(e.start)}. Changes until {until:%H:%M} adjust this entry.")

    def start_activity(self, name: str) -> None:
        if not self._today_open():
            return
        self._start(WORK, name, self.project_sel)
        self.view = date.today()
        self.refresh()

    def start_lunch(self) -> None:
        if not self._today_open():
            return
        self._start(LUNCH)
        self.view = date.today()
        self.refresh()

    def choose_project(self, name: str) -> None:
        self.project_sel = name
        bar, recent = remember_project(self.cfg["projects"], self.cfg.get("recent_projects", []),
                                       name, project_slots(self.cfg))
        bar_changed = bar != self.cfg["projects"]
        if bar_changed or recent != self.cfg.get("recent_projects"):
            self.cfg["projects"], self.cfg["recent_projects"] = bar, recent
            self.cfg.save()
        if bar_changed:
            self.build_tracking()
        tday = self.store.day(date.today())
        cur = tday.running
        if cur and cur.kind == WORK and not tday.locked:
            self._start(WORK, cur.activity, name)
        self.refresh()

    # ---- day actions --------------------------------------------------------------

    def end_day(self) -> None:
        day = self.store.day(self.view)
        if day.locked:
            return
        cur = day.running
        end = None
        if cur:
            if self.view == date.today():
                end = now().time()
            else:
                end = ask_time(self, "End day", f"{cur.label()} is still running on {fmt_day(self.view, True)}.\n"
                               "When did you stop?", time(17, 0))
                if end is None:
                    return
        elif not day.entries:
            return
        try:
            self.store.end_day(self.view, end)
        except ValueError as e:
            QMessageBox.warning(self, "TSTime", str(e))
        self.refresh()

    def reopen_day(self) -> None:
        day = self.store.day(self.view)
        if day.synced_at and QMessageBox.question(
                self, "TSTime", "This day is already sent to Flex. Reopening won't change Flex; "
                "you'd have to fix it there too.\n\nReopen anyway?") != QMessageBox.Yes:
            return
        self.store.reopen(self.view)
        self.refresh()

    def _row(self, row: int) -> tuple[str, int]:
        return self.row_map[row] if 0 <= row < len(self.row_map) else ("", -1)

    def eventFilter(self, obj, ev) -> bool:
        """A click anywhere else in this window, or on the empty space under the
        rows, clears the selected row. Menus and dialogs are other windows, so
        Edit/Delete from the right-click menu still see the row."""
        if (ev.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget) and obj.window() is self
                and self.table.selectionModel().hasSelection()):
            vp = self.table.viewport()
            if obj is vp:
                if self.table.rowAt(ev.position().toPoint().y()) < 0:
                    self.table.clearSelection()
            elif not vp.isAncestorOf(obj):
                self.table.clearSelection()
        return super().eventFilter(obj, ev)

    def selected_entry(self) -> Entry | None:
        rows = self.table.selectionModel().selectedRows()
        kind, i = self._row(rows[0].row()) if rows else ("", -1)
        return self.store.day(self.view).entries[i] if kind == "entry" else None

    def _editable(self) -> bool:
        if self.store.day(self.view).locked:
            QMessageBox.information(self, "TSTime", "This day is ended. Press 'Reopen day' to edit it.")
            return False
        return True

    def _apply(self, day: Day, old: Entry | None, new: Entry) -> None:
        backup = list(day.entries)
        if old is not None:
            day.entries[day.entries.index(old)] = new
        else:
            day.entries.append(new)
        snap_to_neighbours(day, old, new)
        day.sort()
        err = check_overlaps(day)
        if not err and sum(e.running for e in day.entries) > 1:
            err = "Only one entry can be running."
        if err:
            day.entries[:] = backup
            QMessageBox.warning(self, "TSTime", err)
            return
        self.store.save()

    def _pick_lists(self) -> tuple[list[str], list[str]]:
        """Activities and projects for the entry dialog's pickers: the Flex titles,
        then the user's own names that aren't among them."""
        def merged(own: list[str], titles: list[str]) -> list[str]:
            known = {name_of(t).lower() for t in titles}
            return list(titles) + [n for n in dict.fromkeys(own) if n and n.lower() not in known]
        return (merged(self.cfg["activities"], self.cfg["flex_activities"]),
                merged(self.cfg["projects"], self.cfg["flex_projects"]))

    def _entry_dialog(self, entry: Entry | None) -> None:
        if not self._editable():
            return
        day = self.store.day(self.view)
        if entry is None:  # new entry: continue from where the day left off
            last_end = max((parse_t(e.end) for e in day.entries if e.end), default=time(8, 0))
            end = (datetime.combine(day.d, last_end) + timedelta(hours=1)).time()
            if self.view == date.today() and now().time() > last_end:
                end = now().time().replace(second=0)
            template = Entry(WORK, last_end.strftime("%H:%M:00"), end.strftime("%H:%M:00"),
                             (self.cfg["activities"] or [""])[0], self.project_sel)
        else:
            template = entry
        others_running = any(e.running for e in day.entries if e is not entry)
        acts, projs = self._pick_lists()
        dlg = EntryDialog(self, template, acts, projs,
                          can_run=self.view == date.today() and not others_running,
                          title="Edit entry" if entry else "Add entry")
        if dlg.exec() == QDialog.Accepted and dlg.result_entry:
            new = snap_to_neighbours(day, entry, dlg.result_entry)
            if new.end is not None and self.store.overlaps(self.view, entry, new):
                return self._place(entry, new)  # no room: ask how to make some
            self._apply(day, entry, new)
        self.refresh()

    def _entry_dropped(self, src: int, target: int) -> None:
        """An entry row was dragged to just above table row `target`: ask for its
        new times (suggested from where it was dropped) and move it there."""
        kind, i = self._row(src)
        if kind != "entry" or not self._editable():
            return
        day = self.store.day(self.view)
        e = day.entries[i]
        cur = now()
        dur = timedelta(seconds=e.seconds(day.d, cur))
        if dur < timedelta(minutes=1) or (e.running and dur < timedelta(minutes=15)):
            dur = timedelta(minutes=30)  # e.g. Lunch pressed late, just now: suggest half an hour
        above = below = None
        for r in range(target - 1, -1, -1):  # nearest entry above the drop line, not this one
            k, j = self._row(r)
            if k == "entry" and day.entries[j] is not e:
                above = day.entries[j]
                break
        for r in range(target, len(self.row_map)):  # and below it
            k, j = self._row(r)
            if k == "entry" and day.entries[j] is not e:
                below = day.entries[j]
                break
        after_gap = target > 0 and self._row(target - 1)[0] == "gap"
        start, end = drop_times(day.d, above, below, dur, cur if self.view == date.today() else None,
                                after_gap=after_gap)
        template = Entry(e.kind, start.strftime("%H:%M:00"), end.strftime("%H:%M:00"),
                         e.activity, e.project, e.comment)
        acts, projs = self._pick_lists()
        dlg = EntryDialog(self, template, acts, projs, can_run=False, title=f"Move {e.label()}")
        if dlg.exec() != QDialog.Accepted or not dlg.result_entry:
            return self.refresh()
        self._place(e, snap_to_neighbours(day, e, dlg.result_entry))

    def _place(self, e: Entry | None, new: Entry) -> None:
        """Put `new` in the day, in place of `e` (moved or edited) or added (`e`
        None). If it overlaps other entries, ask whether to move them later or
        shorten them."""
        cur = now()
        try:
            push = False
            hit = self.store.overlaps(self.view, e, new)
            if hit:
                choice = self._ask_no_room(new, hit, self.store.move(self.view, e, new, cur, dry_run=True))
                if choice is None:
                    return self.refresh()
                push = choice == "push"
            self.store.move(self.view, e, new, cur, push=push)
        except ValueError as err:
            QMessageBox.warning(self, "TSTime", str(err))
        running = self.store.day(self.view).running
        if running and running.kind == WORK and self.view == date.today():
            self.project_sel = running.project
        self.refresh()

    def _ask_no_room(self, new: Entry, hit: list[Entry], gone: list[Entry]) -> str | None:
        """`new` overlaps the entries in `hit`: move them later ("push"), shorten
        them ("cut"), or cancel (None)."""
        gone_ids = {(g.kind, g.activity, g.project, g.start) for g in gone}
        lines = []
        for h in hit:
            removed = (h.kind, h.activity, h.project, h.start) in gone_ids
            lines.append(f"   {h.label()}  {fmt_t(h.start)}–{fmt_t(h.end) if h.end else 'running'}"
                         + ("   (removed if shortened)" if removed else ""))
        box = QMessageBox(self)
        box.setWindowTitle("Not enough room")
        box.setIcon(QMessageBox.Question)
        box.setText(f"There isn't room for {new.label()} {fmt_t(new.start)}–{fmt_t(new.end)}. It overlaps:\n\n"
                    + "\n".join(lines))
        box.setInformativeText(
            f"Move later: everything from {fmt_t(new.start)} on keeps its length and starts later, as far "
            "as needed. The first gap takes up the push.\n\n"
            "Shorten: the entries listed lose the overlapping time; one it lands inside is split in two, "
            "any it covers completely are removed. The entry that came right after a moved one moves up "
            "into the time it leaves.")
        push_btn = box.addButton("Move later entries", QMessageBox.AcceptRole)
        cut_btn = box.addButton("Shorten them", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(push_btn)
        box.exec()
        return {push_btn: "push", cut_btn: "cut"}.get(box.clickedButton())

    def _cell_clicked(self, row: int, _col: int) -> None:
        kind, i = self._row(row)
        if kind == "gap":
            self._gap_menu(i, QCursor.pos())

    def _cell_double_clicked(self, row: int, _col: int) -> None:
        kind, i = self._row(row)
        if kind == "entry":
            self._entry_dialog(self.store.day(self.view).entries[i])

    def _gap_actions(self, menu: QMenu, i: int) -> None:
        """Menu items that close the gap before entry i."""
        day = self.store.day(self.view)
        prev, nxt = day.entries[i - 1], day.entries[i]
        menu.addAction(f"Extend {prev.label()} to {fmt_t(nxt.start)}",
                       lambda: self._close_gap(i, True))
        menu.addAction(f"Start {nxt.label()} at {fmt_t(prev.end)}",
                       lambda: self._close_gap(i, False))

    def _gap_menu(self, i: int, pos) -> None:
        menu = QMenu(self)
        self._gap_actions(menu, i)
        menu.exec(pos)

    def _close_gap(self, i: int, extend_previous: bool) -> None:
        if not self._editable():
            return
        try:
            self.store.close_gap(self.view, i, extend_previous)
        except ValueError as e:
            QMessageBox.warning(self, "TSTime", str(e))
        self.refresh()

    def _context_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        kind, i = self._row(row)
        gpos = self.table.viewport().mapToGlobal(pos)
        if kind == "gap":
            return self._gap_menu(i, gpos)
        if kind != "entry":
            return
        self.table.selectRow(row)
        day = self.store.day(self.view)
        menu = QMenu(self)
        menu.addAction("Edit…", lambda: self._entry_dialog(day.entries[i]))
        if gap_before(day, i + 1):
            nxt = day.entries[i + 1]
            menu.addAction(f"Extend to {fmt_t(nxt.start)} (start of {nxt.label()})",
                           lambda: self._close_gap(i + 1, True))
        if gap_before(day, i):
            prev = day.entries[i - 1]
            menu.addAction(f"Start at {fmt_t(prev.end)} (end of {prev.label()})",
                           lambda: self._close_gap(i, False))
        menu.addSeparator()
        menu.addAction("Delete", self.delete_entry)
        menu.exec(gpos)

    def edit_entry(self) -> None:
        e = self.selected_entry()
        if e:
            self._entry_dialog(e)

    def delete_entry(self) -> None:
        e = self.selected_entry()
        if not e or not self._editable():
            return
        if QMessageBox.question(self, "TSTime", f"Delete {e.label()} {fmt_t(e.start)}–{fmt_t(e.end)}?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            return
        try:
            resumed = self.store.delete(self.view, e, now(), self.cfg["resume_minutes"] * 60)
        except ValueError as err:
            QMessageBox.warning(self, "TSTime", str(err))
            resumed = None
        if resumed:
            if resumed.kind == WORK:
                self.project_sel = resumed.project
            self.hint(f"Continuing {resumed.label()} from {fmt_t(resumed.start)}.")
        self.refresh()

    def undo(self) -> None:
        self._undo_redo(self.store.undo, "Undone", "Nothing to undo.")

    def redo(self) -> None:
        self._undo_redo(self.store.redo, "Redone", "Nothing to redo.")

    def _undo_redo(self, step, done: str, nothing: str) -> None:
        if self.worker and self.worker.isRunning():
            return self.hint("Wait for the Flex sync to finish first.")
        changed = step()
        if not changed:
            return self.hint(nothing)
        if self.view not in changed:  # show the day that changed
            self.view = changed[0]
        running = self.store.day(date.today()).running
        if running and running.kind == WORK:
            self.project_sel = running.project
        self.hint(f"{done} ({fmt_day(self.view)}). Ctrl+Z undo, Ctrl+Y redo.")
        self.refresh()

    def check_forgotten(self) -> None:
        for day in self.store.unfinished_before(date.today()):
            cur = day.running
            end = ask_time(self, "Forgot to end a day?",
                           f"{cur.label()} has been running since {fmt_t(cur.start)} on "
                           f"{fmt_day(day.d, True)}.\nWhen did you stop? (Cancel = decide later)",
                           max(time(17, 0), (datetime.combine(day.d, parse_t(cur.start))
                                             + timedelta(minutes=1)).time()))
            if end is not None:
                try:
                    self.store.end_day(day.d, end)
                except ValueError as e:
                    QMessageBox.warning(self, "TSTime", str(e))
        self.refresh()

    # ---- Flex sync ----------------------------------------------------------------

    def send(self, days: list[date]) -> None:
        if self.worker and self.worker.isRunning():
            return
        f = self.cfg.flex
        plan, skipped = [], []
        for d in days:
            day = self.store.days.get(d.isoformat())
            if not day or not day.entries:
                continue
            if day.synced_at:
                skipped.append(f"{fmt_day(d)}: already sent")
                continue
            if not day.locked:
                skipped.append(f"{fmt_day(d)}: not ended yet")
                continue
            try:
                rows = flex_rows(day, self.cfg["round_minutes"], f["work_code"], f["lunch_code"])
            except ValueError as e:
                skipped.append(f"{fmt_day(d)}: {e}")
                continue
            if rows:
                plan.append((d, rows))
        if not plan:
            QMessageBox.information(self, "TSTime", "Nothing to send.\n\n" + "\n".join(skipped))
            return
        short = {d: left_out(self.store.day(d), self.cfg["round_minutes"]) for d, _ in plan}
        if SendDialog(self, plan, skipped, short, self.cfg).exec() != QDialog.Accepted:
            return
        login = self._headless_login()
        if login is False:
            return
        self.failures = []
        self.worker = self._new_worker(plan, login)
        self.worker.day_done.connect(self._day_done)
        self.worker.finished.connect(self._worker_finished)
        self.log("Starting browser …")
        self.worker.start()
        self.refresh()

    def _problem_box(self, title: str, text: str) -> None:
        """A warning where '   − ' lines (sent, not in Flex) are red and '   + ' lines
        (in Flex, not sent) are green."""
        import html as _html
        out = []
        for line in text.splitlines():
            esc = _html.escape(line)
            if line.startswith("   − "):
                esc = f'<span style="color:#ff6b6b">{esc}</span>'
            elif line.startswith("   + "):
                esc = f'<span style="color:{T["activity"]}">{esc}</span>'
            out.append(esc)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.RichText)
        box.setText('<div style="white-space:pre-wrap">' + "<br>".join(out) + "</div>")
        box.setStyleSheet("QLabel#qt_msgbox_label { min-width: 640px; }")  # room for a row per line
        box.exec()

    def _headless_login(self):
        """Headless sync without a saved username or password: ask for them first.
        Returns (username, password), None if nothing needs asking, False if cancelled."""
        if not self.cfg.flex.get("headless"):
            return None  # visible browser: log in there
        if self._has_login():
            return None
        return self._ask_login("The browser is hidden (headless), so TSTime logs in for you. "
                               "Enter your Flex login:") or False

    def _has_login(self) -> bool:
        user = self.cfg.flex.get("username", "")
        return bool(user and get_password(user))

    def _ask_login(self, intro: str, title: str = "Flex login"):
        """Ask for the Flex e-mail and password (saved unless the user unticks it).
        Returns (username, password), or None if cancelled."""
        f = self.cfg.flex
        user = f.get("username", "")
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        form = QFormLayout(dlg)
        note = QLabel(intro)
        note.setWordWrap(True)
        note.setMinimumWidth(380)
        form.addRow(note)
        email = QLineEdit(user)
        email.setPlaceholderText("name@company.com")
        pw = QLineEdit()
        pw.setEchoMode(QLineEdit.Password)
        remember = QCheckBox("Save in Settings (the password goes to the system keyring)")
        remember.setChecked(True)
        form.addRow("E-mail", email)
        form.addRow("Password", pw)
        form.addRow("", remember)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        (pw if user else email).setFocus()
        if dlg.exec() != QDialog.Accepted or not email.text().strip() or not pw.text():
            return None
        user, password = email.text().strip(), pw.text()
        if remember.isChecked():
            f["username"] = user
            self.cfg.save()
            try:
                set_password(user, password)
            except Exception as e:
                QMessageBox.warning(self, "TSTime", f"Could not store the password ({e}). "
                                    "It's used for now only.")
        return user, password

    def offer_first_fetch(self, now: bool = False) -> None:
        """First start: ask for the Flex login (if none is saved), then offer to get last
        week and this week from Flex. Offered until a read has worked (or the user says
        not to); `now` (the --get-from-flex option) skips the question."""
        login = None
        if not now:
            if self.cfg.get("first_fetch_done"):
                return
            if not self._has_login():
                login = self._ask_login("Welcome to TSTime. Enter your Flex login, so TSTime can send your "
                                        "time to Flex (Tid > Tidrapport) and read it from there.",
                                        "Welcome to TSTime")
                if login is None:
                    return  # asked again at the next start
            box = QMessageBox(self)
            box.setWindowTitle("Get your time from Flex?")
            box.setIcon(QMessageBox.Question)
            box.setText("Get last week and this week from Flex?")
            box.setInformativeText("TSTime reads them from Flex (Flex isn't changed) and shows what it found "
                                   "before anything is added here. You can do this any time with "
                                   "Get from Flex, top right.")
            get = box.addButton("Get them", QMessageBox.AcceptRole)
            box.addButton("Later", QMessageBox.RejectRole)
            never = box.addButton("Don't ask again", QMessageBox.DestructiveRole)
            box.setDefaultButton(get)
            box.exec()
            if box.clickedButton() is never:
                self.cfg["first_fetch_done"] = True
                self.cfg.save()
            if box.clickedButton() is not get:
                return
        self.fetch(recent_weeks(date.today(), 2), login)

    def _new_worker(self, plan, login, mode: str = "send") -> "FlexWorker":
        """A Flex job with the signals every job uses connected (log, login, lists, Saldon)."""
        w = FlexWorker(self.cfg, plan, *(login or (None, None)), mode=mode)
        w.log.connect(self.log)
        w.ask_req.connect(self._worker_ask)
        w.code_req.connect(self._worker_code)
        w.catalog.connect(self._catalog_from_flex)
        w.settings.connect(self._settings_from_flex)
        w.saldo.connect(self._saldo_from_flex)
        return w

    # ---- Saldo ------------------------------------------------------------------

    def fetch_saldo(self) -> None:
        """Read this month's Saldon from Flex (the Saldo window shows them)."""
        if self.worker and self.worker.isRunning():
            return
        login = self._headless_login()
        if login is False:
            return
        self.saldo_error = ""
        self.worker = self._new_worker([], login, "saldo")
        self.worker.failed.connect(lambda msg: setattr(self, "saldo_error", msg))
        self.worker.finished.connect(self._saldo_finished)
        self.log("Reading the Saldon from Flex …")
        self.worker.start()
        self.refresh()
        self.saldo_changed.emit()

    def _saldo_finished(self) -> None:
        self.refresh()
        bring_to_front(QApplication.activeModalWidget() or self)
        self.saldo_changed.emit()

    def _saldo_from_flex(self, saldo: dict) -> None:
        record_saldo(self.cfg, saldo)
        self.cfg.save()
        self._saldo_tooltip()
        self.saldo_changed.emit()

    def _saldo_tooltip(self) -> None:
        s = self.cfg.get("saldo") or {}
        v = s.get("values", {})
        if not v:
            self.saldo_btn.setToolTip("Your Flextid and Komptid in Flex (not read yet)")
            return
        at = datetime.fromisoformat(s["read_at"])
        when = f"{fmt_day(at.date())} {at:%H:%M}"
        self.saldo_btn.setToolTip(f"Flextid {fmt_hours(v.get(FLEX_OUT))} h · Komptid {fmt_hours(v.get(KOMP_OUT))} h"
                                  f"   (read from Flex {when})")

    def open_saldo(self) -> None:
        SaldoDialog(self).exec()

    def fetch(self, days: list[date], login: tuple[str, str] | None = None) -> None:
        """Read what Flex has on `days`, then show the comparison (ImportDialog)."""
        if self.worker and self.worker.isRunning():
            return
        login = login or self._headless_login()
        if login is False:
            return
        self._fetched: dict[str, list] = {}
        self._fetch_failed: dict[str, str] = {}
        self._fetch_days = list(days)
        self.worker = self._new_worker([(d, []) for d in days], login, "fetch")
        self.worker.rows.connect(lambda d, rows: self._fetched.__setitem__(d, rows))
        self.worker.day_done.connect(lambda d, ok, msg: None if ok else self._fetch_failed.__setitem__(d, msg))
        self.worker.finished.connect(self._fetch_finished)
        self.log("Reading from Flex …")
        self.worker.start()
        self.refresh()

    def _fetch_finished(self) -> None:
        self.refresh()
        bring_to_front(self)
        if self._fetched and not self.cfg.get("first_fetch_done"):  # a read worked: stop offering it
            self.cfg["first_fetch_done"] = True
            self.cfg.save()
        dlg = ImportDialog(self, self.store, self._fetch_days, self._fetched, self._fetch_failed, self.cfg)
        if dlg.exec() != QDialog.Accepted or not dlg.actions:
            self.log("Read from Flex; nothing changed.")
            return
        for action in dlg.actions:
            kind, d = action[0], action[1]
            if kind == "import":
                self.store.import_day(d, action[2])
            else:
                self.store.mark_sent(d, kind == "sent")
        self.log(f"Applied {len(dlg.actions)} change(s) from Flex. Ctrl+Z undoes them.")
        self.refresh()

    def _worker_ask(self, title: str, text: str, png: bytes = b"") -> None:
        bring_to_front(self)
        if title.startswith("Flex problem"):
            self._problem_box(title, text)
            self.worker.answer(True)
            return
        if not png:
            r = QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No)
            self.worker.answer(r == QMessageBox.Yes)
            return
        # headless: show what the hidden browser shows
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        lay = QVBoxLayout(dlg)
        lab = QLabel(text)
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(lab)
        pix = QPixmap()
        pix.loadFromData(png)
        if not pix.isNull():
            shot = QLabel()
            shot.setPixmap(pix if pix.width() <= 1100 else pix.scaledToWidth(1100, Qt.SmoothTransformation))
            scroll = QScrollArea()
            scroll.setWidget(shot)
            scroll.setMinimumSize(min(1120, pix.width() + 20), min(420, pix.height() + 20))
            lay.addWidget(scroll, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        self.worker.answer(dlg.exec() == QDialog.Accepted)

    def _settings_from_flex(self, flex: dict) -> None:
        """Values the Flex helper learned (like the employee id): the app saves them."""
        changed = {k: v for k, v in flex.items() if v and self.cfg.flex.get(k) != v}
        if changed:
            self.cfg.flex.update(changed)
            self.cfg.save()

    def _catalog_from_flex(self, activities: list, projects: list) -> None:
        """Flex's current activity and project lists: keep them for the 'Other' pickers."""
        self.log(update_catalog(self.cfg, activities, projects))
        self.build_tracking()
        self.refresh()

    def _worker_code(self, text: str, png: bytes, field: str, option: str = "") -> None:
        """Flex wants a login detail (e-mail, password, MFA code) while the browser is hidden."""
        bring_to_front(self)
        dlg = QDialog(self)
        dlg.setWindowTitle({"username": "Flex login: e-mail", "password": "Flex login: password"}
                           .get(field, "Flex login: code"))
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)
        lab = QLabel(text.replace("\n\n", "\n"))
        lab.setWordWrap(True)
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(lab)
        if png:
            pix = QPixmap()
            pix.loadFromData(png)
            if not pix.isNull():
                shot = QLabel()
                shot.setPixmap(pix.scaledToWidth(min(560, pix.width()), Qt.SmoothTransformation))
                shot.setToolTip("What the hidden browser shows")
                shot.setStyleSheet(f"border: 1px solid {T['border']};")
                shot.setFixedSize(shot.sizeHint())
                lay.addWidget(shot, 0, Qt.AlignHCenter)
        code = QLineEdit()
        code.setPlaceholderText({"username": "E-mail address", "password": "Password"}.get(field, "Code"))
        code.setMinimumHeight(38)
        code.setStyleSheet("font-size: 15pt; padding: 2px 8px;")
        if field == "password":
            code.setEchoMode(QLineEdit.Password)
        lay.addWidget(code)
        tick = None
        if option:  # e.g. "Remember this device for 30 days": ticked on the Flex page too
            lines = [l.strip() for l in option.splitlines() if l.strip()]
            tick = QCheckBox(lines[0] if lines else option)
            if len(lines) > 1:
                tick.setToolTip("\n".join(lines))
            lay.addWidget(tick)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Cancel).setText("Cancel login")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        code.setFocus()
        ok = dlg.exec() == QDialog.Accepted
        self.worker.answer_code(code.text() if ok else None, bool(tick and tick.isChecked()))

    def _day_done(self, d: str, ok: bool, msg: str) -> None:
        if ok:
            self.store.mark_synced(date.fromisoformat(d))
            if "not marked ready" in msg:
                self.failures.append(f"{fmt_day(date.fromisoformat(d))}: {msg}")
        elif msg != "skipped":
            self.failures.append(f"{fmt_day(date.fromisoformat(d))}: {msg}")
        self.refresh()

    def _worker_finished(self) -> None:
        self.log("Done." if not self.failures else "Finished with problems.")
        self.refresh()
        # headless runs never showed the problem dialogs, so sum them up here
        if self.failures and self.cfg.flex.get("headless"):
            bring_to_front(self)
            self._problem_box("TSTime", "Some days were not sent:\n\n" + "\n\n".join(self.failures)
                              + f"\n\nDetails: {log_path()}")

    def hint(self, text: str) -> None:
        """A short note in the status line (not written to the log)."""
        self.status.setText(text)
        self.status.setToolTip(text)
        self.status_timer.start(15000)

    def log(self, text: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}"
        try:
            with open(log_path(), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
        first = text.splitlines()[0] if text else ""
        self.status.setText(first[:90] + ("…" if len(first) > 90 else ""))
        self.status.setToolTip(text)
        self.status_timer.start(15000)

    # ---- settings / navigation --------------------------------------------------

    def open_settings(self) -> None:
        if SettingsDialog(self, self.cfg, preview=self.apply_theme).exec() == QDialog.Accepted:
            apply_font(QApplication.instance(), self.cfg.get("font", "Dosis"))
            self.build_tracking()
            self.refresh()

    def go(self, d: date) -> None:
        if d.weekday() >= 5:
            d -= timedelta(days=d.weekday() - 4)
        self.view = d
        self.refresh()

    # ---- drawing ---------------------------------------------------------------

    def refresh(self) -> None:
        today = date.today()
        target = self.cfg["target_hours"]
        days = week_days(self.view)
        self.week_label.setText(f"Week {days[0].isocalendar().week} · {fmt_date(days[0])} – "
                                f"{fmt_date(days[-1], True)}")
        for card, d in zip(self.cards, days):
            card.show_day(self.store.day(d), target, d == self.view, d == today, self.cfg.get("overwork_hours", 1.0))

        # tracking state (always today)
        tday = self.store.day(today)
        cur = tday.running
        cur_act = cur.activity if cur and cur.kind == WORK else None
        for name, b in self.act_btns.items():
            b.setChecked(cur_act == name)
            b.setEnabled(not tday.locked)
        other_act = cur_act if cur_act is not None and cur_act not in self.act_btns else None
        self.act_other.show_value(other_act)
        self.act_other.setStyleSheet(pick_css(T["activity"] if other_act else None))
        self.act_other.setEnabled(not tday.locked)
        self.lunch_btn.setChecked(bool(cur and cur.kind == LUNCH))
        self.lunch_btn.setEnabled(not tday.locked)
        for name, b in self.proj_btns.items():
            b.setChecked(name == self.project_sel)
        other_proj = self.project_sel not in self.proj_btns
        self.proj_other.show_value(self.project_sel if other_proj else None)
        self.proj_other.setStyleSheet(pick_css(T["project"] if other_proj else None))

        # breakdown of the viewed day
        day = self.store.day(self.view)
        self.row_map = []
        for i in range(len(day.entries)):
            if gap_before(day, i) >= 60:
                self.row_map.append(("gap", i))
            self.row_map.append(("entry", i))
        self.table.clearSpans()
        self.table.setRowCount(len(self.row_map))
        for row, (kind, i) in enumerate(self.row_map):
            if kind == "entry":
                self._draw_entry(row, day, day.entries[i])
            elif kind == "gap":
                self._draw_wide(row, f"·· {fmt_dur(gap_before(day, i))} gap — click to close ··",
                                T["text_faint"], ui_font(0), "Close the gap with the entry before or after")
        # a new row, or another day: show the latest entries. Other changes (an
        # edit further up) keep the scroll where it is.
        last_view, last_rows = getattr(self, "_shown_rows", (None, 0))
        if self.view != last_view or len(self.row_map) > last_rows:
            QTimer.singleShot(0, self.table.scrollToBottom)  # after the rows are laid out
        self._shown_rows = (self.view, len(self.row_map))
        self.add_btn.setVisible(not day.locked)
        self.table.setDragEnabled(not day.locked)

        busy = bool(self.worker and self.worker.isRunning())
        self.end_btn.setEnabled(not day.locked and bool(day.entries))
        self.reopen_btn.setEnabled(day.locked)
        self.send_day_btn.setEnabled(not busy and day.locked and not day.synced_at)
        self.send_week_btn.setEnabled(not busy)
        self.get_btn.setEnabled(not busy)
        self._saldo_tooltip()
        self.tick()

    def _draw_entry(self, row: int, day: Day, e: Entry) -> None:
        lunch = e.kind == LUNCH
        vals = ["Lunch" if lunch else e.activity, "" if lunch else (e.project or "—"),
                fmt_t(e.start), fmt_t(e.end) if e.end else "running", fmt_dur(e.seconds(day.d))]
        for c, v in enumerate(vals):
            item = QTableWidgetItem(v)
            if e.running:
                item.setForeground(QColor(T["activity"]))
            elif lunch:
                item.setForeground(QColor(T["lunch"]))
            if c >= 2:
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, c, item)

    def _draw_wide(self, row: int, text: str, color: str, font: QFont, tip: str) -> None:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignCenter)
        item.setForeground(QColor(color))
        item.setFont(font)
        item.setToolTip(tip)
        self.table.setItem(row, 0, item)
        for c in range(1, len(COLS)):
            self.table.setItem(row, c, QTableWidgetItem(""))
        for c in range(len(COLS)):
            it = self.table.item(row, c)
            it.setFlags(it.flags() & ~Qt.ItemIsDragEnabled)
        self.table.setSpan(row, 0, 1, len(COLS))

    def tick(self) -> None:
        """Once a second: running times."""
        target = self.cfg["target_hours"]
        today = date.today()
        tday = self.store.day(today)
        cur = tday.running
        day = self.store.day(self.view)
        if day.running:
            for row, (kind, i) in enumerate(self.row_map):
                if kind == "entry" and i < len(day.entries) and day.entries[i].running \
                        and self.table.item(row, 4):
                    self.table.item(row, 4).setText(fmt_dur(day.entries[i].seconds(day.d)))
        if cur or day.running:
            for card, d in zip(self.cards, week_days(self.view)):
                card.show_day(self.store.day(d), target, d == self.view, d == today, self.cfg.get("overwork_hours", 1.0))

    def save_geometry(self) -> None:
        geo = bytes(self.saveGeometry().toBase64()).decode()
        if geo != self.cfg.get("window_geometry"):
            self.cfg["window_geometry"] = geo
            self.cfg.save()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "geo_timer"):
            self.geo_timer.start()

    def moveEvent(self, ev):
        super().moveEvent(ev)
        if hasattr(self, "geo_timer"):
            self.geo_timer.start()

    def closeEvent(self, ev):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "TSTime", "Wait for the Flex sync to finish first.")
            ev.ignore()
            return
        self.save_geometry()
        # Unhook the app-wide click filter now: left in place, Qt keeps calling into this
        # Python object while it and the QApplication are torn down, which crashes on Windows.
        QApplication.instance().removeEventFilter(self)
        ev.accept()


def project_slots(cfg: Config) -> int:
    return max(SLOTS_MIN, min(SLOTS_MAX, int(cfg.get("project_slots", 4))))


def _caption(text: str) -> QLabel:
    lab = QLabel(text, objectName="caption")
    lab.setMinimumWidth(60)
    return lab


def _clear_layout(lay) -> None:
    while lay.count():
        item = lay.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            _clear_layout(item.layout())


def load_fonts() -> None:
    """Register every font file in FONTS_DIR and offer its family in Settings.

    Only the first family name of a file is offered: weight files such as
    Dosis-Medium.ttf also report "Dosis Medium", which would clutter the list.
    """
    files = sorted(f for pattern in FONT_FILES for f in FONTS_DIR.glob(pattern))
    found = set()
    for f in files:
        font_id = QFontDatabase.addApplicationFont(str(f))
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        if families:
            found.add(families[0])
        else:
            print(f"TSTime: could not load font {f.name}")
    FONT_CHOICES[1:] = sorted(found, key=str.lower)


def apply_palette(app: QApplication) -> None:
    """Qt palette from the current theme (colors of everything without a style sheet)."""
    app.setStyle("Fusion")
    p = QPalette()
    for role, key in [
        (QPalette.Window, "window"), (QPalette.WindowText, "text"),
        (QPalette.Base, "base"), (QPalette.AlternateBase, "alt_base"),
        (QPalette.Text, "text"), (QPalette.Button, "button"),
        (QPalette.ButtonText, "text"), (QPalette.Highlight, "selection"),
        (QPalette.HighlightedText, "text"), (QPalette.ToolTipBase, "button"),
        (QPalette.ToolTipText, "text"), (QPalette.PlaceholderText, "text_faint"),
        (QPalette.Link, "project"),
    ]:
        p.setColor(role, QColor(T[key]))
    for role in (QPalette.ButtonText, QPalette.Text, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, QColor(T["text_faint"]))
    app.setPalette(p)


def app_icon() -> QIcon:
    icon = QIcon(str(ICONS_DIR / "tstime.svg"))
    for png in sorted(ICONS_DIR.glob("tstime-*.png")):  # crisp small sizes, and no SVG plugin needed
        icon.addFile(str(png))
    return icon


def main() -> None:
    import faulthandler
    import sys
    # pythonw has no console: a hard crash (inside Qt, say) leaves its Python traceback here.
    crash_log = open(data_dir() / "crash.log", "a", encoding="utf-8")
    faulthandler.enable(crash_log, all_threads=True)
    if sys.platform == "win32":
        # Own taskbar identity, so Windows shows TSTime's icon instead of Python's.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TSTime.TSTime")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("TSTime")
    app.setDesktopFileName("tstime")  # Wayland finds the icon through tstime.desktop
    app.setWindowIcon(app_icon())
    load_fonts()
    cfg = Config()
    set_current(load_themes(themes_dir()).get(cfg.get("theme", DEFAULT), BUILTIN[DEFAULT]))
    apply_palette(app)
    apply_font(app, cfg.get("font", "Dosis"))
    store = TimeStore(data_dir() / "timelog.json")
    w = MainWindow(cfg, store, fetch_on_start="--get-from-flex" in sys.argv)
    w.show()
    code = app.exec()
    del w  # destroy the window while the QApplication still exists, not in random order at exit
    sys.exit(code)
