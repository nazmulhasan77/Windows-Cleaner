"""PySide6 GUI for Windows Cleaner.

Python mirror of the macOS Cleaner `ContentView.swift`: a sidebar of
recommendations/categories, a disk-usage header card with a segmented bar,
a searchable list of storage items, and a bottom action bar with a confirm
dialog. Scanning and cleaning run on background threads.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import cleaner
import scanner
from models import (
    CleanOutcome,
    ItemCategory,
    SafetyLevel,
    StorageItem,
    format_bytes,
)

SAFETY_COLORS = {
    SafetyLevel.SAFE: "#2e9e5b",
    SafetyLevel.OPTIONAL: "#e08600",
    SafetyLevel.IMPORTANT: "#2f6fd0",
}
SAFETY_ICONS = {
    SafetyLevel.SAFE: "\U0001F6E1",       # shield
    SafetyLevel.OPTIONAL: "\u26A0",        # warning
    SafetyLevel.IMPORTANT: "\U0001F512",   # lock
}


def _checkmark_url() -> str:
    """Draw a white check glyph once and return a stylesheet-friendly URL.

    Qt's native (Fusion) unchecked indicator is a near-white square that all but
    disappears on a white card, so the checkbox has to be drawn from the
    stylesheet — which means the checked state needs a real image for the tick.
    Rendering it here keeps the executable self-contained (no bundled assets).
    """
    path = os.path.join(tempfile.gettempdir(), "windows-cleaner-check.png")
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#ffffff"))
    pen.setWidthF(4.5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.drawPolyline([QPointF(8, 17), QPointF(14, 23), QPointF(24, 10)])
    painter.end()
    pixmap.save(path)
    return path.replace("\\", "/")


STYLESHEET = """
QMainWindow, QWidget#Root { background: #f4f5f7; }
QLabel { color: #1f2937; background: transparent; }
QFrame#Card {
    background: #ffffff;
    border: 1px solid #e2e4e8;
    border-radius: 12px;
}
QLabel#CardTitle { font-size: 15px; font-weight: 600; color: #1f2937; }
QLabel#CardSubtitle { color: #6b7280; }
QLabel#Path { font-family: Consolas, "Cascadia Mono", monospace; color: #6b7280; }
QLabel#Recommendation { color: #6b7280; }
QLabel#Muted { color: #6b7280; }
QLabel#ScanStatus { color: #4b5563; font-size: 12px; }
QLabel#EmptyState { color: #9aa1ac; font-size: 14px; }
QLabel#Badge { border-radius: 8px; padding: 1px 8px; font-size: 11px; font-weight: 600; }

QListWidget {
    background: #ffffff;
    border: 1px solid #e2e4e8;
    border-radius: 10px;
    outline: 0;
    color: #1f2937;
}
QListWidget::item { color: #1f2937; }
QListWidget#Sidebar { padding: 6px; }
QListWidget#Sidebar::item { padding: 8px 10px; border-radius: 8px; }
QListWidget#Sidebar::item:hover { background: #f3f4f6; }
QListWidget#Sidebar::item:selected {
    background: #e8f0fe;
    color: #1a4fb4;
    border: 1px solid #c7dbfb;
}
QListWidget#ItemList::item { padding: 0px; border-bottom: 1px solid #f0f1f3; }

