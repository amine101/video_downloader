# interfaces/auth_dialogs.py

import time
import logging

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
)
from core.win_elevate import relaunch_as_admin, is_user_admin
logger = logging.getLogger(__name__)


class LoginManagerDialog(QDialog):
    """
    Simple GUI to manage per-site logins.

    - Shows configured sites and their cookie status (logged in / not logged in).
    - "Open Login Page" opens the site's login URL in the system browser.
    - "Fetch Cookies from Browser" uses SiteAuthManager.collect_cookies_from_browsers
      and SiteAuthManager.save_netscape_cookie_file() to refresh cookies.
    """

    def __init__(self, auth_mgr, parent=None):
        super().__init__(parent)
        self.auth_mgr = auth_mgr

        self.setWindowTitle("Manage Site Logins")
        self.resize(600, 300)

        logger.debug("Initializing LoginManagerDialog")

        layout = QVBoxLayout(self)

        info_label = QLabel(
            "Select a site and click 'Open Login Page' to log in with your default browser.\n"
            "After logging in, click 'Fetch Cookies from Browser' to import cookies for yt-dlp."
        )
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["Site", "Status", "Last updated"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)

        btn_row = QHBoxLayout()

        self.login_btn = QPushButton("Open Login Page")
        self.login_btn.clicked.connect(self.open_login_page)

        self.fetch_btn = QPushButton("Fetch Cookies from Browser")
        self.fetch_btn.clicked.connect(self.fetch_cookies)

        self.delete_btn = QPushButton("Delete Cookies")
        self.delete_btn.clicked.connect(self.delete_cookies)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)

        btn_row.addWidget(self.login_btn)
        btn_row.addWidget(self.fetch_btn)
        btn_row.addWidget(self.delete_btn) 
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._site_ids = []
        self.refresh_table()

    # ---------- table helpers ----------

    def refresh_table(self):
        sites = self.auth_mgr.list_sites()
        self._site_ids = [s["id"] for s in sites]

        logger.debug("Refreshing login manager table with %d site(s)", len(sites))

        self.table.setRowCount(len(sites))
        for row, s in enumerate(sites):
            name_item = QTableWidgetItem(s["name"])

            status_text = "Logged in" if s["logged_in"] else "Not logged in"
            status_item = QTableWidgetItem(status_text)
            if s["logged_in"]:
                status_item.setForeground(Qt.GlobalColor.darkGreen)
            else:
                status_item.setForeground(Qt.GlobalColor.red)

            if s["last_updated"]:
                t = time.strftime("%Y-%m-%d %H:%M", time.localtime(s["last_updated"]))
            else:
                t = "-"

            last_item = QTableWidgetItem(t)

            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, status_item)
            self.table.setItem(row, 2, last_item)

        self.table.resizeColumnsToContents()

    def _current_site_id(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._site_ids):
            logger.debug("No site selected in LoginManagerDialog")
            return None

        site_id = self._site_ids[row]
        logger.debug("Current selected site_id=%s (row=%d)", site_id, row)
        return site_id

    # ---------- actions ----------

    def open_login_page(self):
        site_id = self._current_site_id()
        if not site_id:
            QMessageBox.information(self, "Select site", "Please select a site first.")
            return

        login_url = self.auth_mgr.get_login_url(site_id)
        if not login_url:
            logger.warning("No login URL configured for site_id=%s", site_id)
            QMessageBox.warning(
                self,
                "No login URL",
                f"No login URL configured for '{site_id}'.",
            )
            return

        logger.info("Opening login URL for site_id=%s: %s", site_id, login_url)
        QDesktopServices.openUrl(QUrl(login_url))

        QMessageBox.information(
            self,
            "Login",
            "Your default browser has been opened.\n\n"
            "Please log in there, then return here and click "
            "'Fetch Cookies from Browser'.",
        )


    def fetch_cookies(self):
        site_id = self._current_site_id()
        if not site_id:
            QMessageBox.information(self, "Select site", "Please select a site first.")
            return

        logger.info("Fetching cookies from browsers for site_id=%s", site_id)
        netscape_lines = self.auth_mgr.collect_cookies_from_browsers(site_id)
        if not netscape_lines:
            errors = getattr(self.auth_mgr, "last_cookie_errors", [])
            admin_related = [
                (name, msg) for name, msg in errors
                if "requires admin" in msg.lower()
            ]

            if admin_related:
                detail_lines = "\n".join(
                    f"- {name}: {msg}" for name, msg in admin_related
                )
                logger.warning(
                    "Cookie fetch failed due to admin requirement: %s", detail_lines
                )

                # Ask user if they want to restart the entire app as admin
                mb = QMessageBox(self)
                mb.setIcon(QMessageBox.Icon.Warning)
                mb.setWindowTitle("Administrator rights required")
                mb.setText(
                    "Reading cookies from your default browser requires "
                    "administrator rights.\n\n"
                    "Do you want to restart the application with elevated "
                    "permissions (UAC prompt)?"
                )
                mb.setDetailedText(detail_lines)
                yes_btn = mb.addButton("Restart as administrator", QMessageBox.ButtonRole.AcceptRole)
                no_btn = mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
                mb.setDefaultButton(yes_btn)
                mb.exec()

                if mb.clickedButton() == yes_btn:
                    from core.win_elevate import relaunch_as_admin
                    if relaunch_as_admin():
                        # Current (non-admin) process exits; elevated one will start
                        logger.info("Relaunch as admin requested; exiting current process.")
                        import sys
                        sys.exit(0)
                    else:
                        QMessageBox.critical(
                            self,
                            "Elevation failed",
                            "The application could not be restarted with administrator rights.\n"
                            "You may need to start it manually as administrator."
                        )
                # Either way, nothing more to do here
                return

            # non-admin-related failure as before
            text = (
                "No cookies for this site were found in supported browsers.\n"
                "Make sure you are logged in in at least one of the supported "
                "browsers (Chrome, Firefox, Edge, Brave, Opera, Vivaldi)."
            )
            logger.warning(
                "No cookies found in supported browsers for site_id=%s; errors=%s",
                site_id,
                errors,
            )
            QMessageBox.warning(self, "No cookies found", text)
            return

        # success path as before
        logger.info(
            "Collected %d cookie line(s) from browsers for site_id=%s",
            len(netscape_lines),
            site_id,
        )
        self.auth_mgr.save_netscape_cookie_file(site_id, netscape_lines)

        QMessageBox.information(
            self,
            "Cookies saved",
            "Cookies have been imported from your browser.",
        )
        self.refresh_table()

    def delete_cookies(self):
        site_id = self._current_site_id()
        if not site_id:
            QMessageBox.information(self, "Select site", "Please select a site first.")
            return

        # Optional: show site name in confirmation dialog
        row = self.table.currentRow()
        site_name = (
            self.table.item(row, 0).text()
            if row >= 0 and self.table.item(row, 0)
            else site_id
        )

        logger.info("User requested cookie deletion for site_id=%s", site_id)

        reply = QMessageBox.question(
            self,
            "Delete cookies?",
            (
                f"Do you really want to delete all stored cookies for '{site_name}'?\n\n"
                "This will log you out for downloads until you fetch cookies again."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            logger.debug("Cookie deletion cancelled for site_id=%s", site_id)
            return

        # Call into auth manager
        deleted = False
        try:
            deleted = self.auth_mgr.delete_cookies(site_id)
        except Exception as e:
            logger.exception("delete_cookies failed for site_id=%s: %s", site_id, e)
            QMessageBox.critical(
                self,
                "Deletion failed",
                "An error occurred while deleting the cookies.\n"
                f"Details: {e}",
            )
            return

        if deleted:
            QMessageBox.information(
                self,
                "Cookies deleted",
                f"Stored cookies for '{site_name}' have been deleted.",
            )
        else:
            QMessageBox.information(
                self,
                "No cookies found",
                f"No cookie files were found for '{site_name}'.",
            )

        # Update table to reflect the new status
        self.refresh_table()
