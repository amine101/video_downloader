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
)
from PyQt6.QtGui import QPixmap, QAction, QGuiApplication
from PyQt6.QtCore import Qt, QObject, pyqtSignal, QThread

from core.downloader import VideoDownloader
from core.metadata_manager import MetadataManager
from core.utils import open_folder, open_path, ensure_dir
from core.config import load_config, set_download_root, CONFIG_PATH, save_config
from interfaces.grid_manager import GridManager
from interfaces.auth_dialogs import LoginManagerDialog 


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
        # tell the downloader to stop ASAP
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

    def __init__(self, main_window, profile_name, meta, videos, expanded=False, orientation="horizontal", parent=None):
        super(ProfileSectionWidget, self).__init__(parent)
        self.main_window = main_window
        self.profile_name = profile_name
        self.meta = meta or {}
        self.videos = videos
        self.expanded = bool(expanded)
        self.orientation = orientation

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

        self.update_button = QPushButton("Update")
        self.update_button.setFixedWidth(80)
        self.update_button.clicked.connect(self.update_profile_clicked)

        self.move_button = QPushButton("Move")
        self.move_button.setFixedWidth(70)
        self.move_button.clicked.connect(self.move_profile_clicked)

        self.toggle_button = QPushButton("Show all" if not self.expanded else "Show less")
        self.toggle_button.setFixedWidth(90)
        self.toggle_button.clicked.connect(self.toggle_expanded)

        header_layout.addWidget(title_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.count_label)
        header_layout.addWidget(self.update_button)
        header_layout.addWidget(self.move_button)
        header_layout.addWidget(self.toggle_button)

        layout.addLayout(header_layout)

        self.tiles_container = QWidget()
        self.tiles_layout = QGridLayout()
        self.tiles_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.tiles_container.setLayout(self.tiles_layout)
        layout.addWidget(self.tiles_container)

        self.main_window.profile_expanded.setdefault(self.profile_name, self.expanded)

        self.rebuild_tiles()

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
        context_menu,
        width,
        height,
        deleted_from_source=False,
        parent=None,
    ):
        super(ThumbnailWidget, self).__init__(parent)
        self.play_cb = play_cb
        self.open_folder_cb = open_folder_cb
        self.context_menu = context_menu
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

        # --- deleted-from-source visual state ---
        if self.deleted_from_source:
            # 1) fade the thumbnail
            effect = QGraphicsOpacityEffect(self.thumb_label)
            effect.setOpacity(0.35)  # 35% opacity
            self.thumb_label.setGraphicsEffect(effect)

            # 2) central red "deleted" indicator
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
        if event.button() == Qt.MouseButton.LeftButton:
            if self.play_cb:
                self.play_cb()
        elif event.button() == Qt.MouseButton.RightButton and self.context_menu:
            self.context_menu.exec(self.mapToGlobal(event.pos()))
        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, download_root, parent=None):
        super(MainWindow, self).__init__(parent)

        self.download_root = os.path.abspath(download_root)
        self.downloader = VideoDownloader(self.download_root)
        self.meta_mgr = MetadataManager(self.download_root)
        self.current_url = ""

        # profile_name -> expanded flag
        self.profile_expanded = {}

        # grid manager
        self.grid_manager = GridManager(APP_CONFIG)
        self.grid_manager.set_mode("medium")
        self.columns = 1  # recalculated after layout

        self.worker_thread = None
        self.worker = None

        self.download_status_widget = None
        self.download_status_label = None
        self.download_progress_bar = None

        self.current_job_cancelled = False

        self.setWindowTitle("VideoDownloader (TikTok / YouTube / etc.)")

        win_cfg = APP_CONFIG.get("gui", {}).get("window", {})
        default_w = win_cfg.get("default_width", 1300)
        default_h = win_cfg.get("default_height", 850)
        min_w = win_cfg.get("min_width", 1150)
        min_h = win_cfg.get("min_height", 750)

        self.resize(default_w, default_h)
        self.setMinimumSize(min_w, min_h)

        # menubar: Options + View
        self._init_menubar()

        # GUI layout
        self._init_ui()

    # ---------- Menu ----------

    def _init_menubar(self):
        menu_bar = self.menuBar()

        # Options menu
        options_menu = menu_bar.addMenu("Options")
        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)
        options_menu.addAction(settings_action)

        # Login menu
        login_menu = menu_bar.addMenu("Login")
        manage_logins_action = QAction("Manage Site Logins…", self)
        manage_logins_action.triggered.connect(self.open_login_manager)
        login_menu.addAction(manage_logins_action)

        # View menu (placeholder for future view options if needed)
        self.view_menu = menu_bar.addMenu("View")


    def open_login_manager(self):
        dlg = LoginManagerDialog(self.downloader.auth_mgr, self)
        dlg.exec()

    def open_settings(self):
        """
        Open the config file in the default system editor.
        Ensure it exists first.
        """
        if not os.path.isfile(CONFIG_PATH):
            save_config()
        open_path(CONFIG_PATH)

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

        self.append_log(
            f"Grid configuration changed to '{text}' using {new_cols} columns."
        )

    # ---------- UI setup ----------

    def _init_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)

        main_layout = QHBoxLayout()
        central.setLayout(main_layout)

        # ---------------- Left side (download + profiles) ----------------
        left_splitter = QSplitter(Qt.Orientation.Vertical)

        # --- Download section ---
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


        # -------------------------------------------------
        # embedded download status bar in main window
        # -------------------------------------------------
        self.download_status_widget = QWidget()
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(8)
        self.download_status_widget.setLayout(status_layout)

        self.download_status_label = QLabel("")
        self.download_progress_bar = QProgressBar()
        self.download_progress_bar.setMinimum(0)
        self.download_progress_bar.setMaximum(0)  # 0-0 => busy/indeterminate
        self.download_progress_bar.setTextVisible(False)

        status_layout.addWidget(self.download_status_label)
        status_layout.addWidget(self.download_progress_bar)

        # initially hidden until a download starts
        self.download_status_widget.hide()
        dl_layout.addWidget(self.download_status_widget)

        self.download_section = CollapsibleSection("Download Manager", download_content)

        # --- Profiles & grid section ---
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

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.grid_container = QWidget()
        self.grid_layout = QVBoxLayout()
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.grid_container.setLayout(self.grid_layout)
        self.scroll_area.setWidget(self.grid_container)
        grid_layout_outer.addWidget(self.scroll_area)

        self.grid_section = CollapsibleSection("Profiles & Videos", grid_content)

        sections_cfg = APP_CONFIG.get("gui", {}).get("sections", {}).get("min_heights", {})
        min_dl_h = sections_cfg.get("download", 150)
        min_pf_h = sections_cfg.get("profiles", 250)
        self.download_section.setMinimumHeight(min_dl_h)
        self.grid_section.setMinimumHeight(min_pf_h)

        left_splitter.addWidget(self.download_section)
        left_splitter.addWidget(self.grid_section)
        self.left_splitter = left_splitter

        # ---------------- Right side (log panel) ----------------
        log_min_width = APP_CONFIG.get("gui", {}).get("log_panel_min_width", 260)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumWidth(log_min_width)
        self.log_text.setPlaceholderText("Tool messages / logs will appear here...")

        # ---------------- Main splitter (horizontal) ----------------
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

    # ---------- logging & controls ----------

    def append_log(self, message):
        self.log_text.appendPlainText(message)
        cursor = self.log_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    def set_controls(self, enable: bool):
        """
        Control only the widgets that can start a new download or
        change the download root in the middle of one.

        Navigation, grid expansion, reloads, etc. stay enabled.
        """
        # Main "Download" button at the top
        self.refresh_button.setEnabled(enable)
        # Changing the root while a download is running is risky, so keep this disabled during a job:
        self.browse_button.setEnabled( enable)

        # i.e., when enable == False
        self.cancel_button.setEnabled(not enable and self.worker is not None)

        # Leave these ALONE so the user can still navigate / view / layout:
        # - self.reload_button
        # - self.url_edit
        # - self.download_section.toggle_button
        # - self.grid_section.toggle_button
        # - self.grid_mode_combo


    # ---------- download helpers ----------

    def _start_download(self, url, profile_name=None):
        if self.worker_thread is not None:
            QMessageBox.information(
                self,
                "Download in progress",
                "Another download/update is already running.",
            )
            return

        self.set_controls(enable=False) # disable controls during download
        self.current_url = url
        if profile_name:
            self.append_log(
                f"Starting download/update for profile '{profile_name}' ({url})"
            )
        else:
            self.append_log(f"Starting download/update for: {url}")


        # embedded progress
        # -------------------------------------------------
        # initial state: "preparing"
        self.download_status_label.setText("Preparing download...")
        # busy/indeterminate: range 0,0
        self.download_progress_bar.setRange(0, 0)
        self.download_status_widget.show()
        QApplication.processEvents()
        # -------------------------------------------------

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

       # ensure cancel button reflects running state
        self.cancel_button.setEnabled(True)

        self.worker_thread.start()

    # ---------- GUI actions ----------

    def cancel_download(self):
        if self.worker is None or self.worker_thread is None:
            return

        self.append_log("Cancellation requested for current download/update job...")
        self.download_status_label.setText("Cancelling...")
        self.download_progress_bar.setRange(0, 0)  # indeterminate during shutdown

        self.current_job_cancelled = True

        # ask worker + downloader to cancel cooperatively
        self.worker.cancel()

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
            self.grid_manager.clear_profile_orientation_cache()
            self.append_log(f"Download root changed to: {self.download_root}")
            self.rebuild_grid()

    def refresh_clicked(self):
        url = self.url_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "Missing URL", "Please enter a source URL.")
            return
        self._start_download(url)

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
        # refresh_user() already does: new videos, missing local files,
        # and source-deleted detection via downloader logic
        self._start_download(url, profile_name=profile_name)

    def _clear_worker_thread(self):
        self.worker_thread.deleteLater()
        self.worker_thread = None
        self.worker = None
        # Once thread is gone, ensure cancel is disabled
        self.cancel_button.setEnabled(False)

    def on_worker_progress(self, stage, current, total, message):

        # -------------------------------------------------
        # update embedded status bar 
        # -------------------------------------------------
        if self.download_status_widget is not None:
            # Friendly fallbacks if message is empty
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

            # Determinate vs indeterminate
            if stage == "download" and total:
                # determinate progress
                self.download_progress_bar.setRange(0, total)
                # clamp a bit just in case
                self.download_progress_bar.setValue(max(0, min(current, total)))
            else:
                # unknown total => indeterminate / busy
                self.download_progress_bar.setRange(0, 0)
        # -------------------------------------------------


        if stage in ("fetch", "prepare_download", "finalize") or (
            stage == "download" and current % 5 == 0
        ):
            self.rebuild_grid()
        QApplication.processEvents()

    def on_worker_log(self, msg):
        self.append_log(msg)

    def on_worker_finished(self, downloaded, total):
        # -------------------------------------------------
        # hide embedded status on completion
        # -------------------------------------------------
        if self.download_status_widget is not None:
            self.download_status_widget.hide()
            # reset bar for the next time
            self.download_progress_bar.setRange(0, 0)
            self.download_progress_bar.setValue(0)
            self.download_status_label.setText("")
        # -------------------------------------------------

        self.set_controls(enable=True) # re-enable controls
        self.append_log(
            f"Download complete for {self.current_url}: {downloaded} new, {total} total."
        )
        QMessageBox.information(
            self,
            "Download complete",
            f"Newly downloaded: {downloaded}\nTotal known videos: {total}",
        )
        self.rebuild_grid()

    def reload_clicked(self):
        self.append_log("Reloading profiles and videos grid.")
        self.rebuild_grid()

    # ---------- grid management ----------

    def clear_grid(self):
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)

    def rebuild_grid(self):
        self.clear_grid()

        profiles = self.meta_mgr.get_profiles()
        if not profiles:
            msg = QLabel("No profiles found yet. Download something first.")
            self.grid_layout.addWidget(msg)
            return

        for p in profiles:
            profile_name = p["profile_name"]
            meta = p["meta"] or {}
            videos = self.meta_mgr.list_videos(profile_name)
            orientation = self.grid_manager.determine_orientation_for_profile(
                profile_name, meta, videos
            )
            expanded = self.profile_expanded.get(profile_name, False)
            section = ProfileSectionWidget(
                self,
                profile_name,
                meta,
                videos,
                expanded=expanded,
                orientation=orientation,
            )
            self.grid_layout.addWidget(section)

        self.grid_layout.addStretch(1)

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

        meta = self.meta_mgr.load_profile(profile_name)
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

        menu = QMenu(frame)

        act_delete = QAction("Delete video file", menu)
        act_delete.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.delete_video_file(
                pn, vid
            )
        )
        menu.addAction(act_delete)

        act_ignore = QAction("Ignore video", menu)
        act_ignore.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.ignore_video(
                pn, vid, True
            )
        )
        menu.addAction(act_ignore)

        act_del_ign = QAction("Delete + Ignore", menu)
        act_del_ign.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.delete_and_ignore_video(
                pn, vid
            )
        )
        menu.addAction(act_del_ign)

        act_copy = QAction("Copy video link", menu)
        act_copy.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.copy_video_link(
                pn, vid
            )
        )
        menu.addAction(act_copy)

        creation_time = info.get("creation_time") or ""
        deleted_from_source =    info.get("deleted_remote", False)

        thumb_widget = ThumbnailWidget(
            raw_pixmap,
            creation_time,
            play_cb=lambda pn=profile_name, vid=video_id: self.open_video_file(pn, vid),
            open_folder_cb=lambda pn=profile_name, vid=video_id: self.open_video_folder(
                pn, vid
            ),
            context_menu=menu,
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
            self.append_log(f"Deleted video file: {video_id} in profile {profile_name}")
        self.rebuild_grid()

    def ignore_video(self, profile_name, video_id, ignored=True):
        ok = self.downloader.set_ignore_video_in_profile(profile_name, video_id, ignored)
        if not ok:
            QMessageBox.warning(self, "Error", "Video not found in metadata.")
        else:
            self.append_log(
                f"Video {video_id} in profile {profile_name} ignored={ignored}"
            )
        self.rebuild_grid()

    def delete_and_ignore_video(self, profile_name, video_id):
        self.downloader.delete_video_file_in_profile(profile_name, video_id)
        self.downloader.set_ignore_video_in_profile(profile_name, video_id, True)
        self.append_log(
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
        self.append_log(f"Copied video link to clipboard: {url}")
        QMessageBox.information(self, "Copied", "Video link copied to clipboard.")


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
