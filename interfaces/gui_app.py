# gui_app.py  

import os
import sys

from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QLabel,
    QPushButton,
    QLineEdit,
    QFileDialog,
    QMessageBox,
    QScrollArea,
    QGridLayout,
    QVBoxLayout,
    QHBoxLayout,
    QFrame,
    QToolButton,
    QMenu,
    QPlainTextEdit,
    QProgressDialog,
    QProgressBar,
    QSplitter,
    QComboBox,
    QGraphicsOpacityEffect,
    QTabWidget,
    QInputDialog,
)
from PyQt6.QtGui import QPixmap, QAction, QGuiApplication, QActionGroup
from PyQt6.QtCore import Qt, QObject, pyqtSignal, QThread, QTimer  # NEW: QTimer

from core.downloader import VideoDownloader
from core.metadata_manager import MetadataManager
from core.utils import open_folder, open_path, ensure_dir
from core.config import load_config, set_download_root, CONFIG_PATH, save_config, set_default_theme

from core.scheduler import Scheduler  # NEW: core scheduler
from interfaces.scheduler_dialog import SchedulerDialog  # NEW: dialog integration

from interfaces.grid_manager import GridManager
from interfaces.auth_dialogs import LoginManagerDialog
from interfaces.ghost_profiles_dialog import GhostProfilesDialog


APP_CONFIG = load_config()


def _maybe_clear_metadata_in_folder(folder):
    """
    If user chooses to override existing metadata, we remove:
    - root metadata file
    - all profile metadata files (but keep videos).
    """
    cfg = load_config()
    root_meta_name = cfg["paths"]["root_metadata_filename"]
    profile_meta_name = cfg["paths"]["profile_metadata_filename"]

    root_meta_path = os.path.join(folder, root_meta_name)
    if os.path.isfile(root_meta_path):
        try:
            os.remove(root_meta_path)
        except Exception:
            pass

    for dirpath, dirnames, filenames in os.walk(folder):
        if profile_meta_name in filenames:
            try:
                os.remove(os.path.join(dirpath, profile_meta_name))
            except Exception:
                pass


def choose_initial_download_root():
    """
    Decide initial download root, using YAML config.

    - If ask_download_root_on_start is True, ask user once then store choice.
    - If the chosen folder already contains root metadata, ask whether to keep
      it or override (clear metadata files).
    """
    cfg = load_config()
    dr = cfg["paths"]["download_root"]
    ask = cfg["paths"].get("ask_download_root_on_start", True)
    root_meta_name = cfg["paths"]["root_metadata_filename"]

    if not ask:
        ensure_dir(dr)
        return dr

    app = QApplication.instance()
    created_app = False
    if app is None:
        app = QApplication(sys.argv)
        created_app = True

    chosen = QFileDialog.getExistingDirectory(
        None,
        "Select default parent folder for video downloads",
        dr,
    )
    if not chosen:
        chosen = dr

    chosen = os.path.abspath(chosen)
    ensure_dir(chosen)

    root_meta_path = os.path.join(chosen, root_meta_name)
    if os.path.isfile(root_meta_path):
        mb = QMessageBox()
        mb.setIcon(QMessageBox.Icon.Question)
        mb.setWindowTitle("Existing metadata found")
        mb.setText(
            "The selected folder already contains metadata.\n\n"
            "Do you want to KEEP the existing metadata, or OVERRIDE it with an empty one?\n"
            "(Override removes metadata files but keeps video files.)"
        )
        keep_btn = mb.addButton("Keep metadata", QMessageBox.ButtonRole.AcceptRole)
        override_btn = mb.addButton("Override (clear metadata)", QMessageBox.ButtonRole.DestructiveRole)
        mb.setDefaultButton(keep_btn)
        mb.exec()

        if mb.clickedButton() == override_btn:
            _maybe_clear_metadata_in_folder(chosen)

    set_download_root(chosen)

    if created_app:
        app.quit()

    return chosen


class DownloadWorker(QObject):
    progress = pyqtSignal(str, int, int, str)
    log = pyqtSignal(str)
    finished = pyqtSignal(int, int)

    def __init__(self, downloader, url):
        super().__init__()
        self.downloader = downloader
        self.url = url
        self._cancel_requested = False

    def cancel(self):
        """Request cancellation of the running job."""
        self._cancel_requested = True
        self.downloader.request_cancel()

    def _progress_cb(self, stage, current, total, message):
        self.progress.emit(stage, current, total, message)

    def _log_cb(self, message):
        self.log.emit(message)

    def run(self):
        downloaded, total = self.downloader.refresh_user(
            self.url,
            progress_cb=self._progress_cb,
            log_cb=self._log_cb,
        )
        self.finished.emit(downloaded, total)


class CollapsibleSection(QWidget):
    """
    Header (toggle button) always stays at top of its area.
    Content scrolls/expands below, so titles remain pinned visually.
    """

    def __init__(self, title, content_widget, parent=None):
        super(CollapsibleSection, self).__init__(parent)
        self.content_widget = content_widget

        self.toggle_button = QToolButton()
        self.toggle_button.setStyleSheet("QToolButton { border: none; font-weight: bold; }")
        self.toggle_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.toggle_button.setArrowType(Qt.ArrowType.DownArrow)
        self.toggle_button.setText(title)
        self.toggle_button.setCheckable(True)
        self.toggle_button.setChecked(True)
        self.toggle_button.clicked.connect(self.on_toggled)

        layout = QVBoxLayout()
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        layout.addWidget(self.toggle_button)
        layout.addWidget(self.content_widget)
        self.setLayout(layout)

    def on_toggled(self, checked):
        self.content_widget.setVisible(checked)
        self.toggle_button.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )


