# core/playlist_manager.py

import random
from collections import deque
from itertools import islice
from typing import Deque, List, Tuple, Optional, Iterable

from .metadata_manager import MetadataManager
from .player_metadata_manager import PlayerMetadataManager


class PlaylistManager:
    """
    FIFO playlist manager optimized for large queues.

    - Uses collections.deque for O(1) pops from the head.
    - Only stores (profile_name, video_id) tuples.
    - Provides iter_head(limit) so callers can inspect the "front" of the
      queue without copying the entire structure.
    """

    def __init__(self, metadata_mgr: MetadataManager, player_meta_mgr: PlayerMetadataManager):
        self.metadata_mgr = metadata_mgr
        self.player_meta_mgr = player_meta_mgr
        self._queue: Deque[Tuple[str, str]] = deque()

    # ---------- basic API ----------

    def __len__(self) -> int:
        return len(self._queue)

    def clear(self) -> None:
        self._queue.clear()

    def enqueue_video(self, profile_name: str, video_id: str) -> None:
        """
        Append a single video to the tail of the playlist.
        """
        self._queue.append((profile_name, video_id))

    def next_item(self) -> Optional[Tuple[str, str]]:
        """
        Pop the next item from the head of the queue.
        Returns (profile_name, video_id) or None if empty.
        """
        if not self._queue:
            return None
        return self._queue.popleft()

    def items(self) -> List[Tuple[str, str]]:
        """
        Full snapshot of the playlist as a list.

        NOTE:
            This is O(n) in playlist size. For very large queues it is
            preferable to use iter_head(limit) instead of items() to
            avoid copying everything.
        """
        return list(self._queue)

    def iter_head(self, limit: int) -> Iterable[Tuple[str, str]]:
        """
        Yield up to 'limit' entries from the head of the queue without
        allocating a full copy.

        This is the preferred API for UI rendering when you only need to
        show the first N items of a very large playlist.
        """
        if limit <= 0:
            return ()
        return islice(self._queue, 0, limit)

    # ---------- helpers ----------

    def _iter_profile_videos(self, profile_name: str, favorites_only: bool = False):
        """
        Yield (profile_name, video_id) for videos in a profile,
        applying player-specific flags (ignore, favorites) as needed.
        """
        videos = self.metadata_mgr.list_videos(profile_name)
        for video_id, info in videos:
            flags = self.player_meta_mgr.get_video_flags(profile_name, video_id)

            if flags.get("ignored", False):
                # skip ignored videos unless explicitly requested
                continue
            if favorites_only and not flags.get("favorite", False):
                continue

            yield profile_name, video_id

    # ---------- bulk enqueue ----------

    def enqueue_profile(
        self,
        profile_name: str,
        shuffle: bool = False,
        favorites_only: bool = False,
    ) -> int:
        """
        Enqueue all eligible videos from a profile.

        Returns:
            number of videos enqueued.
        """
        collected = list(self._iter_profile_videos(profile_name, favorites_only=favorites_only))
        if shuffle and collected:
            random.shuffle(collected)

        for item in collected:
            self._queue.append(item)

        return len(collected)

    def enqueue_collection(
        self,
        collection_name: str,
        shuffle: bool = False,
        favorites_only: bool = False,
    ) -> int:
        """
        Enqueue all eligible videos from all profiles in a collection.

        Returns:
            number of videos enqueued.
        """
        profiles = self.metadata_mgr.get_profiles()
        collected: List[Tuple[str, str]] = []

        for p in profiles:
            pname = p["profile_name"]
            try:
                coll = self.metadata_mgr.get_profile_collection(pname)
            except Exception:
                coll = p["meta"].get("collection") or getattr(
                    self.metadata_mgr, "default_collection", "default"
                )

            if coll != collection_name:
                continue

            for item in self._iter_profile_videos(pname, favorites_only=favorites_only):
                collected.append(item)

        if shuffle and collected:
            random.shuffle(collected)

        for item in collected:
            self._queue.append(item)

        return len(collected)
