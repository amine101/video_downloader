# interfaces/scheduler_dialog.py
#
# A standalone PyQt6 dialog that lets the user configure per-profile
# automatic update schedules and stores them into each profile's metadata.
#
# Table columns:
#   profile_name, collection, platform, display_name, path, schedule
#
# Schedule format stored into profile metadata (example):
#   "schedule": {
#       "enabled": True,
#       "every_n": 6,
#       "unit": "hours",   # "hours" or "days"
#       "next_run_at": "2025-12-12T12:00:00",
#       "updated_at": "2025-12-12T11:14:03"
#   }
#
# Notes:
# - next_run_at is computed from "now" + interval, then rounded UP to the next whole hour
#   (e.g., 11:00, 12:00).
#
# IMPORTANT:
# - We reuse the canonical scheduling logic from core.scheduler
#   so UI and runtime behavior always match.

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from PyQt6.QtCore import Qt, QModelIndex
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.scheduler import (
    ScheduleConfig,
    compute_next_run_at,
    dt_to_iso,
    now_local_dt,
    schedule_to_display,
)


# -------------------------
# Schedule editor delegate
# -------------------------

class ScheduleEditor(QWidget):
    """
    Inline editor widget for the schedule column.
    """
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)

        self.chk = QCheckBox("On")
        self.spin = QSpinBox()
        self.spin.setMinimum(1)
        self.spin.setMaximum(24 * 365)  # allow up to 365 days or 8760 hours
        self.unit = QComboBox()
        self.unit.addItems(["hours", "days"])

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.chk)
        row.addWidget(QLabel("Every"))
        row.addWidget(self.spin)
        row.addWidget(self.unit)

        row.addStretch(1)
        self.setLayout(row)

        # Disable controls when Off
        self.chk.toggled.connect(self._on_toggled)
        self._on_toggled(self.chk.isChecked())

    def _on_toggled(self, checked: bool):
        self.spin.setEnabled(checked)
        self.unit.setEnabled(checked)

    def set_value(self, cfg: ScheduleConfig):
        self.chk.setChecked(bool(cfg.enabled))
        self.spin.setValue(int(max(1, cfg.every_n)))
        idx = self.unit.findText(cfg.unit)
        self.unit.setCurrentIndex(idx if idx >= 0 else 0)

    def value(self) -> ScheduleConfig:
        return ScheduleConfig(
            enabled=self.chk.isChecked(),
            every_n=self.spin.value(),
            unit=self.unit.currentText(),
        )


class ScheduleDelegate(QStyledItemDelegate):
    """
    Provides an inline editor for the Schedule column (one cell = one config).
    Stores the raw schedule dict into Qt.UserRole for that item.
    """
    def createEditor(self, parent, option, index: QModelIndex):
        return ScheduleEditor(parent)

    def setEditorData(self, editor: QWidget, index: QModelIndex):
        ed: ScheduleEditor = editor  # type: ignore

        table = self._find_table(editor)
        if table is None:
            ed.set_value(ScheduleConfig())
            return

        tw_item = table.item(index.row(), index.column())
        raw = tw_item.data(Qt.ItemDataRole.UserRole) if tw_item else None
        cfg = ScheduleConfig()
        if isinstance(raw, dict):
            cfg = ScheduleConfig.from_meta({"schedule": raw})
        ed.set_value(cfg)

    def setModelData(self, editor: QWidget, model, index: QModelIndex):
        ed: ScheduleEditor = editor  # type: ignore
        cfg = ed.value()

        now = now_local_dt()
        if cfg.enabled:
            next_dt = compute_next_run_at(now, cfg.every_n, cfg.unit)
            cfg.next_run_at = dt_to_iso(next_dt)
        else:
            cfg.next_run_at = None

        cfg.updated_at = dt_to_iso(now)

        table = self._find_table(editor)
        if table is None:
            return

        tw_item = table.item(index.row(), index.column())
        if tw_item is None:
            tw_item = QTableWidgetItem()
            table.setItem(index.row(), index.column(), tw_item)

        tw_item.setData(Qt.ItemDataRole.UserRole, cfg.to_meta_dict())
        tw_item.setText(schedule_to_display(cfg.to_meta_dict()))
        tw_item.setToolTip(self._tooltip_for_cfg(cfg))

    def _tooltip_for_cfg(self, cfg: ScheduleConfig) -> str:
        if not cfg.enabled:
            return "Scheduling is disabled for this profile."
        return (
            f"Enabled: true\n"
            f"Every: {cfg.every_n} {cfg.unit}\n"
            f"Next run (rounded hour): {cfg.next_run_at or '-'}\n"
            f"Updated at: {cfg.updated_at or '-'}"
        )

    def _find_table(self, w: QWidget) -> Optional[QTableWidget]:
        p = w.parent()
        while p is not None:
            if isinstance(p, QTableWidget):
                return p
            p = p.parent()
        return None


