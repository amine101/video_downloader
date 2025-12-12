# interfaces/ghost_profiles_dialog.py

from __future__ import annotations

from typing import List, Dict, Any, Optional

from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QAbstractItemView,
)
from PyQt6.QtCore import pyqtSignal, Qt


class GhostProfilesDialog(QDialog):
    """
    Lists ghost profiles and lets the user restore:
      - selected rows
      - or all rows

    Expected ghost dict shape (from your MetadataManager.discover_ghost_profiles()):
        {
          "path": "...",
          "metadata_path": "...",
          "profile_name": "...",
          "collection": "...",
          "display_name": "...",
          "platform": "...",
          "created_at": "..."
        }
    """

    restored = pyqtSignal(dict)  # emits the restore report

    def __init__(self, meta_mgr, ghosts: List[Dict[str, Any]], parent=None):
        super().__init__(parent)
        self.meta_mgr = meta_mgr
        self.ghosts: List[Dict[str, Any]] = list(ghosts or [])

        self.setWindowTitle("Ghost Profiles")
        self.resize(980, 520)

        self._init_ui()
        self._populate_table()

    def _init_ui(self):
        root = QVBoxLayout()
        self.setLayout(root)

        self.info_label = QLabel(
            "These profiles exist on disk (found via _metadata.json) but are not registered in root metadata.\n"
            "Select one or more rows and restore them, or restore everything."
        )
        root.addWidget(self.info_label)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(
            ["Profile Name", "Collection", "Platform", "Created At", "Display Name", "Path"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table)

        btns = QHBoxLayout()

        self.refresh_btn = QPushButton("Rescan")
        self.refresh_btn.clicked.connect(self.rescan)

        self.restore_selected_btn = QPushButton("Restore Selected")
        self.restore_selected_btn.clicked.connect(self.restore_selected)

        self.restore_all_btn = QPushButton("Restore All")
        self.restore_all_btn.clicked.connect(self.restore_all)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.close)

        btns.addWidget(self.refresh_btn)
        btns.addStretch(1)
        btns.addWidget(self.restore_selected_btn)
        btns.addWidget(self.restore_all_btn)
        btns.addWidget(self.close_btn)

        root.addLayout(btns)

    def _populate_table(self):
        self.table.setRowCount(0)

        for g in self.ghosts:
            row = self.table.rowCount()
            self.table.insertRow(row)

            def _it(val: Optional[str]) -> QTableWidgetItem:
                item = QTableWidgetItem("" if val is None else str(val))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                return item

            self.table.setItem(row, 0, _it(g.get("profile_name")))
            self.table.setItem(row, 1, _it(g.get("collection")))
            self.table.setItem(row, 2, _it(g.get("platform")))
            self.table.setItem(row, 3, _it(g.get("created_at")))
            self.table.setItem(row, 4, _it(g.get("display_name")))
            self.table.setItem(row, 5, _it(g.get("path")))

        self.table.resizeColumnsToContents()

    def rescan(self):
        try:
            self.ghosts = list(self.meta_mgr.discover_ghost_profiles() or [])
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to discover ghost profiles.\n\n{e}")
            return

        if not self.ghosts:
            QMessageBox.information(self, "No ghosts", "No ghost profiles found.")
        self._populate_table()

    def _selected_ghosts(self) -> List[Dict[str, Any]]:
        rows = {idx.row() for idx in self.table.selectionModel().selectedRows()}
        out: List[Dict[str, Any]] = []
        for r in sorted(rows):
            if 0 <= r < len(self.ghosts):
                out.append(self.ghosts[r])
        return out

    def restore_selected(self):
        selected = self._selected_ghosts()
        if not selected:
            QMessageBox.information(self, "Nothing selected", "Select one or more ghost profiles first.")
            return

        report = self._restore(selected)
        if report is None:
            return

        self.restored.emit(report)
        self._prune_restored_from_table(report)
        self._show_report(report)

    def restore_all(self):
        if not self.ghosts:
            QMessageBox.information(self, "Nothing to restore", "No ghost profiles available.")
            return

        mb = QMessageBox(self)
        mb.setIcon(QMessageBox.Icon.Question)
        mb.setWindowTitle("Restore all ghosts")
        mb.setText(f"Restore all ghost profiles? ({len(self.ghosts)} items)")
        yes_btn = mb.addButton("Restore All", QMessageBox.ButtonRole.AcceptRole)
        mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        mb.setDefaultButton(yes_btn)
        mb.exec()
        if mb.clickedButton() != yes_btn:
            return

        report = self._restore(list(self.ghosts))
        if report is None:
            return

        self.restored.emit(report)
        self._prune_restored_from_table(report)
        self._show_report(report)

    def _restore(self, ghosts: List[Dict[str, Any]]) -> Optional[dict]:
        try:
            report = self.meta_mgr.restore_ghost_profiles(ghosts)
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to restore ghost profiles.\n\n{e}")
            return None
        return report or {"restored": [], "skipped": []}

    def _prune_restored_from_table(self, report: dict):
        """
        Remove restored rows from our internal list + table.
        We match by 'path' because profile_name may be auto-renamed on restore.
        """
        restored = report.get("restored") or []
        restored_paths = {r.get("path") for r in restored if r.get("path")}

        if not restored_paths:
            return

        new_ghosts = [g for g in self.ghosts if g.get("path") not in restored_paths]
        self.ghosts = new_ghosts
        self._populate_table()

    def _show_report(self, report: dict):
        restored = report.get("restored") or []
        skipped = report.get("skipped") or []

        msg_lines = [
            f"Restored: {len(restored)}",
            f"Skipped:  {len(skipped)}",
        ]
        if skipped:
            msg_lines.append("")
            msg_lines.append("First skipped items:")
            for s in skipped[:5]:
                msg_lines.append(f" - {s.get('reason')}")

        QMessageBox.information(self, "Restore report", "\n".join(msg_lines))
