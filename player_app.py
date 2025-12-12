# video_library_player.py

import os
import sys

from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QLabel,
    QPushButton,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QGridLayout,
    QVBoxLayout,
    QHBoxLayout,
    QFrame,
    QToolButton,
    QMenu,
    QSplitter,
    QComboBox,
    QGraphicsOpacityEffect,
    QTabWidget,
    QCheckBox,
    QMessageBox,
)
from PyQt6.QtGui import QPixmap, QAction, QActionGroup
from PyQt6.QtCore import Qt

from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput

from core.metadata_manager import MetadataManager
from core.player_metadata_manager import PlayerMetadataManager
from core.playlist_manager import PlaylistManager
from core.player_controller import PlayerController
from core.utils import open_folder, open_path, ensure_dir
from core.config import load_config, CONFIG_PATH, save_config, set_default_theme
from interfaces.grid_manager import GridManager
from interfaces.video_player_window import VideoPlayerWindow

APP_CONFIG = load_config()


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


class ThumbnailWidget(QWidget):
    """
    Thumbnail widget:
    - shows video thumbnail
    - bottom-left folder icon (open location)
    - center overlay text on hover (creation time)
    - left-click: play video
    - right-click: context menu
    - optional red "deleted" indicator
    - optional star badge for favorites
    - optional dim / badge for ignored videos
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
        favorite=False,
        ignored=False,
        parent=None,
    ):
        super(ThumbnailWidget, self).__init__(parent)
        self.play_cb = play_cb
        self.open_folder_cb = open_folder_cb
        self.context_menu = context_menu
        self.creation_time = creation_time or ""
        self.deleted_from_source = deleted_from_source
        self.favorite = favorite
        self.ignored = ignored

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        self.setLayout(grid)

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

        # Dim thumbnail if deleted or ignored
        if self.deleted_from_source or self.ignored:
            effect = QGraphicsOpacityEffect(self.thumb_label)
            effect.setOpacity(0.35)
            self.thumb_label.setGraphicsEffect(effect)

        # central "deleted" marker
        if self.deleted_from_source:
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
            self.deleted_icon_label.setToolTip("Video deleted (source or locally)")
            grid.addWidget(
                self.deleted_icon_label,
                0,
                0,
                alignment=Qt.AlignmentFlag.AlignCenter,
            )

        # favorite badge (top-right)
        if self.favorite:
            fav_label = QLabel("★")
            fav_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
            fav_label.setStyleSheet(
                "QLabel { "
                "background-color: rgba(255, 215, 0, 200); "
                "color: black; "
                "font-size: 16px; "
                "font-weight: bold; "
                "border-radius: 12px; "
                "padding: 2px 6px; "
                "}"
            )
            fav_label.setToolTip("Favorite")
            grid.addWidget(
                fav_label,
                0,
                0,
                alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
            )

        # ignored badge (bottom-right)
        if self.ignored and not self.deleted_from_source:
            ign_label = QLabel("⏭")
            ign_label.setAlignment(
                Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight
            )
            ign_label.setStyleSheet(
                "QLabel { "
                "background-color: rgba(128, 128, 128, 200); "
                "color: white; "
                "font-size: 14px; "
                "font-weight: bold; "
                "border-radius: 12px; "
                "padding: 2px 6px; "
                "}"
            )
            ign_label.setToolTip("Ignored in playlists")
            grid.addWidget(
                ign_label,
                0,
                0,
                alignment=Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight,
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


class ProfileSectionWidget(QFrame):
    """
    One profile section in the grid (player version).

    - No downloader status.
    - Header actions:
        - Play all
        - Add all to playlist
        - Play favorites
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
        self.collection_label = QLabel(f"Collection: {self.collection}")

        self.play_all_button = QPushButton("Play all")
        self.play_all_button.setFixedWidth(80)
        self.play_all_button.clicked.connect(self.play_all_clicked)

        self.add_all_button = QPushButton("Add all")
        self.add_all_button.setFixedWidth(80)
        self.add_all_button.clicked.connect(self.add_all_clicked)

        self.play_fav_button = QPushButton("Play favorites")
        self.play_fav_button.setFixedWidth(110)
        self.play_fav_button.clicked.connect(self.play_favorites_clicked)

        self.toggle_button = QPushButton("Show all" if not self.expanded else "Show less")
        self.toggle_button.setFixedWidth(90)
        self.toggle_button.clicked.connect(self.toggle_expanded)

        header_layout.addWidget(title_label)
        header_layout.addStretch(1)
        header_layout.addWidget(self.count_label)
        header_layout.addWidget(self.collection_label)
        header_layout.addWidget(self.play_all_button)
        header_layout.addWidget(self.add_all_button)
        header_layout.addWidget(self.play_fav_button)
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
            self.tiles_layout.addWidget(tile, row, col, alignment=Qt.AlignmentFlag.AlignLeft)
            col += 1
            if col >= columns:
                col = 0
                row += 1

    def toggle_expanded(self):
        self.expanded = not self.expanded
        self.main_window.profile_expanded[self.profile_name] = self.expanded
        self.toggle_button.setText("Show less" if self.expanded else "Show all")
        self.rebuild_tiles()

    def play_all_clicked(self):
        self.main_window.play_profile(self.profile_name, favorites_only=False)

    def add_all_clicked(self):
        self.main_window.add_profile_to_playlist(self.profile_name, favorites_only=False)

    def play_favorites_clicked(self):
        self.main_window.play_profile(self.profile_name, favorites_only=True)