# -------------------------
# Main dialog
# -------------------------

class SchedulerDialog(QDialog):
    """
    Task Scheduler / Automation UI.

    Expects a MetadataManager-like object with:
      - get_profiles() -> list of dicts like:
          {"profile_name": str, "meta": dict}
      - get_profile_collection(profile_name) -> str (optional but used if present)
      - get_profile_dir(profile_name) -> str (optional but used if present)
      - load_profile(profile_name) -> dict
      - save_profile(profile_name, meta_dict) -> None
    """
    COL_PROFILE = 0
    COL_COLLECTION = 1
    COL_PLATFORM = 2
    COL_DISPLAY_NAME = 3
    COL_PATH = 4
    COL_SCHEDULE = 5

    def __init__(self, meta_mgr, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.meta_mgr = meta_mgr

        self.setWindowTitle("Task Scheduler")
        self.setMinimumWidth(1100)
        self.setMinimumHeight(520)

        self._init_ui()
        self._load_table()

    def _init_ui(self):
        root = QVBoxLayout()
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)
        self.setLayout(root)

        # Top bar: search + buttons
        top = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter profiles (name / platform / collection / display name / path)…")
        self.search_edit.textChanged.connect(self._apply_filter)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self._load_table)

        self.save_btn = QPushButton("Save changes")
        self.save_btn.clicked.connect(self._save_all)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.close)

        top.addWidget(QLabel("Search:"))
        top.addWidget(self.search_edit, 1)
        top.addWidget(self.refresh_btn)
        top.addWidget(self.save_btn)
        top.addWidget(self.close_btn)
        root.addLayout(top)

        # Table
        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(
            ["profile_name", "collection", "platform", "display_name", "path", "schedule"]
        )
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(self.table.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(self.table.SelectionMode.SingleSelection)

        # Make schedule column editable; others read-only
        self.table.setEditTriggers(
            self.table.EditTrigger.DoubleClicked
            | self.table.EditTrigger.EditKeyPressed
            | self.table.EditTrigger.SelectedClicked
        )

        self.table.setItemDelegateForColumn(self.COL_SCHEDULE, ScheduleDelegate())

        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(True)
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft)

        root.addWidget(self.table, 1)

        hint = QLabel(
            "Scheduling rule: next run time is computed as (now + interval) and rounded up to the next whole hour.\n"
            "This dialog only stores schedule metadata; it does not execute updates by itself."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #777;")
        root.addWidget(hint)

    # -------------------------
    # Data loading & filtering
    # -------------------------

    def _load_table(self):
        self.table.setSortingEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(0)

        try:
            profiles = self.meta_mgr.get_profiles() or []
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to load profiles.\n\n{e}")
            return

        self.table.setRowCount(len(profiles))

        for row, p in enumerate(profiles):
            profile_name = (p or {}).get("profile_name") or ""
            meta = (p or {}).get("meta") or {}

            # collection
            collection = ""
            try:
                if hasattr(self.meta_mgr, "get_profile_collection"):
                    collection = self.meta_mgr.get_profile_collection(profile_name) or ""
                else:
                    collection = meta.get("collection") or ""
            except Exception:
                collection = meta.get("collection") or ""

            platform = meta.get("platform", "") or ""
            display_name = meta.get("display_name", "") or meta.get("profile_id", "") or profile_name

            # path
            path = meta.get("base_path")
            if not path and hasattr(self.meta_mgr, "get_profile_dir"):
                try:
                    path = self.meta_mgr.get_profile_dir(profile_name)
                except Exception:
                    path = ""
            path = path or ""

            cfg = ScheduleConfig.from_meta(meta)

            # For display coherence: if enabled, show a computed next_run_at (does NOT save here)
            now = now_local_dt()
            if cfg.enabled:
                next_dt = compute_next_run_at(now, cfg.every_n, cfg.unit)
                cfg.next_run_at = dt_to_iso(next_dt)

            self._set_item(row, self.COL_PROFILE, profile_name, editable=False)
            self._set_item(row, self.COL_COLLECTION, collection, editable=False)
            self._set_item(row, self.COL_PLATFORM, platform, editable=False)
            self._set_item(row, self.COL_DISPLAY_NAME, display_name, editable=False)
            self._set_item(row, self.COL_PATH, path, editable=False)

            sched_item = QTableWidgetItem(schedule_to_display(cfg.to_meta_dict()))
            sched_item.setData(Qt.ItemDataRole.UserRole, cfg.to_meta_dict())
            sched_item.setToolTip(
                "Double-click to edit.\n"
                f"Enabled: {cfg.enabled}\n"
                f"Every: {cfg.every_n} {cfg.unit}\n"
                f"Next run: {cfg.next_run_at or '-'}"
            )
            sched_item.setFlags(
                Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsEditable
            )
            self.table.setItem(row, self.COL_SCHEDULE, sched_item)

        self.table.setColumnWidth(self.COL_PROFILE, 180)
        self.table.setColumnWidth(self.COL_COLLECTION, 120)
        self.table.setColumnWidth(self.COL_PLATFORM, 100)
        self.table.setColumnWidth(self.COL_DISPLAY_NAME, 200)
        self.table.setColumnWidth(self.COL_PATH, 360)
        self.table.setColumnWidth(self.COL_SCHEDULE, 260)

        self.table.setSortingEnabled(True)
        self._apply_filter(self.search_edit.text())

    def _set_item(self, row: int, col: int, text: str, editable: bool):
        item = QTableWidgetItem(text or "")
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        if col in (self.COL_PATH,):
            item.setToolTip(text or "")
        self.table.setItem(row, col, item)

    def _apply_filter(self, q: str):
        q = (q or "").strip().lower()
        for r in range(self.table.rowCount()):
            if not q:
                self.table.setRowHidden(r, False)
                continue

            parts = []
            for c in range(self.table.columnCount()):
                it = self.table.item(r, c)
                if it is not None:
                    parts.append(it.text().lower())
            hay = " | ".join(parts)

            self.table.setRowHidden(r, q not in hay)

    # -------------------------
    # Saving
    # -------------------------

    def _save_all(self):
        """
        Persist schedule configs from the table into each profile metadata.
        """
        self.table.closePersistentEditor(self.table.currentItem())

        to_save = []
        for r in range(self.table.rowCount()):
            pname_item = self.table.item(r, self.COL_PROFILE)
            sched_item = self.table.item(r, self.COL_SCHEDULE)
            if not pname_item or not sched_item:
                continue

            profile_name = pname_item.text().strip()
            raw = sched_item.data(Qt.ItemDataRole.UserRole)
            if not profile_name or not isinstance(raw, dict):
                continue

            to_save.append((profile_name, raw))

        if not to_save:
            QMessageBox.information(self, "Nothing to save", "No schedules found to save.")
            return

        failures = []
        saved = 0

        for profile_name, sched_dict in to_save:
            try:
                meta = self._load_profile_meta(profile_name) or {}
                meta["schedule"] = sched_dict
                self._save_profile_meta(profile_name, meta)
                saved += 1
            except Exception as e:
                failures.append((profile_name, repr(e)))

        if failures:
            msg = "Some profiles failed to save:\n\n" + "\n".join(
                f"- {p}: {err}" for p, err in failures[:20]
            )
            QMessageBox.warning(self, "Partial failure", msg)
        else:
            QMessageBox.information(self, "Saved", f"Saved schedules for {saved} profiles.")

        self._load_table()

    def _load_profile_meta(self, profile_name: str) -> Dict[str, Any]:
        if hasattr(self.meta_mgr, "load_profile"):
            meta = self.meta_mgr.load_profile(profile_name)
            return meta or {}
        raise RuntimeError("MetadataManager does not support load_profile(profile_name)")

    def _save_profile_meta(self, profile_name: str, meta: Dict[str, Any]):
        return self.meta_mgr.save_profile(profile_name, meta)

