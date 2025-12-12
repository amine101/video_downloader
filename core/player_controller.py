# core/player_controller.py

import os
from typing import Callable, Optional, Dict, Any

from .metadata_manager import MetadataManager
from .player_metadata_manager import PlayerMetadataManager
from .playlist_manager import PlaylistManager
from .utils import open_path, now_iso


class PlayerController:
    """
    Orchestrates high-level playback behaviour:

    - Knows about:
        - MetadataManager  (videos, file paths, titles)
        - PlayerMetadataManager (favorites, ignored, stats)
        - PlaylistManager (queue)
    - Delegates actual media playback to a callback: play_path_cb(path).
    - Notifies the UI via now_playing_cb(profile_name, video_id, info).
    - Logs via log_cb(message).
    """

    def __init__(
        self,
        metadata_mgr: MetadataManager,
        player_meta_mgr: PlayerMetadataManager,
        playlist_mgr: PlaylistManager,
        log_cb: Optional[Callable[[str], None]] = None,
        now_playing_cb: Optional[Callable[[Optional[str], Optional[str], Optional[Dict[str, Any]]], None]] = None,
        play_path_cb: Optional[Callable[[str], None]] = None,
    ):
        self.metadata_mgr = metadata_mgr
        self.player_meta_mgr = player_meta_mgr
        self.playlist_mgr = playlist_mgr
        self.log_cb = log_cb or (lambda msg: None)
        self.now_playing_cb = now_playing_cb or (lambda a, b, c: None)
        self.play_path_cb = play_path_cb or open_path

    # ---------- core operations ----------

    def play_video_now(self, profile_name: str, video_id: str) -> None:
        """
        Play a specific video immediately (outside normal queue order).

        This still:
        - Updates play_count and last_played.
        - Notifies the UI about now playing.
        """
        meta = self.metadata_mgr.load_profile(profile_name)
        if not meta:
            self.log_cb(f"[Player] Profile '{profile_name}' not found in metadata.")
            self.now_playing_cb(None, None, None)
            return

        videos = meta.get("videos", {})
        info = videos.get(video_id)
        if not info:
            self.log_cb(f"[Player] Video '{video_id}' not found in profile '{profile_name}'.")
            self.now_playing_cb(None, None, None)
            return

        path = self.metadata_mgr.get_video_full_path(profile_name, video_id)
        if not path or not os.path.exists(path):
            self.log_cb(
                f"[Player] File for video '{video_id}' in profile '{profile_name}' is missing."
            )
            # Mark as deleted locally in our player metadata to influence UI.
            self.player_meta_mgr.mark_deleted_local(profile_name, video_id)
            self.now_playing_cb(None, None, None)
            return

        # Update player stats
        self.player_meta_mgr.increment_play_count(profile_name, video_id)
        self.player_meta_mgr.set_last_played(profile_name, video_id, now_iso())

        # Notify UI then start playback
        self.now_playing_cb(profile_name, video_id, info)
        self.play_path_cb(path)

        self.log_cb(
            f"[Player] Playing video '{video_id}' from profile '{profile_name}'."
        )

    def play_next(self) -> None:
        """
        Pop the next item from the playlist and play it.

        If the file is missing, we mark it deleted and continue recursively
        to the next item until either we find a playable file or the queue
        is exhausted.
        """
        # guard against pathological recursion in case of many missing files
        attempts = 0
        max_attempts = 1000

        while attempts < max_attempts:
            attempts += 1
            item = self.playlist_mgr.next_item()
            if not item:
                self.log_cb("[Player] Playlist finished or empty.")
                self.now_playing_cb(None, None, None)
                return

            profile_name, video_id = item
            meta = self.metadata_mgr.load_profile(profile_name)
            if not meta:
                self.log_cb(
                    f"[Player] Skipping item: profile '{profile_name}' not found."
                )
                continue

            videos = meta.get("videos", {})
            info = videos.get(video_id)
            if not info:
                self.log_cb(
                    f"[Player] Skipping item: video '{video_id}' not found in profile '{profile_name}'."
                )
                continue

            path = self.metadata_mgr.get_video_full_path(profile_name, video_id)
            if not path or not os.path.exists(path):
                self.log_cb(
                    f"[Player] Skipping item: missing file for video '{video_id}' "
                    f"in profile '{profile_name}'. Marking deleted_local."
                )
                self.player_meta_mgr.mark_deleted_local(profile_name, video_id)
                continue

            # valid playable item
            self.player_meta_mgr.increment_play_count(profile_name, video_id)
            self.player_meta_mgr.set_last_played(profile_name, video_id, now_iso())
            self.now_playing_cb(profile_name, video_id, info)
            self.play_path_cb(path)
            self.log_cb(
                f"[Player] Playing next from playlist: '{video_id}' in profile '{profile_name}'."
            )
            return

        # If we ever hit this, something is pathological in the queue.
        self.log_cb(
            "[Player] Aborted play_next after too many attempts; queue likely corrupted."
        )
        self.now_playing_cb(None, None, None)