class ProfileSectionWidget(QFrame):
    """
    One profile section in the grid.
    """

    def __init__(
        self,
        main_window,
        profile_name,
        meta,
        videos,
        expanded=False,
        orientation="horizontal",
        collection=None,
        parent=None,
    ):
        super(ProfileSectionWidget, self).__init__(parent)
        self.main_window = main_window
        self.profile_name = profile_name
        self.meta = meta or {}
        self.videos = videos
        self.expanded = bool(expanded)
        self.orientation = orientation

        self.collection = (
            collection
            or self.meta.get("collection")
            or getattr(self.main_window.meta_mgr, "default_collection", "default")
        )

        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout()
        layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.setLayout(layout)

        header_layout = QHBoxLayout()
        profile_id = self.meta.get("profile_id") or self.profile_name
        platform = self.meta.get("platform", "unknown")
        count = len(self.videos)

        title_label = QLabel(f"{profile_id}  ({platform})")
        title_label.setStyleSheet("font-weight: bold;")

        self.count_label = QLabel(f"{count} videos")

        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.collection_label = QLabel(f"Collection: {self.collection}")
        self.collection_button = QPushButton("Change")
        self.collection_button.setFixedWidth(80)
        self.collection_button.clicked.connect(self.change_collection_clicked)

        self.update_button = QPushButton("Update")
        self.update_button.setFixedWidth(80)
        self.update_button.clicked.connect(self.update_profile_clicked)

        self.move_button = QPushButton("Move")
        self.move_button.setFixedWidth(70)
        self.move_button.clicked.connect(self.move_profile_clicked)

        self.toggle_button = QPushButton("Show all" if not self.expanded else "Show less")
        self.toggle_button.setFixedWidth(90)
        self.toggle_button.clicked.connect(self.toggle_expanded)

        self.actions_btn = QToolButton()
        self.actions_btn.setText("⋮")
        self.actions_btn.setFixedWidth(32)
        self.actions_btn.setToolTip("Profile actions")
        self.actions_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        menu = QMenu(self.actions_btn)

        act_fix_profile = QAction("Fix thumbnails for this profile", menu)
        act_fix_profile.triggered.connect(self.fix_profile_thumbnails)
        menu.addAction(act_fix_profile)

        menu.addSeparator()

        act_remove = QAction("Remove profile from app (keep folder)", menu)
        act_remove.triggered.connect(self.remove_profile_keep_folder)
        menu.addAction(act_remove)

        act_delete = QAction("Delete profile folder (remove from app + delete files)", menu)
        act_delete.triggered.connect(self.delete_profile_with_folder)
        menu.addAction(act_delete)

        self.actions_btn.setMenu(menu)

        header_layout.addWidget(title_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.status_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.count_label)
        header_layout.addWidget(self.collection_label)
        header_layout.addWidget(self.collection_button)
        header_layout.addWidget(self.update_button)
        header_layout.addWidget(self.move_button)
        header_layout.addWidget(self.toggle_button)
        header_layout.addWidget(self.actions_btn)

        layout.addLayout(header_layout)

        self.tiles_container = QWidget()
        self.tiles_layout = QGridLayout()
        self.tiles_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.tiles_container.setLayout(self.tiles_layout)
        layout.addWidget(self.tiles_container)

        self.main_window.profile_expanded.setdefault(self.profile_name, self.expanded)

        self.rebuild_tiles()

    def remove_profile_keep_folder(self):
        mb = QMessageBox(self)
        mb.setIcon(QMessageBox.Icon.Question)
        mb.setWindowTitle("Remove profile")
        mb.setText(
            f"Remove profile '{self.profile_name}' from the app?\n\n"
            "This removes it from root metadata only.\n"
            "All files on disk will be kept."
        )
        yes_btn = mb.addButton("Remove", QMessageBox.ButtonRole.AcceptRole)
        mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        mb.setDefaultButton(yes_btn)
        mb.exec()
        if mb.clickedButton() != yes_btn:
            return

        report = self.main_window.meta_mgr.delete_profile(self.profile_name, delete_folder=False)
        self.main_window.log(
            f"Removed profile '{self.profile_name}' from root metadata. "
            f"removed_from_root={report.get('removed_from_root')}, "
            f"profile_dir={report.get('profile_dir')}"
        )
        self.main_window.rebuild_grid()

    def delete_profile_with_folder(self):
        mb = QMessageBox(self)
        mb.setIcon(QMessageBox.Icon.Warning)
        mb.setWindowTitle("Delete profile folder")
        mb.setText(
            f"Delete profile '{self.profile_name}'?\n\n"
            "This will remove it from root metadata AND delete its folder on disk.\n"
            "This action is irreversible."
        )
        del_btn = mb.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        mb.setDefaultButton(del_btn)
        mb.exec()
        if mb.clickedButton() != del_btn:
            return

        report = self.main_window.meta_mgr.delete_profile(self.profile_name, delete_folder=True)
        if report.get("folder_deleted"):
            self.main_window.log(
                f"Deleted profile '{self.profile_name}' folder. "
                f"profile_dir={report.get('profile_dir')}"
            )
        else:
            err = report.get("folder_delete_error")
            self.main_window.log(
                f"Deleted profile '{self.profile_name}' entry, but folder deletion failed. "
                f"profile_dir={report.get('profile_dir')}, error={err}"
            )
            QMessageBox.warning(
                self,
                "Folder deletion failed",
                f"Profile entry was removed from root metadata, but folder deletion failed.\n\n{err}",
            )

        self.main_window.rebuild_grid()

    def fix_profile_thumbnails(self):
        mb = QMessageBox(self)
        mb.setIcon(QMessageBox.Icon.Question)
        mb.setWindowTitle("Fix Profile Thumbnails")
        mb.setText(
            f"Scan profile '{self.profile_name}' and repair missing/broken thumbnails?\n\nProceed?"
        )
        run_btn = mb.addButton("Run", QMessageBox.ButtonRole.AcceptRole)
        mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        mb.setDefaultButton(run_btn)
        mb.exec()
        if mb.clickedButton() != run_btn:
            return

        self.main_window.log(f"[thumbs] Starting profile thumbnail repair: profile='{self.profile_name}'")

        try:
            report = self.main_window.meta_mgr.fix_profile_thumbnails(
                self.profile_name,
                download_thumbnail_cb=self.main_window.downloader.download_thumbnail_for_video,
                progress_cb=None,
                log_cb=self.main_window.log,
            )
            self.main_window.log(f"[thumbs] Finished profile thumbnail repair: profile='{self.profile_name}' report={report}")
            QMessageBox.information(self, "Fix Profile Thumbnails", f"Done.\n\n{report}")
            self.main_window.rebuild_grid()
        except Exception as e:
            self.main_window.log(f"[thumbs] ERROR profile thumbnail repair: profile='{self.profile_name}' err={e!r}")
            QMessageBox.warning(self, "Error", f"Failed to fix profile thumbnails.\n\n{e}")

    def rebuild_tiles(self):
        while self.tiles_layout.count():
            item = self.tiles_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)

        if not self.videos:
            self.tiles_layout.addWidget(QLabel("No videos yet."), 0, 0)
            return

        columns = max(1, self.main_window.columns)
        preview_rows = APP_CONFIG.get("gui", {}).get("preview", {}).get("max_rows", 1)
        if self.expanded:
            show_videos = self.videos
        else:
            max_preview = max(1, preview_rows) * columns
            show_videos = self.videos[:max_preview]

        row = 0
        col = 0
        for video_id, info in show_videos:
            tile = self.main_window.create_video_tile_for_profile(
                self.profile_name, video_id, info, self.orientation
            )
            self.tiles_layout.addWidget(
                tile, row, col, alignment=Qt.AlignmentFlag.AlignLeft
            )
            col += 1
            if col >= columns:
                col = 0
                row += 1

    def toggle_expanded(self):
        self.expanded = not self.expanded
        self.main_window.profile_expanded[self.profile_name] = self.expanded
        self.toggle_button.setText("Show less" if self.expanded else "Show all")
        self.rebuild_tiles()

    def move_profile_clicked(self):
        initial_dir = self.main_window.download_root
        new_parent = QFileDialog.getExistingDirectory(
            self,
            f"Select new parent folder for profile '{self.profile_name}'",
            initial_dir,
        )
        if not new_parent:
            return
        ok = self.main_window.meta_mgr.move_profile(self.profile_name, new_parent)
        if not ok:
            QMessageBox.warning(
                self,
                "Error",
                "Failed to move profile directory.",
            )
        else:
            self.main_window.append_log(
                f"Moved profile '{self.profile_name}' to: {new_parent}"
            )
        self.main_window.rebuild_grid()

    def update_profile_clicked(self):
        self.main_window.update_profile_via_profile(self.profile_name)

    def change_collection_clicked(self):
        self.main_window.change_profile_collection(self.profile_name)

    def update_collection_label(self, new_collection):
        self.collection = new_collection
        self.collection_label.setText(f"Collection: {self.collection}")

    def set_download_status(self, status):
        if status == "queued":
            self.status_label.setText("Queued")
            self.status_label.setStyleSheet(
                "color: #FFC107; font-weight: bold; font-size: 11pt;"
            )
        elif status == "updating":
            self.status_label.setText("Updating")
            self.status_label.setStyleSheet(
                "color: #FFC107; font-weight: bold; font-size: 11pt;"
            )
        else:
            self.status_label.setText("")
            self.status_label.setStyleSheet("")


