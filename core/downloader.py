# core/downloader.py

import os
import urllib.request
from urllib.parse import urlparse
from typing import Optional, Dict, Any, Callable
from yt_dlp import YoutubeDL

from .utils import ensure_dir, now_iso
from core.metadata_manager import MetadataManager
from core.auth import SiteAuthManager
from core.config import load_config

import logging 
logging.basicConfig(
    level=logging.DEBUG,  # or INFO
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)


class DownloadCancelled(Exception):
    """Raised when a refresh/download job is cancelled by the user."""
    pass



class VideoDownloader(object):
    """
    Wrapper around yt-dlp, with per-profile metadata and optional auth via cookies.
    """

    def __init__(self, download_root: str, config: Optional[Dict] = None):
        self.download_root = download_root
        self.metadata_manager = MetadataManager(download_root)
        self.config = config or load_config()
        logger.debug("Downloader initialized with config: %s", self.config)
        self.auth_mgr = SiteAuthManager(self.config.get("auth", {}))
        self._cancel_requested = False

    # ---------- internal helpers ----------

    def _make_ydl(
        self,
        output_dir: str,
        source_url: Optional[str] = None,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> YoutubeDL:
        """
        Create a YoutubeDL instance with:
        - output template
        - ignoreerrors / playlist settings
        - optional cookiefile based on site auth config
        - cooperative cancellation via match_filter
        """
        if log_cb is None:
            log_cb = lambda msg: None

        ensure_dir(output_dir)
        outtmpl = os.path.join(
            output_dir,
            "%(title)s [%(id)s].%(ext)s"
        )

        ydl_opts: Dict[str, Any] = {
            "outtmpl": outtmpl,
            "ignoreerrors": True,
            "noplaylist": False,
        }

        # --- cooperative cancellation hook -----------------
        # This is called by yt-dlp for every info_dict it sees while
        # extracting playlist / channel entries and also during downloads.
        def _match_filter(info_dict, incomplete):
            # If the GUI asked us to cancel, abort extraction as soon as
            # yt-dlp reaches this hook.
            if self.is_cancel_requested():
                raise DownloadCancelled("Cancelled by user during metadata fetch")
            # returning None means "accept this entry"
            return None

        ydl_opts["match_filter"] = _match_filter
        # ---------------------------------------------------

        if source_url:
            cookie_file = self.auth_mgr.ensure_cookies_for_url(source_url, log_cb=log_cb)
            if cookie_file:
                ydl_opts["cookiefile"] = cookie_file
                log_cb(f"[auth] Using cookie file: {cookie_file}")

        return YoutubeDL(ydl_opts)

    def _download_thumbnail(self, thumbnail_url, user_dir, video_id):
        """
        Download thumbnail; return relative path from user_dir (e.g. "thumbnails/ID.jpg").
        """
        if not thumbnail_url:
            return None
        thumbnails_dir = os.path.join(user_dir, "thumbnails")
        ensure_dir(thumbnails_dir)
        ext = "jpg"
        if ".png" in thumbnail_url:
            ext = "png"
        filename = "{}.{}".format(video_id, ext)
        path = os.path.join(thumbnails_dir, filename)
        try:
            resp = urllib.request.urlopen(thumbnail_url, timeout=15)
            data = resp.read()
            with open(path, "wb") as f:
                f.write(data)
            rel_path = os.path.join("thumbnails", filename)
            return rel_path
        except Exception as e:
            logger.warning("Failed to download thumbnail for %s: %s", video_id, e)
            return None

    def _extract_profile_info(self, info, source_url):
        webpage_url = info.get("webpage_url") or source_url
        parsed = urlparse(webpage_url)
        platform = parsed.netloc or "unknown"

        profile_id = (
            info.get("uploader_id")
            or info.get("channel_id")
            or info.get("channel")
            or info.get("uploader")
        )

        if not profile_id:
            profile_id = parsed.path.strip("/").replace("/", "_") or "profile"

        display_name = profile_id
        return platform, profile_id, display_name

    def fetch_remote_entries(self, source_url):
        """
        Use yt-dlp to fetch remote entries metadata for a given source URL.
        Auth cookies are used if configured.

        Returns:
            (entries, main_info)

            entries:
              - list of info_dicts      -> normal case
              - []                      -> no entries
              - None                    -> cancelled during metadata fetch
        """
        ensure_dir(self.download_root)

        def _log(msg: str):
            logger.info(msg)

        try:
            with self._make_ydl(self.download_root, source_url=source_url, log_cb=_log) as ydl:
                # This is where "Fetching remote entries..." happens.
                # Our match_filter hook will allow this to abort early as soon as a cancel request is seen.
                info = ydl.extract_info(source_url, download=False)
        except DownloadCancelled:
            logger.info("Metadata fetch cancelled by user during extract_info()")
            return None, {}

        if not info:
            return [], {}

        if "entries" in info and info["entries"]:
            entries = [e for e in info["entries"] if e]
        else:
            entries = [info]

        return entries, info

    # ---------- main API ----------

    def _reconcile_existing_videos(self, profile_name, meta, remote_ids):
        """
        For a given profile:
        - check if local files actually exist for non-ignored videos
        - check if videos disappeared from the source (deleted_remote flag)

        remote_ids: set of video ids currently reported by yt-dlp for this profile.
        """
        videos = meta.get("videos", {})
        base_path = meta.get("base_path") or self.metadata_manager.get_profile_dir(profile_name)

        for vid, info in videos.items():
            ignored = info.get("ignored", False)
            filename = info.get("filename")
            filepath = info.get("filepath")

            # Local file existence check (deleted_local)
            full_path = None
            if filename:
                full_path = os.path.join(base_path, filename)
            elif filepath:
                full_path = filepath

            if not ignored and full_path:
                exists = os.path.exists(full_path)
                info["deleted_local"] = not exists
            else:
                info.setdefault("deleted_local", False)

            # Source deletion check (deleted_remote)
            if remote_ids is not None:
                if vid not in remote_ids:
                    info["deleted_remote"] = True
                else:
                    info["deleted_remote"] = False

        meta["videos"] = videos
        # Persist changes immediately so metadata is always up-to-date
        self.metadata_manager.save_profile(profile_name, meta)

    def refresh_user(self, source_url, progress_cb=None, log_cb=None):
        # fresh job, reset cancel state
        self.clear_cancel_request()

        def log(msg):
            logger.info(msg)
            if log_cb:
                log_cb(msg)

        log("Starting refresh for: {}".format(source_url))
        if progress_cb:
            progress_cb("start", 0, 0, "Fetching remote entries...")

        entries, main_info = self.fetch_remote_entries(source_url)

        # handle cancellation during metadata fetch ----
        if entries is None:
            # fetch_remote_entries returned cancellation sentinel
            log("Refresh cancelled while fetching remote entries.")
            if progress_cb:
                progress_cb(
                    "cancelled",
                    0,
                    0,
                    "Cancelled while fetching remote entries.",
                )
            return 0, 0
        # --------------------------------------------------------

        if not entries:
            log("No entries found for source.")
            if progress_cb:
                progress_cb("done", 0, 0, "No entries found.")
            return 0, 0
        
        if self.is_cancel_requested():
            log("Cancellation requested after fetching entries.")
            if progress_cb:
                progress_cb("cancelled", 0, len(entries), "Cancelled by user.")
            return 0, len(entries)
        
        if progress_cb:
            progress_cb("fetch", len(entries), len(entries),
                        "Fetched {} entries from remote.".format(len(entries)))

        platform, profile_id, display_name = self._extract_profile_info(main_info, source_url)
        profile_name, meta = self.metadata_manager.create_or_update_profile(
            source_url, platform, profile_id, display_name
        )
        user_dir = self.metadata_manager.get_profile_dir(profile_name)
        log("Using profile folder: {}".format(profile_name))

        videos = meta.setdefault("videos", {})
        meta["base_path"] = user_dir

        self.metadata_manager.save_profile(profile_name, meta)
        
        remote_ids = set()

        # Populate / update video metadata from remote entries
        for entry in entries:
            vid = entry.get("id") or entry.get("url")
            if not vid:
                continue
            remote_ids.add(vid)

            if self.is_cancel_requested():
                log("Cancellation requested while processing remote entries.")
                if progress_cb:
                    progress_cb("cancelled", 0, len(entries),
                                "Cancelled while processing remote entries.")
                # We may already have partial metadata; just return what we have
                return 0, len(meta.get("videos", {}))

            if vid not in videos:
                creation_time = None
                upload_date = entry.get("upload_date")
                if upload_date and len(upload_date) == 8:
                    creation_time = "{}-{}-{}T00:00:00Z".format(
                        upload_date[0:4], upload_date[4:6], upload_date[6:8]
                    )
                elif entry.get("timestamp"):
                    import datetime
                    dt = datetime.datetime.utcfromtimestamp(entry["timestamp"])
                    creation_time = dt.replace(microsecond=0).isoformat() + "Z"

                if not creation_time:
                    creation_time = now_iso()

                url = entry.get("webpage_url") or entry.get("url") or ""
                title = entry.get("title") or vid
                thumbnail_url = (
                    entry.get("thumbnail")
                    or (entry.get("thumbnails", [{}])[0].get("url") if entry.get("thumbnails") else None)
                )

                videos[vid] = {
                    "title": title,
                    "url": url,
                    "creation_time": creation_time,
                    "download_time": None,
                    "filename": None,
                    "thumbnail_local": None,   # relative path once downloaded
                    "thumbnail_url": thumbnail_url,
                    "ignored": False,
                    "deleted_remote": False,
                    "deleted_local": False,
                }
                self.metadata_manager.save_profile(profile_name, meta)

        # Reconcile existing videos: local deletions + remote deletions
        self._reconcile_existing_videos(profile_name, meta, remote_ids)

        # Determine videos to download
        to_download = []
        base_path = meta.get("base_path") or user_dir
        meta["base_path"] = base_path

        for vid, info in videos.items():
            if info.get("ignored"):
                continue
            filename = info.get("filename")
            if filename:
                full_path = os.path.join(base_path, filename)
            else:
                full_path = info.get("filepath")
            if full_path and os.path.exists(full_path):
                continue
            if not info.get("url"):
                continue
            to_download.append(vid)

        if progress_cb:
            progress_cb(
                "prepare_download",
                0,
                len(to_download),
                "Found {} videos to download.".format(len(to_download)),
            )

        downloaded_count = 0

        # Download missing videos (using auth cookies if available)
        with self._make_ydl(user_dir, source_url=source_url, log_cb=log) as ydl:
            total = len(to_download)
            for idx, vid in enumerate(to_download, start=1):
                # --- cancellation requested ---
                if self.is_cancel_requested():
                    log("Cancellation requested during download loop.")
                    if progress_cb:
                        progress_cb("cancelled", idx - 1, total,
                                    "Cancelled by user during download.")
                    return downloaded_count, len(videos)

                info = videos.get(vid) or {}
                url = info.get("url")
                if not url:
                    continue
                if progress_cb:
                    progress_cb(
                        "download",
                        idx,
                        total,
                        "Downloading {}/{}: {}".format(
                            idx, total, (info.get("title") or vid)
                        ),
                    )
                try:
                    vinfo = ydl.extract_info(url, download=True)
                    if not vinfo:
                        continue
                    final_path = ydl.prepare_filename(vinfo)
                    filename = os.path.basename(final_path)
                    info["filename"] = filename
                    info["download_time"] = now_iso()
                    info["deleted_local"] = False
                    info["filepath"] = final_path

                    if not info.get("thumbnail_local"):
                        t_url = info.get("thumbnail_url")
                        rel_thumb = self._download_thumbnail(t_url, user_dir, vid)
                        if rel_thumb:
                            info["thumbnail_local"] = rel_thumb

                    downloaded_count += 1
                    log("Downloaded video: {}".format(info.get("title") or vid))

                    self.metadata_manager.save_profile(profile_name, meta)

                except DownloadCancelled:
                    # If cancellation happens mid-download via match_filter,
                    # bail out cleanly and report progress as cancelled.
                    log("Cancellation requested from yt-dlp during download.")
                    if progress_cb:
                        progress_cb(
                            "cancelled",
                            idx - 1,
                            total,
                            "Cancelled by user during download.",
                        )
                    return downloaded_count, len(videos)

                except Exception as e:
                    logger.warning("Failed to download %s: %s", url, e)
                    log("Failed to download {}: {}".format(url, e))

        # Local deletions pass (ensure deleted_local is set correctly)
        for vid, info in videos.items():
            filename = info.get("filename")
            if filename:
                fpath = os.path.join(base_path, filename)
            else:
                fpath = info.get("filepath")
            if fpath and not os.path.exists(fpath):
                info["deleted_local"] = True

        self.metadata_manager.save_profile(profile_name, meta)

        if progress_cb:
            progress_cb(
                "finalize",
                len(videos),
                len(videos),
                "Finalizing metadata...",
            )

        log("Refresh complete: {} new downloads, {} total videos.".format(
            downloaded_count, len(videos)
        ))

        if progress_cb:
            progress_cb("done", len(videos), len(videos), "Done.")

        return downloaded_count, len(videos)

    # ---------- file operations by URL (for CLI) ----------

    def delete_video_file(self, source_url, video_id):
        profile_name, meta = self.metadata_manager.find_profile_by_url(source_url)
        if not profile_name or not meta:
            return False
        return self.delete_video_file_in_profile(profile_name, video_id)

    def set_ignore_video(self, source_url, video_id, ignored=True):
        profile_name, meta = self.metadata_manager.find_profile_by_url(source_url)
        if not profile_name or not meta:
            return False
        return self.set_ignore_video_in_profile(profile_name, video_id, ignored)

    # ---------- file operations by profile (for GUI) ----------

    def delete_video_file_in_profile(self, profile_name, video_id):
        meta = self.metadata_manager.load_profile(profile_name)
        if not meta:
            return False
        videos = meta.get("videos", {})
        info = videos.get(video_id)
        if not info:
            return False

        base = meta.get("base_path") or self.metadata_manager.get_profile_dir(profile_name)
        filename = info.get("filename")
        if filename:
            fpath = os.path.join(base, filename)
        else:
            fpath = info.get("filepath")

        if fpath and os.path.exists(fpath):
            try:
                os.remove(fpath)
                info["deleted_local"] = True
            except Exception as e:
                logger.warning("Failed to delete file %s: %s", fpath, e)
                return False

        self.metadata_manager.save_profile(profile_name, meta)
        return True

    def set_ignore_video_in_profile(self, profile_name, video_id, ignored=True):
        meta = self.metadata_manager.load_profile(profile_name)
        if not meta:
            return False
        videos = meta.get("videos", {})
        info = videos.get(video_id)
        if not info:
            return False
        info["ignored"] = bool(ignored)
        self.metadata_manager.save_profile(profile_name, meta)
        return True

    def request_cancel(self):
        """Ask the current refresh/download job (if any) to stop ASAP."""
        self._cancel_requested = True

    def clear_cancel_request(self):
        """Clear cancellation state before starting a new job."""
        self._cancel_requested = False

    def is_cancel_requested(self) -> bool:
        return self._cancel_requested