QPushButton {
    padding: 6px 14px;
    border-radius: 8px;
    border: 1px solid #d5d8dd;
    background: #ffffff;
    color: #1f2937;
}
QPushButton:hover { background: #f0f1f3; }
QPushButton:pressed { background: #e6e8eb; }
QPushButton:disabled { color: #a8adb5; background: #f5f6f7; border-color: #e6e8eb; }
QPushButton#Primary {
    background: #d13438;
    color: #ffffff;
    border: none;
    font-weight: 600;
    padding: 8px 20px;
}
QPushButton#Primary:hover { background: #b72c30; }
QPushButton#Primary:disabled { background: #e8bfc1; color: #ffffff; }

QLineEdit {
    padding: 7px 12px;
    border: 1px solid #d5d8dd;
    border-radius: 8px;
    background: #ffffff;
    color: #1f2937;
    selection-background-color: #2f6fd0;
    selection-color: #ffffff;
}
QLineEdit:focus { border: 1px solid #2f6fd0; }

QCheckBox { color: #1f2937; spacing: 8px; }
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 2px solid #7c8798;
    border-radius: 4px;
    background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #2f6fd0; }
QCheckBox::indicator:checked {
    background: #2f6fd0;
    border-color: #2f6fd0;
    image: url("__CHECK_ICON__");
}
QCheckBox::indicator:checked:hover { background: #2760b8; border-color: #2760b8; }
QCheckBox::indicator:disabled { border-color: #d5d8dd; background: #f5f6f7; }
QCheckBox::indicator:checked:disabled { background: #c3cbd6; border-color: #c3cbd6; }

QProgressBar {
    border: none;
    border-radius: 3px;
    background: #eceef1;
    text-align: center;
}
QProgressBar::chunk { border-radius: 3px; background: #2f6fd0; }

QFrame#BottomBar { background: #ffffff; border-top: 1px solid #e2e4e8; }

QDialog, QMessageBox { background: #ffffff; }
QMessageBox QLabel { color: #1f2937; }
QToolTip { color: #1f2937; background: #ffffff; border: 1px solid #d5d8dd; }
"""


class ScanWorker(QThread):
    scan_finished = Signal(object)
    progress = Signal(int, str)

    def run(self) -> None:  # noqa: D401
        self.scan_finished.emit(scanner.scan_all(self.progress.emit))


class CleanWorker(QThread):
    clean_finished = Signal(object, object)
    progress = Signal(int, str)

    def __init__(self, items: list[StorageItem], use_recycle_bin: bool) -> None:
        super().__init__()
        self._items = items
        self._use_recycle_bin = use_recycle_bin

    def run(self) -> None:
        self.progress.emit(5, "selected items")
        outcome: CleanOutcome = cleaner.clean(self._items, self._use_recycle_bin)
        self.progress.emit(50, "rescanned storage")
        # Re-scan after cleaning, mapping its 0-100 to the 50-100 stretch here.
        updated = scanner.scan_all(lambda pct, msg: self.progress.emit(50 + pct // 2, msg))
        self.clean_finished.emit(outcome, updated)


class SegmentedBar(QWidget):
    """Colored usage bar: safe (green), optional (orange), important (blue)."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(12)
        self._segments: list[tuple[float, QColor]] = []

    def set_segments(self, segments: list[tuple[float, QColor]]) -> None:
        self._segments = segments
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.fillPath(path, QColor(0, 0, 0, 26))
        painter.setClipPath(path)
        x = 0.0
        for frac, color in self._segments:
            width = rect.width() * frac
            if width <= 0:
                continue
            painter.fillRect(QRectF(x, 0, width + 1, rect.height()), color)
            x += width
        painter.end()


class ItemRow(QWidget):
    toggled = Signal(str)
    reveal = Signal(str)

    def __init__(self, item: StorageItem) -> None:
        super().__init__()
        self.item = item
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(10)

        if item.action.is_cleanable:
            self.checkbox = QCheckBox()
            self.checkbox.setChecked(item.is_selected)
            self.checkbox.toggled.connect(lambda _: self.toggled.emit(item.id))
        else:
            self.checkbox = QLabel("\U0001F512")
            self.checkbox.setFixedWidth(20)
            self.checkbox.setToolTip(item.action.reason or "Inspect only")
        layout.addWidget(self.checkbox, 0, Qt.AlignTop)

        icon = QLabel(item.category.icon)
        icon.setFixedWidth(26)
        icon.setStyleSheet(f"font-size: 16px; color: {SAFETY_COLORS[item.safety]};")
        layout.addWidget(icon, 0, Qt.AlignTop)

        middle = QVBoxLayout()
        middle.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        name = QLabel(item.name)
        name.setStyleSheet("font-weight: 600;")
        title_row.addWidget(name)

        badge = QLabel(item.safety.value)
        badge.setObjectName("Badge")
        color = SAFETY_COLORS[item.safety]
        badge.setStyleSheet(
            f"background: {color}22; color: {color}; border-radius: 8px; "
            "padding: 1px 8px; font-size: 11px; font-weight: 600;"
        )
        title_row.addWidget(badge)

        if item.action.requires_admin:
            admin = QLabel("Admin")
            admin.setObjectName("Badge")
            admin.setStyleSheet(
                "background: #00000014; color: #6b7280; border-radius: 8px; "
                "padding: 1px 8px; font-size: 11px;"
            )
            title_row.addWidget(admin)

        title_row.addStretch(1)
        middle.addLayout(title_row)

        path = QLabel(item.path)
        path.setObjectName("Path")
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        middle.addWidget(path)

        rec = QLabel(item.display_recommendation())
        rec.setObjectName("Recommendation")
        rec.setWordWrap(True)
        middle.addWidget(rec)

        layout.addLayout(middle, 1)

        right = QVBoxLayout()
        size = QLabel(format_bytes(item.size_bytes))
        size.setStyleSheet("font-weight: 600;")
        size.setAlignment(Qt.AlignRight)
        right.addWidget(size)

        reveal_btn = QPushButton("Open Folder")
        reveal_btn.clicked.connect(lambda: self.reveal.emit(item.path))
        right.addWidget(reveal_btn)
        right.addStretch(1)
        layout.addLayout(right, 0)


class ConfirmDialog(QDialog):
    def __init__(self, items: list[StorageItem], use_recycle_bin: bool, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Confirm Cleanup")
        self.setMinimumWidth(520)
        total = sum(i.size_bytes for i in items)

        layout = QVBoxLayout(self)
        header = QLabel(f"Selected {len(items)} item(s) totaling {format_bytes(total)}")
        header.setStyleSheet("font-size: 15px; font-weight: 600;")
        layout.addWidget(header)

        listing = QListWidget()
        for item in items:
            entry = QListWidgetItem(f"{item.name}    —    {item.safety.value}    —    {format_bytes(item.size_bytes)}")
            listing.addItem(entry)
        listing.setSelectionMode(QAbstractItemView.NoSelection)
        layout.addWidget(listing)

        note = QLabel(
            "Items will be moved to the Recycle Bin."
            if use_recycle_bin
            else "Selected items will be deleted permanently."
        )
        note.setObjectName("Muted")
        layout.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        confirm = QPushButton("Delete Now")
        confirm.setObjectName("Primary")
        confirm.clicked.connect(self.accept)
        buttons.addWidget(confirm)
        layout.addLayout(buttons)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Windows Cleaner — Storage Manager")
        self.resize(1040, 700)
        self.setStyleSheet(STYLESHEET.replace("__CHECK_ICON__", _checkmark_url()))

        self.items: list[StorageItem] = []
        self.blocked_paths: list[str] = []
        self.summary = scanner.DiskSummary()
        self.filter_key: tuple = ("all", None)
        self.search_text = ""
        self.is_scanning = False
        self.is_cleaning = False
        self._scan_worker: ScanWorker | None = None
        self._clean_worker: CleanWorker | None = None

        # Live progress state (driven by the workers + a small animation timer).
        self._progress_verb = "Scanning"
        self._progress_step = "storage"
        self._progress_percent = 0
        self._progress_tick = 0
        self._progress_started = 0.0
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(250)
        self._progress_timer.timeout.connect(self._on_progress_tick)

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(12)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(252)
        self.sidebar.currentRowChanged.connect(self._on_filter_changed)
        outer.addWidget(self.sidebar)

        right = QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(self._build_header_card())

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(False)
        right.addWidget(self.status_label)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search folder, app, or path...")
        self.search.textChanged.connect(self._on_search)
        right.addWidget(self.search)

        self.item_list = QListWidget()
        self.item_list.setObjectName("ItemList")
        self.item_list.setSelectionMode(QAbstractItemView.NoSelection)
        right.addWidget(self.item_list, 1)

        right.addWidget(self._build_bottom_bar())
        outer.addLayout(right, 1)

        self.rescan()

    # -- Header -----------------------------------------------------------

    def _build_header_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        info = QVBoxLayout()
        info.setSpacing(2)
        self.disk_title = QLabel(f"{scanner.SYSTEM_DRIVE.rstrip(chr(92))} Drive")
        self.disk_title.setObjectName("CardTitle")
        info.addWidget(self.disk_title)
        self.disk_subtitle = QLabel("Scanning storage...")
        self.disk_subtitle.setObjectName("CardSubtitle")
        info.addWidget(self.disk_subtitle)
        top.addLayout(info)
        top.addStretch(1)

        self.select_safe_btn = QPushButton("Select All Safe")
        self.select_safe_btn.clicked.connect(self.select_all_safe)
        self.deselect_btn = QPushButton("Deselect All")
        self.deselect_btn.clicked.connect(self.deselect_all)
        self.rescan_btn = QPushButton("Rescan")
        self.rescan_btn.clicked.connect(self.rescan)
        for btn in (self.select_safe_btn, self.deselect_btn, self.rescan_btn):
            top.addWidget(btn)
        layout.addLayout(top)

        # Live scan/clean progress — hidden until work starts, so the header
        # never looks frozen while a large cache is being walked.
        self.progress_box = QWidget()
        progress_layout = QVBoxLayout(self.progress_box)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(7)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("ScanStatus")
        progress_layout.addWidget(self.progress_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        progress_layout.addWidget(self.progress_bar)
        self.progress_box.setVisible(False)
        layout.addWidget(self.progress_box)

        self.bar = SegmentedBar()
        layout.addWidget(self.bar)

        legend = QHBoxLayout()
        legend.setSpacing(16)
        self.legend_safe = self._legend_label(SafetyLevel.SAFE)
        self.legend_optional = self._legend_label(SafetyLevel.OPTIONAL)
        self.legend_important = self._legend_label(SafetyLevel.IMPORTANT)
        legend.addWidget(self.legend_safe)
        legend.addWidget(self.legend_optional)
        legend.addWidget(self.legend_important)
        legend.addStretch(1)
        layout.addLayout(legend)

        return card

    def _legend_label(self, level: SafetyLevel) -> QLabel:
        label = QLabel()
        label.setObjectName("Muted")
        label.setStyleSheet(f"color: {SAFETY_COLORS[level]};")
        return label

    def _build_bottom_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("BottomBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 10, 14, 10)

        info = QVBoxLayout()
        info.setSpacing(2)
        self.selected_label = QLabel("Selected: 0 item(s)  •  0 B")
        self.selected_label.setStyleSheet("font-weight: 600;")
        info.addWidget(self.selected_label)
        self.filter_label = QLabel("All Storage")
        self.filter_label.setObjectName("Muted")
        info.addWidget(self.filter_label)
        layout.addLayout(info)
        layout.addStretch(1)

        self.recycle_checkbox = QCheckBox("Move to Recycle Bin (instead of permanent delete)")
        self.recycle_checkbox.setChecked(True)
        layout.addWidget(self.recycle_checkbox)

        self.clean_btn = QPushButton("Clean Selected")
        self.clean_btn.setObjectName("Primary")
        self.clean_btn.clicked.connect(self.request_clean)
        self.clean_btn.setEnabled(False)
        layout.addWidget(self.clean_btn)
        return bar

    # -- Progress ---------------------------------------------------------

    def _begin_progress(self, verb: str, step: str) -> None:
        self._progress_verb = verb
        self._progress_step = step
        self._progress_percent = 0
        self._progress_tick = 0
        self._progress_started = time.monotonic()
        self.progress_bar.setValue(0)
        self.progress_box.setVisible(True)
        self._progress_timer.start()
        self._render_progress()

    def _end_progress(self) -> None:
        self._progress_timer.stop()
        self.progress_box.setVisible(False)

    def _on_progress(self, percent: int, message: str) -> None:
        self._progress_percent = max(0, min(100, percent))
        self._progress_step = message
        self.progress_bar.setValue(self._progress_percent)
        self._render_progress()

    def _on_progress_tick(self) -> None:
        self._progress_tick += 1
        self._render_progress()

    def _render_progress(self) -> None:
        dots = "." * ((self._progress_tick % 3) + 1)
        elapsed = int(time.monotonic() - self._progress_started)
        clock = f"{elapsed // 60}m {elapsed % 60:02d}s" if elapsed >= 60 else f"{elapsed}s"
        self.progress_label.setText(
            f"{self._progress_verb} {self._progress_step}{dots}"
            f"    {self._progress_percent}%    elapsed {clock}"
        )

    # -- Scanning ---------------------------------------------------------

    def rescan(self) -> None:
        if self.is_scanning or self.is_cleaning:
            return
        self.is_scanning = True
        self.rescan_btn.setEnabled(False)
        self.disk_subtitle.setText("Scanning storage...")
        self._begin_progress("Scanning", "storage")
        self._scan_worker = ScanWorker()
        self._scan_worker.progress.connect(self._on_progress)
        self._scan_worker.scan_finished.connect(self._on_scan_finished)
        self._scan_worker.start()

    def _on_scan_finished(self, result) -> None:
        self._end_progress()
        self.summary = result.summary
        self.items = result.items
        self.blocked_paths = result.blocked_paths
        self.is_scanning = False
        self.rescan_btn.setEnabled(True)
        self._update_header()
        self._rebuild_sidebar()
        self._refresh_list()

    def _update_header(self) -> None:
        s = self.summary
        if s.total_bytes > 0:
            self.disk_subtitle.setText(
                f"{format_bytes(s.used_bytes)} used of {format_bytes(s.total_bytes)}  •  "
                f"{format_bytes(s.free_bytes)} available"
            )
        else:
            self.disk_subtitle.setText("Storage information unavailable")

        total = max(s.total_bytes, 1)
        safe = sum(i.size_bytes for i in self.items if i.safety is SafetyLevel.SAFE)
        optional = sum(i.size_bytes for i in self.items if i.safety is SafetyLevel.OPTIONAL)
        important = sum(i.size_bytes for i in self.items if i.safety is SafetyLevel.IMPORTANT)
        used = s.used_fraction
        other = max(0.0, used - (safe + optional + important) / total)
        self.bar.set_segments([
            (safe / total, QColor(SAFETY_COLORS[SafetyLevel.SAFE])),
            (optional / total, QColor(SAFETY_COLORS[SafetyLevel.OPTIONAL])),
            (important / total, QColor(SAFETY_COLORS[SafetyLevel.IMPORTANT])),
            (other, QColor(150, 150, 150, 160)),
        ])
        self.legend_safe.setText(f"Safe to Clean ({format_bytes(safe)})")
        self.legend_optional.setText(f"Optional / Review ({format_bytes(optional)})")
        self.legend_important.setText(f"Important / Keep ({format_bytes(important)})")

    def _rebuild_sidebar(self) -> None:
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        self._sidebar_keys = []

        def add(text: str, key, header: bool = False) -> None:
            entry = QListWidgetItem(text)
            if header:
                entry.setFlags(Qt.ItemFlag.NoItemFlags)
                entry.setForeground(QColor("#9aa1ac"))
                font = entry.font()
                font.setBold(True)
                font.setPointSize(max(7, font.pointSize() - 1))
                entry.setFont(font)
            else:
                entry.setForeground(QColor("#1f2937"))
                entry.setToolTip(text)
            self.sidebar.addItem(entry)
            self._sidebar_keys.append(key)

        add(f"All Storage    {format_bytes(sum(i.size_bytes for i in self.items))}", ("all", None))
        add("RECOMMENDATIONS", None, header=True)
        for level in SafetyLevel:
            total = sum(i.size_bytes for i in self.items if i.safety is level)
            add(f"{SAFETY_ICONS[level]}  {level.value}    {format_bytes(total)}", ("safety", level))
        add("CATEGORIES", None, header=True)
        for cat in ItemCategory:
            total = sum(i.size_bytes for i in self.items if i.category is cat)
            if total > 0:
                add(f"{cat.icon}  {cat.value}    {format_bytes(total)}", ("category", cat))

        self.sidebar.blockSignals(False)
        self.sidebar.setCurrentRow(0)
        self.filter_key = ("all", None)
        self.filter_label.setText(self._filter_title(self.filter_key))

    def _on_filter_changed(self, row: int) -> None:
        if row < 0 or row >= len(getattr(self, "_sidebar_keys", [])):
            return
        key = self._sidebar_keys[row]
        if key is None:
            # Section header — not selectable, ignore.
            return
        self.filter_key = key
        self._refresh_list()

    def _filter_title(self, key: tuple) -> str:
        kind, value = key
        if kind == "all":
            return "All Storage"
        if kind == "safety":
            return value.value
        return value.value

    def _on_search(self, text: str) -> None:
        self.search_text = text.strip().lower()
        self._refresh_list()

    # -- Item list --------------------------------------------------------

    def _filtered_items(self) -> list[StorageItem]:
        kind, value = self.filter_key
        result = []
        for item in self.items:
            if kind == "safety" and item.safety is not value:
                continue
            if kind == "category" and item.category is not value:
                continue
            if self.search_text:
                haystack = f"{item.name} {item.path} {item.recommendation}".lower()
                if self.search_text not in haystack:
                    continue
            result.append(item)
        return result

    def _refresh_list(self) -> None:
        self.item_list.clear()
        rows = self._filtered_items()
        title = self._filter_title(self.filter_key)
        self.filter_label.setText(f"{title}  ·  {len(rows)} item(s)")

        if not rows:
            entry = QListWidgetItem(self.item_list)
            empty = QLabel("Nothing to show here.\nTry another category or clear the search.")
            empty.setObjectName("EmptyState")
            empty.setAlignment(Qt.AlignCenter)
            entry.setSizeHint(QSize(0, 80))
            self.item_list.addItem(entry)
            self.item_list.setItemWidget(entry, empty)
            self._update_selection_ui()
            return

        for item in rows:
            row = ItemRow(item)
            row.toggled.connect(self._on_toggle)
            row.reveal.connect(self.reveal_in_explorer)
            entry = QListWidgetItem(self.item_list)
            entry.setSizeHint(row.sizeHint())
            self.item_list.addItem(entry)
            self.item_list.setItemWidget(entry, row)
        self._update_selection_ui()

    def _on_toggle(self, item_id: str) -> None:
        for item in self.items:
            if item.id == item_id:
                if item.action.is_cleanable:
                    item.is_selected = not item.is_selected
                break
        self._update_selection_ui()

    def select_all_safe(self) -> None:
        for item in self.items:
            if item.safety is SafetyLevel.SAFE and item.action.is_cleanable:
                item.is_selected = True
        self._refresh_list()

    def deselect_all(self) -> None:
        for item in self.items:
            item.is_selected = False
        self._refresh_list()

    def _selected_items(self) -> list[StorageItem]:
        return [i for i in self.items if i.is_selected and i.action.is_cleanable]

    def _update_selection_ui(self) -> None:
        selected = self._selected_items()
        total = sum(i.size_bytes for i in selected)
        self.selected_label.setText(f"Selected: {len(selected)} item(s)  •  {format_bytes(total)}")
        self.clean_btn.setEnabled(bool(selected) and not self.is_cleaning and not self.is_scanning)

    # -- Cleaning ---------------------------------------------------------

    def request_clean(self) -> None:
        selected = self._selected_items()
        if not selected:
            return

        browsers = set()
        for item in selected:
            if item.requires_browser_quit:
                if "Edge" in item.name:
                    browsers.add("msedge.exe")
                elif "Chrome" in item.name:
                    browsers.add("chrome.exe")

        running = [b for b in browsers if cleaner.is_browser_running(b)]
        if running:
            answer = QMessageBox.question(
                self,
                "Close Browser?",
                f"{', '.join(running)} is running. Close it so its caches can be cleaned "
                "safely without corrupting active tabs.\n\nYes = close and continue, "
                "No = skip browser items, Cancel = abort.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            )
            if answer == QMessageBox.Cancel:
                return
            if answer == QMessageBox.Yes:
                for exe in running:
                    cleaner.quit_browser(exe)
            else:
                for item in self.items:
                    if item.requires_browser_quit:
                        item.is_selected = False
                selected = self._selected_items()
                if not selected:
                    self._refresh_list()
                    return

        use_recycle = self.recycle_checkbox.isChecked()
        dialog = ConfirmDialog(selected, use_recycle, self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._execute_clean(selected, use_recycle)

    def _execute_clean(self, items: list[StorageItem], use_recycle_bin: bool) -> None:
        self.is_cleaning = True
        self.clean_btn.setEnabled(False)
        self.clean_btn.setText("Cleaning...")
        self.status_label.setVisible(False)
        self._begin_progress("Working on", "selected items")
        self._clean_worker = CleanWorker(items, use_recycle_bin)
        self._clean_worker.progress.connect(self._on_progress)
        self._clean_worker.clean_finished.connect(self._on_clean_finished)
        self._clean_worker.start()

    def _on_clean_finished(self, outcome: CleanOutcome, result) -> None:
        self._end_progress()
        self.is_cleaning = False
        self.clean_btn.setText("Clean Selected")
        self.summary = result.summary
        self.items = result.items
        self.blocked_paths = result.blocked_paths
        self._update_header()
        self._rebuild_sidebar()
        self._refresh_list()

        if outcome.failed:
            first = outcome.failed[0]
            text = (
                f"Cleaned {len(outcome.succeeded)} item(s) "
                f"({format_bytes(outcome.reclaimed_bytes)}); "
                f"{len(outcome.failed)} skipped — {first[0]}: {first[1]}"
            )
            self.status_label.setStyleSheet(
                "background: #fdefef; color: #9b1c1c; border-radius: 8px; padding: 8px;"
            )
        else:
            text = (
                f"Cleaned {len(outcome.succeeded)} item(s) — "
                f"freed {format_bytes(outcome.reclaimed_bytes)}."
            )
            self.status_label.setStyleSheet(
                "background: #e9f7ef; color: #1b5e20; border-radius: 8px; padding: 8px;"
            )
        self.status_label.setText(text)
        self.status_label.setVisible(True)

    def closeEvent(self, event) -> None:  # noqa: N802
        """Stop background workers so closing mid-scan never crashes Qt."""
        self._progress_timer.stop()
        for worker in (self._scan_worker, self._clean_worker):
            if worker is None or not worker.isRunning():
                continue
            worker.requestInterruption()
            if not worker.wait(3000):
                worker.terminate()
                worker.wait(1000)
        super().closeEvent(event)

    def reveal_in_explorer(self, path: str) -> None:
        target = path if os.path.isdir(path) else os.path.dirname(path)
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError:
            try:
                os.startfile(target)  # type: ignore[attr-defined]
            except OSError:
                pass