class ThumbnailWidget(QWidget):
    """
    Thumbnail widget:
    - shows video thumbnail
    - bottom-left folder icon (open location)
    - center overlay text on hover (creation time)
    - left-click: play video
    - right-click: context menu
    - optional top-right "SRC" badge when deleted from source
    """

    def __init__(
        self,
        pixmap,
        creation_time,
        play_cb,
        open_folder_cb,
        context_menu_factory,
        width,
        height,
        deleted_from_source=False,
        parent=None,
    ):
        super(ThumbnailWidget, self).__init__(parent)
        self.play_cb = play_cb
        self.open_folder_cb = open_folder_cb
        self.context_menu_factory = context_menu_factory
        self.creation_time = creation_time or ""

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        self.setLayout(grid)
        self.deleted_from_source = deleted_from_source
        self.thumb_label = QLabel()
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setFixedSize(width, height)

        if pixmap is not None:
            scaled = pixmap.scaled(
                width,
                height,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.thumb_label.setPixmap(scaled)
        else:
            self.thumb_label.setText("(no thumbnail)")

        self.overlay_label = QLabel("")
        self.overlay_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.overlay_label.setStyleSheet(
            "background-color: rgba(0, 0, 0, 150); color: white; padding: 4px;"
        )
        self.overlay_label.hide()

        self.folder_btn = QPushButton("📂")
        self.folder_btn.setFixedSize(28, 28)
        self.folder_btn.setStyleSheet(
            "QPushButton { border: none; background-color: rgba(0,0,0,80); "
            "color: white; font-size: 14px; }"
        )
        self.folder_btn.clicked.connect(lambda _checked=False: self.open_folder_cb())

        grid.addWidget(self.thumb_label, 0, 0)
        grid.addWidget(self.overlay_label, 0, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(
            self.folder_btn,
            0,
            0,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        )

        if self.deleted_from_source:
            effect = QGraphicsOpacityEffect(self.thumb_label)
            effect.setOpacity(0.35)
            self.thumb_label.setGraphicsEffect(effect)

            self.deleted_icon_label = QLabel("❌")
            self.deleted_icon_label.setAlignment(Qt.AlignmentFlag.AlignTop)
            self.deleted_icon_label.setStyleSheet(
                "QLabel { "
                "background-color: rgba(220, 20, 60, 180); "
                "color: white; "
                "font-size: 24px; "
                "font-weight: bold; "
                "border-radius: 18px; "
                "padding: 6px 10px; "
                "}"
            )
            self.deleted_icon_label.setToolTip("Video deleted from source")
            grid.addWidget(
                self.deleted_icon_label,
                0,
                0,
                alignment=Qt.AlignmentFlag.AlignCenter,
            )

        self.setMouseTracking(True)

    def enterEvent(self, event):
        if self.creation_time:
            self.overlay_label.setText(self.creation_time)
            self.overlay_label.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.overlay_label.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                if self.play_cb:
                    self.play_cb()
                event.accept()
                return

            if event.button() == Qt.MouseButton.RightButton and self.context_menu_factory:
                menu = self.context_menu_factory()
                if menu is not None:
                    menu.exec(self.mapToGlobal(event.pos()))
                event.accept()
                return

        except Exception as e:
            print(f"[gui] mousePressEvent error: {e!r}")
            event.accept()
            return

        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, download_root, parent=None):
        super(MainWindow, self).__init__(parent)

        self.download_root = os.path.abspath(download_root)
        self.downloader = VideoDownloader(self.download_root)
        self.meta_mgr = MetadataManager(self.download_root)
        self.current_url = ""
        self.current_profile_name = None

        self.profile_expanded = {}
        self.profile_download_status = {}

        self.grid_manager = GridManager(APP_CONFIG)
        self.grid_manager.set_mode("medium")
        self.columns = 1

        self.worker_thread = None
        self.worker = None

        self.download_status_widget = None
        self.download_status_label = None
        self.download_progress_bar = None

        self.current_job_cancelled = False
        self.download_queue = []

        self.profiles_tab = None
        self.all_profiles_layout = None
        self.collections_layout = None

        # ---------- theming from config ----------
        gui_cfg = APP_CONFIG.get("gui", {})
        self.themes_cfg = gui_cfg.get("themes", {}) or {}
        if not self.themes_cfg:
            self.themes_cfg = {
                "light": {
                    "label": "Light",
                    "stylesheet": "",
                    "use_system_palette": True,
                }
            }

        self.current_theme = gui_cfg.get("default_theme", "light")
        if self.current_theme not in self.themes_cfg:
            self.current_theme = list(self.themes_cfg.keys())[0]

        self.theme_actions = {}

        self.setWindowTitle("VideoDownloader (TikTok / YouTube / etc.)")

        win_cfg = gui_cfg.get("window", {})
        default_w = win_cfg.get("default_width", 1300)
        default_h = win_cfg.get("default_height", 850)
        min_w = win_cfg.get("min_width", 1150)
        min_h = win_cfg.get("min_height", 750)

        self.resize(default_w, default_h)
        self.setMinimumSize(min_w, min_h)

        # -----------------------------
        # NEW: core scheduler engine
        # -----------------------------
        sched_cfg = APP_CONFIG.get("scheduler", {}) or {}
        poll_seconds = int(sched_cfg.get("poll_seconds", 60))
        max_per_poll = int(sched_cfg.get("max_triggers_per_poll", 3))

        self.scheduler = Scheduler(self.meta_mgr, max_triggers_per_poll=max_per_poll)

        self.scheduler_timer = QTimer(self)
        self.scheduler_timer.setInterval(max(5, poll_seconds) * 1000)
        self.scheduler_timer.timeout.connect(self._scheduler_poll_tick)

        # menubar
        self._init_menubar()

        # GUI layout
        self._init_ui()

        if self.current_theme in self.theme_actions:
            self.theme_actions[self.current_theme].setChecked(True)
        self.apply_theme(self.current_theme)

        # Start automatic schedule polling after UI is ready
        self.scheduler_timer.start()
        self.log(f"[sched] scheduler polling enabled: every {max(5, poll_seconds)}s, max_per_poll={max_per_poll}")

    # ---------- Menu ----------

    def _init_menubar(self):
        menu_bar = self.menuBar()

        options_menu = menu_bar.addMenu("Options")

        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)
        options_menu.addAction(settings_action)

        # Fix Thumbnails
        fix_all_thumbs_action = QAction("Fix Thumbnails (All Profiles)…", self)
        fix_all_thumbs_action.triggered.connect(self.fix_all_thumbnails_clicked)
        options_menu.addAction(fix_all_thumbs_action)

        # Ghost profiles restore
        ghost_restore_action = QAction("Restore Ghost Profiles…", self)
        ghost_restore_action.triggered.connect(self.open_restore_ghost_profiles)
        options_menu.addAction(ghost_restore_action)

        # -----------------------------
        # NEW: Task Scheduler dialog entry
        # -----------------------------
        options_menu.addSeparator()
        sched_action = QAction("Task Scheduler…", self)
        sched_action.triggered.connect(self.open_task_scheduler)
        options_menu.addAction(sched_action)

        login_menu = menu_bar.addMenu("Login")
        manage_logins_action = QAction("Manage Site Logins…", self)
        manage_logins_action.triggered.connect(self.open_login_manager)
        login_menu.addAction(manage_logins_action)

        self.view_menu = menu_bar.addMenu("View")

        theme_menu = self.view_menu.addMenu("Theme")
        theme_group = QActionGroup(self)
        theme_group.setExclusive(True)

        for key, cfg in self.themes_cfg.items():
            label = cfg.get("label", key.title())
            action = QAction(label, self, checkable=True)
            theme_group.addAction(action)
            theme_menu.addAction(action)
            self.theme_actions[key] = action

            action.triggered.connect(
                lambda checked, k=key: self.apply_theme(k) if checked else None
            )

    def apply_theme(self, theme_key: str):
        app = QApplication.instance()
        if app is None:
            return

        theme_cfg = self.themes_cfg.get(theme_key)
        if theme_cfg is None:
            app.setStyleSheet("")
            app.setPalette(app.style().standardPalette())
            self.current_theme = theme_key
        else:
            stylesheet = theme_cfg.get("stylesheet", "") or ""
            use_system_palette = theme_cfg.get("use_system_palette", True)

            if use_system_palette:
                app.setPalette(app.style().standardPalette())

            app.setStyleSheet(stylesheet)
            self.current_theme = theme_key

        for key, action in self.theme_actions.items():
            action.setChecked(key == theme_key)

        set_default_theme(theme_key)

        if hasattr(self, "log_text"):
            self.log(f"Theme switched to '{theme_key}'.")

    # -----------------------------
    # NEW: scheduler actions
    # -----------------------------

    def open_task_scheduler(self):
        """
        Open the scheduler configuration dialog.
        After closing, we do a quick poll so changes take effect immediately.
        """
        dlg = SchedulerDialog(self.meta_mgr, self)
        dlg.exec()

        # Optional: immediate poll after user edits schedules
        self._scheduler_poll_tick(force_log=True)

    def _scheduler_poll_tick(self, force_log: bool = False):
        """
        Called periodically by QTimer.
        Uses core Scheduler to enqueue due profile updates.
        """
        try:
            report = self.scheduler.poll(
                enqueue_cb=self.enqueue_download,  # expects (url, profile_name)
                log_cb=self.log,
            )
            # Keep log noise modest: only log when something happened,
            # or when force_log is requested.
            trig = report.get("triggered") or []
            if force_log or trig:
                self.log(f"[sched] poll report: due={report.get('due')} triggered={len(trig)} checked={report.get('checked')}")
        except Exception as e:
            self.log(f"[sched] ERROR scheduler tick failed: {e!r}")

    # ---------- other menu actions ----------

    def open_login_manager(self):
        dlg = LoginManagerDialog(self.downloader.auth_mgr, self)
        dlg.exec()

    def open_settings(self):
        if not os.path.isfile(CONFIG_PATH):
            save_config()
        open_path(CONFIG_PATH)

    # ---------- logging & controls ----------

    def append_log(self, message: str):
        if not hasattr(self, "log_text") or self.log_text is None:
            return
        self.log_text.appendPlainText(message)
        cursor = self.log_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    def log(self, message: str):
        try:
            print(message, flush=True)
        except Exception:
            pass
        self.append_log(message)

    def set_controls(self, allow_root_change: bool):
        self.browse_button.setEnabled(allow_root_change)
        self.cancel_button.setEnabled(not allow_root_change and self.worker is not None)

    # ----------  Ghost profile flow ----------

    def open_restore_ghost_profiles(self):
        try:
            ghosts = self.meta_mgr.discover_ghost_profiles()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to discover ghost profiles.\n\n{e}")
            return

        if not ghosts:
            QMessageBox.information(self, "No ghosts", "No ghost profiles found under the download root.")
            return

        dlg = GhostProfilesDialog(self.meta_mgr, ghosts, parent=self)
        dlg.restored.connect(self.on_ghosts_restored)
        dlg.exec()

    def on_ghosts_restored(self, report: dict):
        restored = report.get("restored") or []
        skipped = report.get("skipped") or []
        self.log(f"Ghost restore report: restored={len(restored)}, skipped={len(skipped)}")
        for r in restored:
            self.log(f"  Restored: {r.get('profile_name')} @ {r.get('path')}")
        for s in skipped[:10]:
            self.log(f"  Skipped: {s.get('reason')}")

        self.rebuild_grid()

    # ---------- grid mode & columns ----------

    def on_grid_mode_changed(self, text):
        self.grid_manager.set_mode(text.lower())

        sizes = self.main_splitter.sizes()
        if sizes:
            left_width = sizes[0]
        else:
            left_width = int(self.width() * 0.75)

        loading = QProgressDialog(
            "Updating grid layout...",
            None,
            0,
            0,
            self,
        )
        loading.setWindowTitle("Updating Grid")
        loading.setWindowModality(Qt.WindowModality.ApplicationModal)
        loading.setMinimumDuration(0)
        loading.show()
        QApplication.processEvents()

        new_cols = self.grid_manager.calc_columns(left_width)
        self.columns = new_cols
        self.grid_manager.clear_profile_orientation_cache()
        self.rebuild_grid()

        loading.close()

        self.log(
            f"Grid configuration changed to '{text}' using {new_cols} columns."
        )

    # ---------- UI setup ----------

    def _init_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)

        main_layout = QHBoxLayout()
        central.setLayout(main_layout)

        left_splitter = QSplitter(Qt.Orientation.Vertical)

        download_content = QWidget()
        dl_layout = QVBoxLayout()
        download_content.setLayout(dl_layout)

        url_row = QHBoxLayout()
        url_label = QLabel("Source URL:")
        self.url_edit = QLineEdit()
        url_row.addWidget(url_label)
        url_row.addWidget(self.url_edit)
        dl_layout.addLayout(url_row)

        dl_row = QHBoxLayout()
        dl_label = QLabel("Download folder:")
        self.download_root_edit = QLineEdit(self.download_root)
        self.download_root_edit.setReadOnly(True)
        self.browse_button = QPushButton("Select folder")
        self.browse_button.clicked.connect(self.select_folder_clicked)
        dl_row.addWidget(dl_label)
        dl_row.addWidget(self.download_root_edit)
        dl_row.addWidget(self.browse_button)
        dl_layout.addLayout(dl_row)

        btn_row = QHBoxLayout()
        self.refresh_button = QPushButton("Download")
        self.refresh_button.clicked.connect(self.refresh_clicked)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_download)

        self.reload_button = QPushButton("Reload Profiles")
        self.reload_button.clicked.connect(self.reload_clicked)

        self.exit_button = QPushButton("Exit")
        self.exit_button.clicked.connect(self.close)

        btn_row.addWidget(self.refresh_button)
        btn_row.addWidget(self.cancel_button)
        btn_row.addWidget(self.reload_button)
        btn_row.addStretch(1)
        btn_row.addWidget(self.exit_button)
        dl_layout.addLayout(btn_row)

        self.download_status_widget = QWidget()
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(8)
        self.download_status_widget.setLayout(status_layout)

        self.download_status_label = QLabel("")
        self.download_progress_bar = QProgressBar()
        self.download_progress_bar.setMinimum(0)
        self.download_progress_bar.setMaximum(0)
        self.download_progress_bar.setTextVisible(False)

        status_layout.addWidget(self.download_status_label)
        status_layout.addWidget(self.download_progress_bar)

        self.download_status_widget.hide()
        dl_layout.addWidget(self.download_status_widget)

        self.download_section = CollapsibleSection("Download Manager", download_content)

        grid_content = QWidget()
        grid_layout_outer = QVBoxLayout()
        grid_content.setLayout(grid_layout_outer)

        header_row = QHBoxLayout()
        section_label = QLabel("Profiles & Videos:")
        header_row.addWidget(section_label)
        header_row.addStretch(1)
        grid_label = QLabel("Grid:")
        self.grid_mode_combo = QComboBox()
        self.grid_mode_combo.addItems(["Small", "Medium", "Large"])
        self.grid_mode_combo.setCurrentText("Medium")
        self.grid_mode_combo.currentTextChanged.connect(self.on_grid_mode_changed)
        header_row.addWidget(grid_label)
        header_row.addWidget(self.grid_mode_combo)
        grid_layout_outer.addLayout(header_row)

        self.profiles_tab = QTabWidget()

        self.all_scroll = QScrollArea()
        self.all_scroll.setWidgetResizable(True)
        self.all_container = QWidget()
        self.all_profiles_layout = QVBoxLayout()
        self.all_profiles_layout.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.all_container.setLayout(self.all_profiles_layout)
        self.all_scroll.setWidget(self.all_container)
        self.profiles_tab.addTab(self.all_scroll, "All Profiles")

        self.collections_scroll = QScrollArea()
        self.collections_scroll.setWidgetResizable(True)
        self.collections_container = QWidget()
        self.collections_layout = QVBoxLayout()
        self.collections_layout.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.collections_container.setLayout(self.collections_layout)
        self.collections_scroll.setWidget(self.collections_container)
        self.profiles_tab.addTab(self.collections_scroll, "Collections")

        grid_layout_outer.addWidget(self.profiles_tab)

        self.grid_section = CollapsibleSection("Profiles & Videos", grid_content)

        sections_cfg = APP_CONFIG.get("gui", {}).get("sections", {}).get("min_heights", {})
        min_dl_h = sections_cfg.get("download", 150)
        min_pf_h = sections_cfg.get("profiles", 250)
        self.download_section.setMinimumHeight(min_dl_h)
        self.grid_section.setMinimumHeight(min_pf_h)

        left_splitter.addWidget(self.download_section)
        left_splitter.addWidget(self.grid_section)
        self.left_splitter = left_splitter

        log_min_width = APP_CONFIG.get("gui", {}).get("log_panel_min_width", 260)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumWidth(log_min_width)
        self.log_text.setPlaceholderText("Tool messages / logs will appear here...")

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(self.left_splitter)
        self.main_splitter.addWidget(self.log_text)

        main_layout.addWidget(self.main_splitter)

        self._apply_initial_splitter_sizes()

        sizes = self.main_splitter.sizes()
        if sizes:
            left_width = sizes[0]
        else:
            left_width = int(self.width() * 0.75)
        self.columns = self.grid_manager.calc_columns(left_width)

        self.rebuild_grid()

    def _apply_initial_splitter_sizes(self):
        w = self.width()
        h = self.height()

        layout_cfg = APP_CONFIG.get("gui", {}).get("layout", {})
        width_cfg = layout_cfg.get("width", {})
        height_left_cfg = layout_cfg.get("height_left", {})

        left_prop = width_cfg.get("left", 0.75)
        log_prop = width_cfg.get("log", 0.25)
        if left_prop + log_prop > 0:
            left_w = int(w * left_prop)
            log_w = int(w * log_prop)
            self.main_splitter.setSizes([left_w, log_w])

        dl_prop = height_left_cfg.get("download", 0.25)
        pf_prop = height_left_cfg.get("profiles", 0.75)
        if dl_prop + pf_prop > 0:
            dl_h = int(h * dl_prop)
            pf_h = int(h * pf_prop)
            self.left_splitter.setSizes([dl_h, pf_h])

    # ---------- download helpers & queue ----------

    def _set_profile_status(self, profile_name, status):
        if status:
            self.profile_download_status[profile_name] = status
        else:
            self.profile_download_status.pop(profile_name, None)
        self.update_profile_status_views()

    def enqueue_download(self, url, profile_name=None):
        if not url:
            return
        url = url.strip()
        if not url:
            return

        if self.worker_thread is None:
            self.download_queue = []
            self._start_download(url, profile_name=profile_name)
        else:
            self.download_queue.append((url, profile_name))
            if profile_name:
                self._set_profile_status(profile_name, "queued")
                self.log(
                    f"Queued download/update for profile '{profile_name}' ({url}). "
                    f"Queue length: {len(self.download_queue)}"
                )
            else:
                self.log(
                    f"Queued download for {url}. "
                    f"Queue length: {len(self.download_queue)}"
                )

    def _start_download(self, url, profile_name=None):
        if self.worker_thread is not None:
            self.log(
                "Internal warning: tried to start a download while one is running."
            )
            return

        self.set_controls(allow_root_change=False)

        self.current_url = url
        self.current_profile_name = profile_name
        self.current_job_cancelled = False

        if profile_name:
            self._set_profile_status(profile_name, "updating")

        if profile_name:
            self.log(
                f"Starting download/update for profile '{profile_name}' ({url})"
            )
        else:
            self.log(f"Starting download/update for: {url}")

        self.download_status_label.setText("Preparing download...")
        self.download_progress_bar.setRange(0, 0)
        self.download_status_widget.show()
        QApplication.processEvents()

        self.worker_thread = QThread()
        self.worker = DownloadWorker(self.downloader, self.current_url)
        self.worker.moveToThread(self.worker_thread)

        self.worker_thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_worker_progress)
        self.worker.log.connect(self.on_worker_log)
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.finished.connect(self.worker_thread.quit)

        self.worker_thread.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self._clear_worker_thread)

        self.cancel_button.setEnabled(True)

        self.worker_thread.start()

    def cancel_download(self):
        if self.worker is None or self.worker_thread is None:
            return

        self.log("Cancellation requested for current download/update job...")
        self.download_status_label.setText("Cancelling...")
        self.download_progress_bar.setRange(0, 0)

        self.current_job_cancelled = True
        self.worker.cancel()

        if self.download_queue:
            self.log(
                f"Clearing download queue ({len(self.download_queue)} queued tasks)."
            )
            self.download_queue.clear()
            for pname, status in list(self.profile_download_status.items()):
                if status == "queued":
                    self._set_profile_status(pname, None)

        self.cancel_button.setEnabled(False)

    def select_folder_clicked(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select parent download folder (root for profiles & metadata)",
            self.download_root,
        )
        if folder:
            folder = os.path.abspath(folder)
            cfg = load_config()
            root_meta_name = cfg["paths"]["root_metadata_filename"]
            root_meta_path = os.path.join(folder, root_meta_name)

            if os.path.isfile(root_meta_path):
                mb = QMessageBox()
                mb.setIcon(QMessageBox.Icon.Question)
                mb.setWindowTitle("Existing metadata found")
                mb.setText(
                    "The selected folder already contains metadata.\n\n"
                    "Do you want to KEEP the existing metadata, or OVERRIDE it with an empty one?\n"
                    "(Override removes metadata files but keeps video files.)"
                )
                keep_btn = mb.addButton("Keep metadata", QMessageBox.ButtonRole.AcceptRole)
                override_btn = mb.addButton("Override (clear metadata)", QMessageBox.ButtonRole.DestructiveRole)
                mb.setDefaultButton(keep_btn)
                mb.exec()

                if mb.clickedButton() == override_btn:
                    _maybe_clear_metadata_in_folder(folder)

            self.download_root = folder
            self.download_root_edit.setText(self.download_root)
            set_download_root(self.download_root)
            self.downloader = VideoDownloader(self.download_root)
            self.meta_mgr = MetadataManager(self.download_root)

            # NEW: keep scheduler pointed at the updated meta_mgr
            self.scheduler.meta_mgr = self.meta_mgr

            self.grid_manager.clear_profile_orientation_cache()
            self.log(f"Download root changed to: {self.download_root}")
            self.rebuild_grid()

    def refresh_clicked(self):
        url = self.url_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "Missing URL", "Please enter a source URL.")
            return
        self.enqueue_download(url)

    def update_profile_via_profile(self, profile_name):
        meta = self.meta_mgr.load_profile(profile_name)
        if not meta:
            QMessageBox.warning(self, "Error", "Profile metadata not found.")
            return
        urls = meta.get("source_urls") or []
        if not urls:
            QMessageBox.warning(self, "Error", "No source URL stored for this profile.")
            return
        url = urls[0]
        self.url_edit.setText(url)
        self.enqueue_download(url, profile_name=profile_name)

    def _clear_worker_thread(self):
        self.worker_thread.deleteLater()
        self.worker_thread = None
        self.worker = None

        self.cancel_button.setEnabled(False)

        if self.download_queue:
            next_url, next_profile = self.download_queue.pop(0)
            self._start_download(next_url, profile_name=next_profile)
        else:
            self.set_controls(allow_root_change=True)
            self.current_url = ""
            self.current_profile_name = None

    def on_worker_progress(self, stage, current, total, message):
        if self.download_status_widget is not None:
            if not message:
                if stage == "fetch":
                    message = "Fetching metadata..."
                elif stage == "prepare_download":
                    message = "Preparing download..."
                elif stage == "download":
                    message = "Downloading videos..."
                elif stage == "finalize":
                    message = "Finalizing..."
                else:
                    message = "Working..."

            self.download_status_label.setText(message)

            if stage == "download" and total:
                self.download_progress_bar.setRange(0, total)
                self.download_progress_bar.setValue(max(0, min(current, total)))
            else:
                self.download_progress_bar.setRange(0, 0)

        QApplication.processEvents()

    def on_worker_log(self, msg):
        self.log(msg)

    def on_worker_finished(self, downloaded, total):
        if self.download_status_widget is not None:
            self.download_status_widget.hide()
            self.download_progress_bar.setRange(0, 0)
            self.download_progress_bar.setValue(0)
            self.download_status_label.setText("")

        if self.current_profile_name:
            self._set_profile_status(self.current_profile_name, None)

        if self.current_job_cancelled:
            msg = f"Download cancelled for {self.current_url}."
            self.current_job_cancelled = False
        else:
            if self.current_profile_name:
                msg = (
                    f"Download complete for profile '{self.current_profile_name}' "
                    f"({self.current_url}): {downloaded} new, {total} total."
                )
            else:
                msg = (
                    f"Download complete for {self.current_url}: "
                    f"{downloaded} new, {total} total."
                )

        self.log(msg)
        self.statusBar().showMessage(msg, 5000)

        self.rebuild_grid()

    def reload_clicked(self):
        self.log("Reloading profiles and videos grid.")
        self.rebuild_grid()

    # ---------- Fix thumbnails (ALL) ----------

    def fix_all_thumbnails_clicked(self):
        mb = QMessageBox(self)
        mb.setIcon(QMessageBox.Icon.Question)
        mb.setWindowTitle("Fix Thumbnails")
        mb.setText(
            "This will scan ALL profiles and ALL videos and attempt to repair missing/broken thumbnails.\n\n"
            "Proceed?"
        )
        run_btn = mb.addButton("Run", QMessageBox.ButtonRole.AcceptRole)
        mb.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        mb.setDefaultButton(run_btn)
        mb.exec()
        if mb.clickedButton() != run_btn:
            return

        self.log("[thumbs] Starting global thumbnail repair (all profiles).")

        try:
            report = self.meta_mgr.fix_all_thumbnails(
                download_thumbnail_cb=self.downloader.download_thumbnail_for_video,
                progress_cb=None,
                log_cb=self.log,
            )
            self.log(f"[thumbs] Finished global thumbnail repair. report={report}")
            QMessageBox.information(self, "Fix Thumbnails", f"Done.\n\n{report}")
            self.rebuild_grid()
        except Exception as e:
            self.log(f"[thumbs] ERROR global thumbnail repair. err={e!r}")
            QMessageBox.warning(self, "Error", f"Failed to fix thumbnails.\n\n{e}")

    # ---------- collections helpers ----------

    def get_existing_collections(self):
        profiles = self.meta_mgr.get_profiles()
        collections = set()
        for p in profiles:
            pname = p["profile_name"]
            try:
                coll = self.meta_mgr.get_profile_collection(pname)
            except Exception:
                coll = getattr(self.meta_mgr, "default_collection", "default")
            if coll:
                collections.add(coll)
        return sorted(collections)

    def change_profile_collection(self, profile_name):
        try:
            current_collection = self.meta_mgr.get_profile_collection(profile_name)
        except Exception:
            current_collection = getattr(self.meta_mgr, "default_collection", "default")

        all_collections = self.get_existing_collections()
        if current_collection not in all_collections:
            all_collections.append(current_collection)

        all_collections = sorted(set(all_collections))

        create_label = "<Create new collection...>"
        items = list(all_collections)
        items.append(create_label)

        try:
            idx = items.index(current_collection)
        except ValueError:
            idx = 0

        choice, ok = QInputDialog.getItem(
            self,
            "Set Profile Collection",
            f"Profile '{profile_name}'\nSelect a collection, or choose '{create_label}' to create one:",
            items,
            idx,
            False,
        )
        if not ok:
            return

        if choice == create_label:
            new_name, ok2 = QInputDialog.getText(
                self,
                "Create Collection",
                "Enter new collection name:",
            )
            if not ok2:
                return
            collection = new_name.strip()
            if not collection:
                QMessageBox.warning(
                    self,
                    "Invalid name",
                    "Collection name cannot be empty.",
                )
                return
        else:
            collection = choice

        self.meta_mgr.set_profile_collection(profile_name, collection)
        self.log(
            f"Profile '{profile_name}' assigned to collection '{collection}'."
        )

        self.rebuild_grid()

    # ---------- grid management ----------

    def clear_grid(self):
        if self.all_profiles_layout is not None:
            while self.all_profiles_layout.count():
                item = self.all_profiles_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)

        if self.collections_layout is not None:
            while self.collections_layout.count():
                item = self.collections_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)

    def update_profile_status_views(self):
        def _update_layout(layout):
            if layout is None:
                return
            for i in range(layout.count()):
                item = layout.itemAt(i)
                if item is None:
                    continue
                w = item.widget()
                if isinstance(w, ProfileSectionWidget):
                    pname = w.profile_name
                    status = self.profile_download_status.get(pname)
                    w.set_download_status(status)
                elif isinstance(w, CollapsibleSection):
                    inner = w.content_widget
                    if inner is None:
                        continue
                    inner_layout = inner.layout()
                    if inner_layout is None:
                        continue
                    for j in range(inner_layout.count()):
                        sub_item = inner_layout.itemAt(j)
                        if sub_item is None:
                            continue
                        iw = sub_item.widget()
                        if isinstance(iw, ProfileSectionWidget):
                            pname = iw.profile_name
                            status = self.profile_download_status.get(pname)
                            iw.set_download_status(status)

        _update_layout(self.all_profiles_layout)
        _update_layout(self.collections_layout)

    def rebuild_grid(self):
        all_scroll_pos = self.all_scroll.verticalScrollBar().value()
        coll_scroll_pos = self.collections_scroll.verticalScrollBar().value()

        self.clear_grid()

        profiles = self.meta_mgr.get_profiles()
        if not profiles:
            msg1 = QLabel("No profiles found yet. Download something first.")
            self.all_profiles_layout.addWidget(msg1)
            msg2 = QLabel("No collections yet. Download something first.")
            self.collections_layout.addWidget(msg2)

            self.all_scroll.verticalScrollBar().setValue(all_scroll_pos)
            self.collections_scroll.verticalScrollBar().setValue(coll_scroll_pos)
            return

        collection_to_profiles = {}

        for p in profiles:
            profile_name = p["profile_name"]
            meta = p["meta"] or {}
            videos = self.meta_mgr.list_videos(profile_name)
            orientation = self.grid_manager.determine_orientation_for_profile(
                profile_name, meta, videos
            )
            expanded = self.profile_expanded.get(profile_name, False)

            try:
                collection = self.meta_mgr.get_profile_collection(profile_name)
            except Exception:
                collection = meta.get("collection") or getattr(
                    self.meta_mgr, "default_collection", "default"
                )

            section = ProfileSectionWidget(
                self,
                profile_name,
                meta,
                videos,
                expanded=expanded,
                orientation=orientation,
                collection=collection,
            )
            self.all_profiles_layout.addWidget(section)

            collection_to_profiles.setdefault(collection, []).append(
                (profile_name, meta, videos, orientation, expanded)
            )

        self.all_profiles_layout.addStretch(1)

        for collection_name in sorted(collection_to_profiles.keys()):
            inner_widget = QWidget()
            inner_layout = QVBoxLayout()
            inner_layout.setAlignment(
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )
            inner_widget.setLayout(inner_layout)

            plist = collection_to_profiles[collection_name]
            for profile_name, meta, videos, orientation, expanded in plist:
                section = ProfileSectionWidget(
                    self,
                    profile_name,
                    meta,
                    videos,
                    expanded=expanded,
                    orientation=orientation,
                    collection=collection_name,
                )
                inner_layout.addWidget(section)

            inner_layout.addStretch(1)

            title = f"📁 {collection_name} ({len(plist)} profiles)"
            coll_section = CollapsibleSection(title, inner_widget)
            self.collections_layout.addWidget(coll_section)

        self.collections_layout.addStretch(1)

        self.update_profile_status_views()

        self.all_scroll.verticalScrollBar().setValue(all_scroll_pos)
        self.collections_scroll.verticalScrollBar().setValue(coll_scroll_pos)

    def resizeEvent(self, event):
        super(MainWindow, self).resizeEvent(event)

        sizes = self.main_splitter.sizes()
        if sizes:
            left_width = sizes[0]
        else:
            left_width = int(self.width() * 0.75)

        new_columns = self.grid_manager.calc_columns(left_width)
        if new_columns != self.columns:
            self.columns = new_columns
            self.rebuild_grid()

    def create_video_tile_for_profile(self, profile_name, video_id, info, orientation):
        import os as _os

        thumb_w, thumb_h = self.grid_manager.get_thumb_size_for_orientation(orientation)

        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        frame_layout = QVBoxLayout()
        frame_layout.setContentsMargins(0, 0, 0, 0)
        frame_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        frame.setLayout(frame_layout)

        meta = self.meta_mgr.load_profile(profile_name) or {}
        base_path = meta.get("base_path") or self.meta_mgr.get_profile_dir(profile_name)
        thumb_local = info.get("thumbnail_local")
        thumb_path = None

        if thumb_local:
            if _os.path.isabs(thumb_local):
                thumb_path = thumb_local
            else:
                thumb_path = _os.path.join(base_path, thumb_local)

        if thumb_path and _os.path.exists(thumb_path):
            raw_pixmap = QPixmap(thumb_path)
            if raw_pixmap.isNull():
                raw_pixmap = None
        else:
            raw_pixmap = None

        def context_menu_factory(pn=profile_name, vid=video_id, parent=frame):
            menu = QMenu(parent)

            act_fix_thumb = QAction("Fix thumbnail", menu)
            act_fix_thumb.triggered.connect(
                lambda _checked=False, pn=pn, vid=vid: self.fix_single_thumbnail(pn, vid)
            )
            menu.addAction(act_fix_thumb)

            menu.addSeparator()

            act_delete = QAction("Delete video file", menu)
            act_delete.triggered.connect(
                lambda _checked=False, pn=pn, vid=vid: self.delete_video_file(pn, vid)
            )
            menu.addAction(act_delete)

            act_ignore = QAction("Ignore video", menu)
            act_ignore.triggered.connect(
                lambda _checked=False, pn=pn, vid=vid: self.ignore_video(pn, vid, True)
            )
            menu.addAction(act_ignore)

            act_del_ign = QAction("Delete + Ignore", menu)
            act_del_ign.triggered.connect(
                lambda _checked=False, pn=pn, vid=vid: self.delete_and_ignore_video(pn, vid)
            )
            menu.addAction(act_del_ign)

            act_copy = QAction("Copy video link", menu)
            act_copy.triggered.connect(
                lambda _checked=False, pn=pn, vid=vid: self.copy_video_link(pn, vid)
            )
            menu.addAction(act_copy)

            return menu

        creation_time = info.get("creation_time") or ""
        deleted_from_source = info.get("deleted_remote", False)

        thumb_widget = ThumbnailWidget(
            raw_pixmap,
            creation_time,
            play_cb=lambda pn=profile_name, vid=video_id: self.open_video_file(pn, vid),
            open_folder_cb=lambda pn=profile_name, vid=video_id: self.open_video_folder(pn, vid),
            context_menu_factory=context_menu_factory,
            width=thumb_w,
            height=thumb_h,
            deleted_from_source=deleted_from_source,
        )

        frame_layout.addWidget(thumb_widget)
        return frame

    # ---------- per-video actions ----------

    def open_video_file(self, profile_name, video_id):
        path = self.meta_mgr.get_video_full_path(profile_name, video_id)
        if not path or not os.path.exists(path):
            QMessageBox.information(self, "Missing file", "Video file is missing on disk.")
            return
        open_path(path)

    def open_video_folder(self, profile_name, video_id):
        path = self.meta_mgr.get_video_full_path(profile_name, video_id)
        if not path:
            QMessageBox.information(self, "No file", "No file path recorded for this video.")
            return
        if not os.path.exists(path):
            QMessageBox.information(self, "Missing file", "File is missing on disk.")
            return
        open_folder(path)

    def delete_video_file(self, profile_name, video_id):
        ok = self.downloader.delete_video_file_in_profile(profile_name, video_id)
        if not ok:
            QMessageBox.warning(self, "Error", "Failed to delete video file or video not found.")
        else:
            self.log(f"Deleted video file: {video_id} in profile {profile_name}")
        self.rebuild_grid()

    def ignore_video(self, profile_name, video_id, ignored=True):
        ok = self.downloader.set_ignore_video_in_profile(profile_name, video_id, ignored)
        if not ok:
            QMessageBox.warning(self, "Error", "Video not found in metadata.")
        else:
            self.log(
                f"Video {video_id} in profile {profile_name} ignored={ignored}"
            )
        self.rebuild_grid()

    def delete_and_ignore_video(self, profile_name, video_id):
        self.downloader.delete_video_file_in_profile(profile_name, video_id)
        self.downloader.set_ignore_video_in_profile(profile_name, video_id, True)
        self.log(
            f"Deleted and ignored video {video_id} in profile {profile_name}"
        )
        self.rebuild_grid()

    def copy_video_link(self, profile_name, video_id):
        meta = self.meta_mgr.load_profile(profile_name)
        if not meta:
            QMessageBox.warning(self, "Error", "Profile not found in metadata.")
            return
        videos = meta.get("videos", {})
        info = videos.get(video_id)
        if not info:
            QMessageBox.warning(self, "Error", "Video not found in metadata.")
            return
        url = info.get("url") or ""
        if not url:
            QMessageBox.information(self, "No URL", "No URL stored for this video.")
            return
        clipboard = QGuiApplication.clipboard()
        clipboard.setText(url)
        self.log(f"Copied video link to clipboard: {url}")
        QMessageBox.information(self, "Copied", "Video link copied to clipboard.")

    # ---------- Fix single thumbnail ----------

    def fix_single_thumbnail(self, profile_name: str, video_id: str):
        self.log(f"[thumbs] Starting single-thumbnail repair: profile='{profile_name}' video_id='{video_id}'")
        try:
            report = self.meta_mgr.fix_video_thumbnail(
                profile_name,
                video_id,
                download_thumbnail_cb=self.downloader.download_thumbnail_for_video,
                log_cb=self.log,
            )
            self.log(f"[thumbs] Finished single-thumbnail repair: profile='{profile_name}' video_id='{video_id}' report={report}")
            QMessageBox.information(self, "Fix Thumbnail", f"Done.\n\n{report}")
            self.rebuild_grid()
        except Exception as e:
            self.log(f"[thumbs] ERROR single-thumbnail repair: profile='{profile_name}' video_id='{video_id}' err={e!r}")
            QMessageBox.warning(self, "Error", f"Failed to fix thumbnail.\n\n{e}")


def run_gui():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    download_root = choose_initial_download_root()
    win = MainWindow(download_root)
    win.show()
    app.exec()


if __name__ == "__main__":
    run_gui()
