# core/player_metadata_manager.py

import os
import json
import time
from typing import Dict, Any, Optional

from .utils import ensure_dir, now_iso
from .metadata_manager import MetadataManager, _atomic_write_json


class PlayerMetadataManager:
    """
    Player-specific metadata stored per profile, alongside downloader metadata.

    For each profile directory we maintain:
        <profile_dir>/_player_metadata.json

    Structure:
        {
          "profile_name": "<folder_name>",
          "videos": {
            "<video_id>": {
              "favorite": bool,
              "ignored": bool,
              "play_count": int,
              "last_played": ISO_STRING,
              "deleted_local": bool
            }
          }
        }

    This file is *purely* additive and does not interfere with the downloader’s
    own _metadata.json / _root_metadata.json structures.
    """

    def __init__(self, download_root: str, metadata_mgr: MetadataManager):
        self.download_root = os.path.abspath(download_root)
        ensure_dir(self.download_root)
        self.metadata_mgr = metadata_mgr

        # file name inside each profile folder
        self.player_meta_filename = "_player_metadata.json"

    # ---------- helpers ----------

    def _profile_dir(self, profile_name: str) -> str:
        return self.metadata_mgr.get_profile_dir(profile_name)

    def _player_meta_path(self, profile_name: str) -> str:
        return os.path.join(self._profile_dir(profile_name), self.player_meta_filename)

    # ---------- load / save ----------

    def load_profile_player_meta(self, profile_name: str) -> Dict[str, Any]:
        """
        Load player metadata for a profile. Returns dict (never None).
        """
        path = self._player_meta_path(profile_name)
        if not os.path.exists(path):
            return {
                "profile_name": profile_name,
                "videos": {},
            }

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {"profile_name": profile_name, "videos": {}}

        data.setdefault("profile_name", profile_name)
        data.setdefault("videos", {})
        return data

    def save_profile_player_meta(self, profile_name: str, data: Dict[str, Any]) -> None:
        """
        Save player metadata atomically.
        """
        path = self._player_meta_path(profile_name)
        ensure_dir(os.path.dirname(path))

        data.setdefault("profile_name", profile_name)
        data.setdefault("videos", {})
        _atomic_write_json(path, data)

    # ---------- per-video flags ----------

    def get_video_flags(self, profile_name: str, video_id: str) -> Dict[str, Any]:
        """
        Return flags for a given video (never None).
        """
        meta = self.load_profile_player_meta(profile_name)
        videos = meta.setdefault("videos", {})
        return videos.get(video_id, {})

    def _update_video_flags(
        self,
        profile_name: str,
        video_id: str,
        mutator,
    ) -> Dict[str, Any]:
        """
        Internal helper: load profile meta, mutate flags for one video via callable,
        then save and return the updated flags.
        """
        meta = self.load_profile_player_meta(profile_name)
        videos = meta.setdefault("videos", {})
        flags = videos.get(video_id, {})
        flags = dict(flags)  # shallow copy
        mutator(flags)
        videos[video_id] = flags
        self.save_profile_player_meta(profile_name, meta)
        return flags

    def set_video_flag(
        self,
        profile_name: str,
        video_id: str,
        key: str,
        value: Any,
    ) -> Dict[str, Any]:
        """
        Generic setter for any player flag on a video.
        """
        def mutate(flags: Dict[str, Any]):
            flags[key] = value

        return self._update_video_flags(profile_name, video_id, mutate)

    def increment_play_count(self, profile_name: str, video_id: str) -> Dict[str, Any]:
        """
        Increment play_count for a video (initializes at 0).
        """
        def mutate(flags: Dict[str, Any]):
            flags["play_count"] = int(flags.get("play_count") or 0) + 1

        return self._update_video_flags(profile_name, video_id, mutate)

    def set_last_played(self, profile_name: str, video_id: str, ts_iso: Optional[str] = None) -> Dict[str, Any]:
        """
        Set last_played to the provided ISO timestamp or now if omitted.
        """
        if ts_iso is None:
            ts_iso = now_iso()

        def mutate(flags: Dict[str, Any]):
            flags["last_played"] = ts_iso

        return self._update_video_flags(profile_name, video_id, mutate)

    def mark_deleted_local(self, profile_name: str, video_id: str) -> Dict[str, Any]:
        """
        Mark this video as deleted locally.
        """
        def mutate(flags: Dict[str, Any]):
            flags["deleted_local"] = True

        return self._update_video_flags(profile_name, video_id, mutate)

    # ---------- convenience accessors ----------

    def is_favorite(self, profile_name: str, video_id: str) -> bool:
        flags = self.get_video_flags(profile_name, video_id)
        return bool(flags.get("favorite", False))

    def is_ignored(self, profile_name: str, video_id: str) -> bool:
        flags = self.get_video_flags(profile_name, video_id)
        return bool(flags.get("ignored", False))