class VideoLibraryPlayer(QMainWindow):
    """
    Main window for VideoLibraryPlayer.

    - No downloader logic.
    - Uses detached VideoPlayerWindow for playback & playlist.
    - Uses MetadataManager + PlayerMetadataManager + PlaylistManager + PlayerController.
    """

    # limit how many playlist entries we render in the UI,
    # to keep things snappy for very large queues
    PLAYLIST_DISPLAY_LIMIT = 5000

    def __init__(self, download_root, parent=None):
        super(VideoLibraryPlayer, self).__init__(parent)

        self.download_root = os.path.abspath(download_root)
        ensure_dir(self.download_root)

        self.meta_mgr = MetadataManager(self.download_root)
        self.player_meta_mgr = PlayerMetadataManager(
            self.download_root, metadata_mgr=self.meta_mgr
        )
        self.grid_manager = GridManager(APP_CONFIG)
        self.grid_manager.set_mode("medium")

        self.playlist_mgr = PlaylistManager(self.meta_mgr, self.player_meta_mgr)

        # media player shared with detached window
        self.media_player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)

        # grid-related
        self.columns = 1
        self.profile_expanded = {}

        # playback tracking
        self.current_profile_name = None
        self.current_video_id = None
        self.play_history = []
        self._suppress_history_update = False

        # repeat mode: "none" / "one" / "all"
        self.repeat_mode = "none"

        # shuffle flag
        self.shuffle_enabled = False

        # cache for title resolution to avoid repeated disk I/O on large playlists
        # key: (profile_name, video_id) -> title string
        self.video_title_cache = {}

        # theming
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

        self.setWindowTitle("VideoLibraryPlayer")

        win_cfg = gui_cfg.get("window", {})
        default_w = win_cfg.get("default_width", 1300)
        default_h = win_cfg.get("default_height", 850)
        min_w = win_cfg.get("min_width", 1150)
        min_h = win_cfg.get("min_height", 750)

        self.resize(default_w, default_h)
        self.setMinimumSize(min_w, min_h)

        self._init_menubar()
        self._init_ui()

        # Detached player window (always used)
        self.player_window = VideoPlayerWindow(
            self.media_player,
            self.audio_output,
            on_prev=self.play_prev_clicked,
            on_next=self.play_next_clicked,
            on_toggle_favorite=self.on_favorite_clicked,
            on_repeat_clicked=self.cycle_repeat_mode,
            on_media_finished=self._on_media_finished,
            parent=self,
        )
        self.player_window.closed.connect(self.on_player_closed)
        self.player_window.show()
        self.player_window.set_repeat_state(self.repeat_mode)

        # player controller
        self.player_controller = PlayerController(
            self.meta_mgr,
            self.player_meta_mgr,
            self.playlist_mgr,
            log_cb=self.append_log,
            now_playing_cb=self._on_now_playing,
            play_path_cb=self.player_window.play_path,
        )

        # apply theme
        if self.current_theme in self.theme_actions:
            self.theme_actions[self.current_theme].setChecked(True)
        self.apply_theme(self.current_theme)

    # ---------- menubar / theme ----------

    def _init_menubar(self):
        menu_bar = self.menuBar()

        # Options menu
        options_menu = menu_bar.addMenu("Options")

        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)
        options_menu.addAction(settings_action)

        open_root_action = QAction("Open library folder", self)
        open_root_action.triggered.connect(self.open_download_root)
        options_menu.addAction(open_root_action)

        show_player_action = QAction("Show player window", self)
        show_player_action.triggered.connect(self.show_player_window)
        options_menu.addAction(show_player_action)

        # View menu (only themes here)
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
            self.append_log(f"Theme switched to '{theme_key}'.")

    def open_settings(self):
        if not os.path.isfile(CONFIG_PATH):
            save_config()
        open_path(CONFIG_PATH)

    def open_download_root(self):
        open_folder(self.download_root)

    # ---------- player window visibility ----------

    def show_player_window(self):
        """
        Ensure the detached player window is visible and focused.
        """
        if self.player_window.isHidden():
            self.player_window.showNormal()
        self.player_window.raise_()
        self.player_window.activateWindow()

    def on_player_closed(self):
        """
        Called when the user closes (hides) the player window.
        Playback continues in background; user can call show_player_window()
        via menu or button.
        """
        self.append_log("Video player window hidden. Use 'Show player window' to open it again.")

    # ---------- UI setup ----------

    def _init_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)

        main_layout = QHBoxLayout()
        central.setLayout(main_layout)

        # Left side: vertical splitter (Library + Profiles & Videos)
        left_splitter = QSplitter(Qt.Orientation.Vertical)

        # --- Library section (info + playlist controls) ---
        lib_content = QWidget()
        lib_layout = QVBoxLayout()
        lib_layout.setContentsMargins(6, 6, 6, 6)
        lib_layout.setSpacing(6)
        lib_content.setLayout(lib_layout)

        # library root row
        root_row = QHBoxLayout()
        root_label = QLabel("Library root:")
        self.download_root_edit = QLineEdit(self.download_root)
        self.download_root_edit.setReadOnly(True)
        open_root_btn = QPushButton("Open folder")
        open_root_btn.clicked.connect(self.open_download_root)

        root_row.addWidget(root_label)
        root_row.addWidget(self.download_root_edit)
        root_row.addWidget(open_root_btn)
        lib_layout.addLayout(root_row)

        # playlist controls row
        controls_row = QHBoxLayout()
        self.play_next_button = QPushButton("Play next")
        self.play_next_button.clicked.connect(self.play_next_clicked)

        self.clear_playlist_button = QPushButton("Clear playlist")
        self.clear_playlist_button.clicked.connect(self.clear_playlist_clicked)

        self.shuffle_checkbox = QCheckBox("Shuffle enqueue")
        self.shuffle_checkbox.stateChanged.connect(self.on_shuffle_changed)

        controls_row.addWidget(self.play_next_button)
        controls_row.addWidget(self.clear_playlist_button)
        controls_row.addStretch(1)
        controls_row.addWidget(self.shuffle_checkbox)
        lib_layout.addLayout(controls_row)

        # show player button
        player_row = QHBoxLayout()
        self.show_player_button = QPushButton("Show Player")
        self.show_player_button.clicked.connect(self.show_player_window)
        player_row.addWidget(self.show_player_button)
        player_row.addStretch(1)
        lib_layout.addLayout(player_row)

        # labels
        self.now_playing_label = QLabel("Now playing: (none)")
        self.playlist_info_label = QLabel("Playlist: 0 items")

        lib_layout.addWidget(self.now_playing_label)
        lib_layout.addWidget(self.playlist_info_label)

        self.library_section = CollapsibleSection("Library", lib_content)

        # --- Profiles & Videos section ---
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

        # All Profiles tab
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

        # Collections tab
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
        min_lib_h = sections_cfg.get("download", 200)
        min_pf_h = sections_cfg.get("profiles", 250)
        self.library_section.setMinimumHeight(min_lib_h)
        self.grid_section.setMinimumHeight(min_pf_h)

        left_splitter.addWidget(self.library_section)
        left_splitter.addWidget(self.grid_section)
        self.left_splitter = left_splitter

        # Right side: log panel
        log_min_width = APP_CONFIG.get("gui", {}).get("log_panel_min_width", 260)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumWidth(log_min_width)
        self.log_text.setPlaceholderText("Player logs will appear here...")

        # Main horizontal splitter
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(self.left_splitter)
        self.main_splitter.addWidget(self.log_text)
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 2)

        main_layout.addWidget(self.main_splitter)
        self._apply_initial_splitter_sizes()

        sizes = self.main_splitter.sizes()
        if sizes:
            left_width = sizes[0]
        else:
            left_width = int(self.width() * 0.75)
        self.columns = self.grid_manager.calc_columns(left_width)

        self.rebuild_grid()
        self.update_playlist_info()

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

        dl_prop = height_left_cfg.get("download", 0.35)
        pf_prop = height_left_cfg.get("profiles", 0.65)
        if dl_prop + pf_prop > 0:
            dl_h = int(h * dl_prop)
            pf_h = int(h * pf_prop)
            self.left_splitter.setSizes([dl_h, pf_h])

    # ---------- logging ----------

    def append_log(self, message: str):
        self.log_text.appendPlainText(message)
        cursor = self.log_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    # ---------- grid mode & columns ----------

    def on_grid_mode_changed(self, text):
        self.grid_manager.set_mode(text.lower())

        sizes = self.main_splitter.sizes()
        if sizes:
            left_width = sizes[0]
        else:
            left_width = int(self.width() * 0.75)

        new_cols = self.grid_manager.calc_columns(left_width)
        self.columns = new_cols
        self.grid_manager.clear_profile_orientation_cache()
        self.rebuild_grid()

        self.append_log(
            f"Grid configuration changed to '{text}' using {new_cols} columns."
        )

    # ---------- playlist / playback controls ----------

    def on_shuffle_changed(self, state):
        self.shuffle_enabled = (state == Qt.CheckState.Checked)
        self.append_log(f"Shuffle enqueue set to {self.shuffle_enabled}.")

    def cycle_repeat_mode(self):
        if self.repeat_mode == "none":
            self.repeat_mode = "one"
        elif self.repeat_mode == "one":
            self.repeat_mode = "all"
        else:
            self.repeat_mode = "none"

        self.player_window.set_repeat_state(self.repeat_mode)

    def _on_media_finished(self):
        """
        Called by the VideoPlayerWindow when QMediaPlayer reaches EndOfMedia.
        Handles repeat modes and advances playlist via PlayerController.
        """
        if self.repeat_mode == "one":
            if self.current_profile_name and self.current_video_id:
                self.player_controller.play_video_now(
                    self.current_profile_name, self.current_video_id
                )
                self.update_playlist_info()
        elif self.repeat_mode == "all":
            if self.current_profile_name and self.current_video_id:
                self.playlist_mgr.enqueue_video(
                    self.current_profile_name, self.current_video_id
                )
            self.player_controller.play_next()
            self.update_playlist_info()
        else:
            # no repeat
            self.player_controller.play_next()
            self.update_playlist_info()

    def play_next_clicked(self):
        self.player_controller.play_next()
        self.update_playlist_info()

    def play_prev_clicked(self):
        """
        Jump to the previous video in play history (if any).
        """
        if len(self.play_history) < 2:
            return
        self.play_history.pop()
        prev_profile, prev_video = self.play_history[-1]
        self._suppress_history_update = True
        self.player_controller.play_video_now(prev_profile, prev_video)
        self._suppress_history_update = False
        self.update_playlist_info()

    def clear_playlist_clicked(self):
        n = len(self.playlist_mgr)
        self.playlist_mgr.clear()
        self.update_playlist_info()
        self.append_log(f"Cleared playlist ({n} items).")
        self._on_now_playing(None, None, None)

    def update_playlist_info(self):
        n = len(self.playlist_mgr)
        self.playlist_info_label.setText(f"Playlist: {n} item{'s' if n != 1 else ''}")
        self.update_playlist_view()

    def _get_video_title(self, profile_name: str, video_id: str) -> str:
        """
        Resolve a human-friendly title for (profile_name, video_id), with
        aggressive caching so that playlist redraws don't keep re-reading
        JSON from disk.
        """
        key = (profile_name, video_id)
        if key in self.video_title_cache:
            return self.video_title_cache[key]

        # Load once per profile and cache all titles at once
        meta = self.meta_mgr.load_profile(profile_name) or {}
        videos = meta.get("videos") or {}

        for vid, info in videos.items():
            title = info.get("title") or info.get("description") or vid
            self.video_title_cache[(profile_name, vid)] = title

        return self.video_title_cache.get(key, video_id)

    def update_playlist_view(self):
        """
        Render only the first PLAYLIST_DISPLAY_LIMIT items in the detached
        player's playlist view to avoid huge UI stalls with large queues.
        Uses PlaylistManager.iter_head() to avoid copying the entire queue.
        """
        total = len(self.playlist_mgr)
        items = []

        for idx, (profile_name, video_id) in enumerate(
            self.playlist_mgr.iter_head(self.PLAYLIST_DISPLAY_LIMIT)
        ):
            title = self._get_video_title(profile_name, video_id)
            items.append(f"[{profile_name}] {title}")

        if total > self.PLAYLIST_DISPLAY_LIMIT:
            remaining = total - self.PLAYLIST_DISPLAY_LIMIT
            items.append(f"... ({remaining} more in queue)")

        if hasattr(self, "player_window") and self.player_window is not None:
            self.player_window.set_playlist_items(items)

    def _on_now_playing(self, profile_name, video_id, info):
        # Now playing label (in main window)
        if not profile_name or not video_id or not info:
            self.now_playing_label.setText("Now playing: (none)")
            self.current_profile_name = None
            self.current_video_id = None
            self.player_window.set_prev_enabled(False)
            self.player_window.set_favorite(False, enabled=False)
            self.player_window.set_now_playing(None, None, False)
            return

        title = info.get("title") or info.get("description") or video_id
        self.now_playing_label.setText(f"Now playing: [{profile_name}] {title}")

        self.current_profile_name = profile_name
        self.current_video_id = video_id

        # history
        if not self._suppress_history_update:
            if not self.play_history or self.play_history[-1] != (profile_name, video_id):
                self.play_history.append((profile_name, video_id))

        has_prev = len(self.play_history) > 1
        self.player_window.set_prev_enabled(has_prev)

        # favorite state for current video
        is_fav = self.player_meta_mgr.is_favorite(profile_name, video_id)
        self.player_window.set_now_playing(profile_name, title, is_fav)

        # if the user had hidden the player while audio is running, bring it back
        if self.player_window.isHidden():
            self.show_player_window()

    # ---------- favorite toggle from player ----------

    def on_favorite_clicked(self):
        if not self.current_profile_name or not self.current_video_id:
            return
        # avoid heavy grid rebuild while video is playing
        self.toggle_favorite(self.current_profile_name, self.current_video_id, rebuild_grid=False)

    # ---------- collections helpers ----------

    def get_existing_collections(self):
        profiles = self.meta_mgr.get_profiles()
        collections = set()
        for p in profiles:
            pname = p["profile_name"]
            try:
                coll = self.meta_mgr.get_profile_collection(pname)
            except Exception:
                coll = p["meta"].get("collection") or getattr(
                    self.meta_mgr, "default_collection", "default"
                )
            if coll:
                collections.add(coll)
        return sorted(collections)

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

    def rebuild_grid(self):
        all_scroll_pos = self.all_scroll.verticalScrollBar().value()
        coll_scroll_pos = self.collections_scroll.verticalScrollBar().value()

        self.clear_grid()

        profiles = self.meta_mgr.get_profiles()
        if not profiles:
            msg1 = QLabel("No profiles found yet. Run the downloader first.")
            self.all_profiles_layout.addWidget(msg1)
            msg2 = QLabel("No collections yet. Run the downloader first.")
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
            self._attach_collection_context_menu(coll_section, collection_name)
            self.collections_layout.addWidget(coll_section)

        self.collections_layout.addStretch(1)

        self.all_scroll.verticalScrollBar().setValue(all_scroll_pos)
        self.collections_scroll.verticalScrollBar().setValue(coll_scroll_pos)

    def _attach_collection_context_menu(self, coll_section: CollapsibleSection, collection_name: str):
        btn = coll_section.toggle_button
        btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        def show_menu(pos):
            menu = QMenu(btn)
            act_play = QAction("Play collection", menu)
            act_add = QAction("Add collection to playlist", menu)

            act_play.triggered.connect(
                lambda _checked=False, cname=collection_name: self.play_collection(
                    cname
                )
            )
            act_add.triggered.connect(
                lambda _checked=False, cname=collection_name: self.add_collection_to_playlist(
                    cname
                )
            )

            menu.addAction(act_play)
            menu.addAction(act_add)

            menu.exec(btn.mapToGlobal(pos))

        btn.customContextMenuRequested.connect(show_menu)

    # ---------- video tile creation & actions ----------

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

        flags = self.player_meta_mgr.get_video_flags(profile_name, video_id)
        favorite = bool(flags.get("favorite", False))
        ignored = bool(flags.get("ignored", False))
        deleted_local = bool(flags.get("deleted_local", False))
        deleted_remote = bool(info.get("deleted_remote", False))
        deleted_combined = deleted_remote or deleted_local

        menu = QMenu(frame)

        act_play_now = QAction("Play now", menu)
        act_play_now.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.play_video_now(
                pn, vid
            )
        )
        menu.addAction(act_play_now)

        act_add = QAction("Add to playlist", menu)
        act_add.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.add_video_to_playlist(
                pn, vid
            )
        )
        menu.addAction(act_add)

        fav_label = "Unmark favorite" if favorite else "Mark as favorite"
        act_fav = QAction(fav_label, menu)
        act_fav.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.toggle_favorite(
                pn, vid
            )
        )
        menu.addAction(act_fav)

        ign_label = "Unskip (include in playlists)" if ignored else "Skip (ignore in playlists)"
        act_ign = QAction(ign_label, menu)
        act_ign.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.toggle_ignore(
                pn, vid
            )
        )
        menu.addAction(act_ign)

        act_del = QAction("Delete video file", menu)
        act_del.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.delete_video_file(
                pn, vid
            )
        )
        menu.addAction(act_del)

        act_open = QAction("Open file location", menu)
        act_open.triggered.connect(
            lambda _checked=False, pn=profile_name, vid=video_id: self.open_video_folder(
                pn, vid
            )
        )
        menu.addAction(act_open)

        creation_time = info.get("creation_time") or ""
        thumb_widget = ThumbnailWidget(
            raw_pixmap,
            creation_time,
            play_cb=lambda pn=profile_name, vid=video_id: self.play_video_now(pn, vid),
            open_folder_cb=lambda pn=profile_name, vid=video_id: self.open_video_folder(
                pn, vid
            ),
            context_menu=menu,
            width=thumb_w,
            height=thumb_h,
            deleted_from_source=deleted_combined,
            favorite=favorite,
            ignored=ignored,
        )

        frame_layout.addWidget(thumb_widget)
        return frame

    # ---------- per-video actions ----------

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
        meta = self.meta_mgr.load_profile(profile_name)
        if not meta:
            QMessageBox.warning(self, "Error", "Profile not found in metadata.")
            return

        path = self.meta_mgr.get_video_full_path(profile_name, video_id)
        if not path or not os.path.exists(path):
            QMessageBox.information(self, "Missing file", "Video file is already missing.")
            self.player_meta_mgr.mark_deleted_local(profile_name, video_id)
            self.rebuild_grid()
            return

        title = meta.get("videos", {}).get(video_id, {}).get("title") or video_id

        reply = QMessageBox.question(
            self,
            "Delete video",
            f"Delete local file for:\n\n[{profile_name}] {title}\n\n"
            "This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        try:
            os.remove(path)
            self.append_log(
                f"Deleted local file for video '{video_id}' in profile '{profile_name}'."
            )
            self.player_meta_mgr.mark_deleted_local(profile_name, video_id)
        except Exception as e:
            QMessageBox.warning(
                self,
                "Error",
                f"Failed to delete file:\n{e}",
            )
            return

        self.rebuild_grid()

    def play_video_now(self, profile_name, video_id):
        self.player_controller.play_video_now(profile_name, video_id)
        self.update_playlist_info()

    def add_video_to_playlist(self, profile_name, video_id):
        flags = self.player_meta_mgr.get_video_flags(profile_name, video_id)
        if flags.get("ignored", False):
            self.append_log(
                f"Video {video_id} in profile {profile_name} is marked as ignored; "
                f"still adding to playlist because user requested it explicitly."
            )
        self.playlist_mgr.enqueue_video(profile_name, video_id)
        self.update_playlist_info()
        self.append_log(
            f"Enqueued single video: [{profile_name}] {video_id}. "
            f"Playlist length: {len(self.playlist_mgr)}"
        )

    def toggle_favorite(self, profile_name, video_id, rebuild_grid: bool = True):
        current = self.player_meta_mgr.is_favorite(profile_name, video_id)
        self.player_meta_mgr.set_video_flag(
            profile_name, video_id, "favorite", not current
        )
        self.append_log(
            f"Video {video_id} in profile {profile_name} favorite={not current}"
        )

        if rebuild_grid:
            self.rebuild_grid()

        if (
            self.current_profile_name == profile_name
            and self.current_video_id == video_id
        ):
            self.player_window.set_favorite(not current, enabled=True)

        if (profile_name, video_id) in self.video_title_cache:
            # keeping title text unchanged for now, but cache is in sync
            pass

    def toggle_ignore(self, profile_name, video_id):
        current = self.player_meta_mgr.is_ignored(profile_name, video_id)
        self.player_meta_mgr.set_video_flag(
            profile_name, video_id, "ignored", not current
        )
        self.append_log(
            f"Video {video_id} in profile {profile_name} ignored={not current}"
        )
        self.rebuild_grid()

    # ---------- profile / collection actions ----------

    def play_profile(self, profile_name: str, favorites_only: bool = False):
        count = self.playlist_mgr.enqueue_profile(
            profile_name,
            shuffle=self.shuffle_enabled,
            favorites_only=favorites_only,
        )
        self.update_playlist_info()
        self.append_log(
            f"Enqueued profile '{profile_name}' ({count} videos, favorites_only={favorites_only}, shuffle={self.shuffle_enabled})."
        )
        self.player_controller.play_next()
        self.update_playlist_info()

    def add_profile_to_playlist(self, profile_name: str, favorites_only: bool = False):
        count = self.playlist_mgr.enqueue_profile(
            profile_name,
            shuffle=self.shuffle_enabled,
            favorites_only=favorites_only,
        )
        self.update_playlist_info()
        self.append_log(
            f"Added profile '{profile_name}' to playlist "
            f"({count} videos, favorites_only={favorites_only}, shuffle={self.shuffle_enabled})."
        )

    def play_collection(self, collection_name: str, favorites_only: bool = False):
        count = self.playlist_mgr.enqueue_collection(
            collection_name,
            shuffle=self.shuffle_enabled,
            favorites_only=favorites_only,
        )
        self.update_playlist_info()
        self.append_log(
            f"Enqueued collection '{collection_name}' ({count} videos, favorites_only={favorites_only}, shuffle={self.shuffle_enabled})."
        )
        self.player_controller.play_next()
        self.update_playlist_info()

    def add_collection_to_playlist(self, collection_name: str, favorites_only: bool = False):
        count = self.playlist_mgr.enqueue_collection(
            collection_name,
            shuffle=self.shuffle_enabled,
            favorites_only=favorites_only,
        )
        self.update_playlist_info()
        self.append_log(
            f"Added collection '{collection_name}' to playlist "
            f"({count} videos, favorites_only={favorites_only}, shuffle={self.shuffle_enabled})."
        )

    # ---------- resize ----------

    def resizeEvent(self, event):
        super(VideoLibraryPlayer, self).resizeEvent(event)

        sizes = self.main_splitter.sizes()
        if sizes:
            left_width = sizes[0]
        else:
            left_width = int(self.width() * 0.75)

        new_columns = self.grid_manager.calc_columns(left_width)
        if new_columns != self.columns:
            self.columns = new_columns
            self.rebuild_grid()


def run_video_library_player():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    cfg = load_config()
    download_root = cfg["paths"]["download_root"]
    ensure_dir(download_root)

    win = VideoLibraryPlayer(download_root)
    win.show()
    app.exec()


if __name__ == "__main__":
    run_video_library_player()
