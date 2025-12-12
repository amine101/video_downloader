# interfaces/video_player_window.py

from PyQt6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QSlider,
    QListWidget,
    QSplitter,
    QSizePolicy,
    QCheckBox,
)
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtCore import Qt, pyqtSignal, QUrl


class ClickableVideoWidget(QVideoWidget):
    """
    QVideoWidget that toggles full-screen on double-click.
    """

    fullscreenToggled = pyqtSignal(bool)

    def mouseDoubleClickEvent(self, event):
        new_full = not self.isFullScreen()
        self.setFullScreen(new_full)
        self.fullscreenToggled.emit(new_full)
        super().mouseDoubleClickEvent(event)


class VideoPlayerWindow(QMainWindow):
    """
    Detached video player window.

    - Owns the visual player UI (video + controls + playlist).
    - Uses a shared QMediaPlayer + QAudioOutput (created by the main window).
    - Delegates playlist & metadata actions back to the main window via callbacks.
    """

    closed = pyqtSignal()

    def __init__(
        self,
        media_player: QMediaPlayer,
        audio_output: QAudioOutput,
        on_prev,
        on_next,
        on_toggle_favorite,
        on_repeat_clicked,
        on_media_finished,
        parent=None,
    ):
        super().__init__(parent)
        self.media_player = media_player
        self.audio_output = audio_output

        # callbacks into main window
        self.on_prev = on_prev
        self.on_next = on_next
        self.on_toggle_favorite = on_toggle_favorite
        self.on_repeat_clicked = on_repeat_clicked
        self.on_media_finished = on_media_finished

        self._duration_ms = 0
        self._has_current = False

        self.setWindowTitle("Video Player")

        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout()
        root_layout.setContentsMargins(6, 6, 6, 6)
        root_layout.setSpacing(6)
        central.setLayout(root_layout)

        # --- Now-playing label ---
        self.now_playing_label = QLabel("Now playing: (none)")
        root_layout.addWidget(self.now_playing_label)

        # --- Controls row (top) ---
        controls_row = QHBoxLayout()

        def style_control_button(btn: QPushButton):
            btn.setFixedSize(40, 40)
            btn.setStyleSheet(
                "QPushButton { font-size: 20px; padding: 4px; }"
            )

        # prev / play / stop / next (emoji)
        self.prev_button = QPushButton("⏮")
        self.prev_button.setToolTip("Previous video")
        self.prev_button.clicked.connect(self._on_prev_clicked)
        self.prev_button.setEnabled(False)
        style_control_button(self.prev_button)

        self.play_pause_button = QPushButton("▶")
        self.play_pause_button.setToolTip("Play / Pause")
        self.play_pause_button.clicked.connect(self._toggle_play_pause)
        style_control_button(self.play_pause_button)

        self.stop_button = QPushButton("⏹")
        self.stop_button.setToolTip("Stop")
        self.stop_button.clicked.connect(self._stop_playback)
        style_control_button(self.stop_button)

        self.next_button = QPushButton("⏭")
        self.next_button.setToolTip("Next video")
        self.next_button.clicked.connect(self._on_next_clicked)
        style_control_button(self.next_button)

        # favorite (heart)
        self.favorite_button = QPushButton("🤍")
        self.favorite_button.setToolTip("Toggle favorite for current video")
        self.favorite_button.clicked.connect(self._on_toggle_favorite_clicked)
        self.favorite_button.setEnabled(False)
        self.favorite_button.setFixedSize(40, 40)
        self.favorite_button.setStyleSheet(
            "QPushButton { font-size: 20px; padding: 4px; }"
        )

        # repeat mode (icons differ clearly)
        #   ➖ : no repeat
        #   1️⃣ : repeat current video
        #   🔁 : repeat playlist
        self.repeat_button = QPushButton("➖")
        self.repeat_button.setToolTip("No repeat")
        self.repeat_button.clicked.connect(self._on_repeat_clicked)
        self.repeat_button.setFixedSize(40, 40)
        self.repeat_button.setStyleSheet(
            "QPushButton { font-size: 20px; padding: 4px; }"
        )

        # playlist toggle
        self.playlist_toggle = QCheckBox("Playlist")
        self.playlist_toggle.setChecked(True)
        self.playlist_toggle.stateChanged.connect(self._on_playlist_toggled)

        controls_row.addWidget(self.prev_button)
        controls_row.addWidget(self.play_pause_button)
        controls_row.addWidget(self.stop_button)
        controls_row.addWidget(self.next_button)
        controls_row.addWidget(self.favorite_button)
        controls_row.addWidget(self.repeat_button)
        controls_row.addStretch(1)
        controls_row.addWidget(self.playlist_toggle)

        root_layout.addLayout(controls_row)

        # --- Time / seek / volume row ---
        seek_row = QHBoxLayout()

        self.time_label = QLabel("00:00 / 00:00")

        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setRange(0, 0)
        self.position_slider.sliderMoved.connect(self._seek_position)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(int(self.audio_output.volume() * 100))
        self.volume_slider.valueChanged.connect(self._on_volume_changed)

        seek_row.addWidget(self.time_label)
        seek_row.addWidget(self.position_slider, stretch=1)
        seek_row.addWidget(QLabel("Volume:"))
        seek_row.addWidget(self.volume_slider)

        root_layout.addLayout(seek_row)

        # --- Splitter: video on the left, playlist on the right ---
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # video widget
        self.video_widget = ClickableVideoWidget(self)
        self.video_widget.setMinimumSize(400, 250)
        self.video_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.video_widget.setStyleSheet("background-color: black;")
        self.video_widget.fullscreenToggled.connect(self._on_fullscreen_toggled)

        # playlist panel
        self.playlist_panel = QWidget()
        playlist_layout = QVBoxLayout()
        playlist_layout.setContentsMargins(4, 4, 4, 4)
        playlist_layout.setSpacing(4)
        self.playlist_panel.setLayout(playlist_layout)

        self.playlist_label = QLabel("Playlist")
        self.playlist_list = QListWidget()
        self.playlist_list.setAlternatingRowColors(True)

        playlist_layout.addWidget(self.playlist_label)
        playlist_layout.addWidget(self.playlist_list)

        self.splitter.addWidget(self.video_widget)
        self.splitter.addWidget(self.playlist_panel)

        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)

        root_layout.addWidget(self.splitter, stretch=1)

        # --- configure media player outputs and signals ---
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)

        self.media_player.positionChanged.connect(self._on_media_position_changed)
        self.media_player.durationChanged.connect(self._on_media_duration_changed)
        self.media_player.playbackStateChanged.connect(self._on_playback_state_changed)
        self.media_player.mediaStatusChanged.connect(self._on_media_status_changed)

    # ------------------------------------------------------------------
    # Callbacks and public API used by main window
    # ------------------------------------------------------------------

    def play_path(self, path: str):
        """
        Set media source to the given file path and start playback.
        """
        url = QUrl.fromLocalFile(path)
        self.media_player.setSource(url)
        self.media_player.play()

    def set_now_playing(self, profile_name: str | None, title: str | None, is_favorite: bool):
        """
        Update now-playing label and favorite button.
        """
        if not profile_name or not title:
            self.now_playing_label.setText("Now playing: (none)")
            self._has_current = False
            self.favorite_button.setEnabled(False)
            self.favorite_button.setText("🤍")
            return

        self.now_playing_label.setText(f"Now playing: [{profile_name}] {title}")
        self._has_current = True
        self.favorite_button.setEnabled(True)
        self.set_favorite(is_favorite)

    def set_favorite(self, is_favorite: bool, enabled: bool | None = None):
        """
        Update the heart icon (and optionally enabled state).
        """
        if enabled is not None:
            self.favorite_button.setEnabled(enabled)
        self.favorite_button.setText("❤️" if is_favorite else "🤍")

    def set_prev_enabled(self, enabled: bool):
        self.prev_button.setEnabled(enabled)

    def set_repeat_state(self, mode: str):
        """
        mode: "none" | "one" | "all"
        Icons:
          none -> ➖
          one  -> 1️⃣
          all  -> 🔁
        """
        if mode == "one":
            icon = "1️⃣"
            tip = "Repeat current video"
        elif mode == "all":
            icon = "🔁"
            tip = "Repeat playlist"
        else:
            icon = "➖"
            tip = "No repeat"

        self.repeat_button.setText(icon)
        self.repeat_button.setToolTip(tip)

    def set_playlist_items(self, items: list[str]):
        self.playlist_list.clear()
        self.playlist_list.addItems(items)

    # ------------------------------------------------------------------
    # Internal event handlers
    # ------------------------------------------------------------------

    def _on_prev_clicked(self):
        if self.on_prev:
            self.on_prev()

    def _on_next_clicked(self):
        if self.on_next:
            self.on_next()

    def _on_toggle_favorite_clicked(self):
        if self._has_current and self.on_toggle_favorite:
            self.on_toggle_favorite()

    def _on_repeat_clicked(self):
        if self.on_repeat_clicked:
            self.on_repeat_clicked()

    def _on_playlist_toggled(self, state: int):
        visible = state == Qt.CheckState.Checked
        self.playlist_panel.setVisible(visible)
        if visible:
            self.splitter.setStretchFactor(0, 3)
            self.splitter.setStretchFactor(1, 1)
        else:
            self.splitter.setStretchFactor(0, 1)
            self.splitter.setStretchFactor(1, 0)

    # --- media player events ---

    def _on_media_position_changed(self, position: int):
        self.position_slider.blockSignals(True)
        self.position_slider.setValue(position)
        self.position_slider.blockSignals(False)
        self._update_time_label(position, self._duration_ms)

    def _on_media_duration_changed(self, duration: int):
        self._duration_ms = duration
        self.position_slider.setRange(0, duration)
        self._update_time_label(self.media_player.position(), duration)

    def _on_playback_state_changed(self, state):
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.play_pause_button.setText("⏸")
        else:
            self.play_pause_button.setText("▶")

    def _on_media_status_changed(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.on_media_finished:
                self.on_media_finished()

    # --- low-level controls ---

    def _toggle_play_pause(self):
        state = self.media_player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        elif state in (
            QMediaPlayer.PlaybackState.PausedState,
            QMediaPlayer.PlaybackState.StoppedState,
        ):
            self.media_player.play()

    def _stop_playback(self):
        self.media_player.stop()

    def _seek_position(self, position: int):
        self.media_player.setPosition(position)

    def _on_volume_changed(self, value: int):
        self.audio_output.setVolume(max(0.0, min(1.0, value / 100.0)))

    def _update_time_label(self, current_ms: int, duration_ms: int):
        self.time_label.setText(
            f"{self._format_time(current_ms)} / {self._format_time(duration_ms)}"
        )

    @staticmethod
    def _format_time(ms: int) -> str:
        if ms < 0:
            ms = 0
        seconds = ms // 1000
        m = seconds // 60
        s = seconds % 60
        return f"{m:02d}:{s:02d}"

    def _on_fullscreen_toggled(self, is_fullscreen: bool):
        # Hook if you want to adapt UI when full-screen changes.
        pass

    # ------------------------------------------------------------------
    # Window lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event):
        """
        Treat window close as "hide", not destruction.

        - Audio keeps playing.
        - Main window can re-show this player later.
        """
        event.ignore()
        self.hide()
        self.closed.emit()
