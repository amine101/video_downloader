# core/downloader.py

import os
import urllib.request
import urllib.error
from urllib.parse import urlparse
from typing import Optional, Dict, Any, Callable, Tuple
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
        outtmpl = os.path.join(output_dir, "%(title)s [%(id)s].%(ext)s")

        ydl_opts: Dict[str, Any] = {
            "outtmpl": outtmpl,
            "ignoreerrors": True,
            "noplaylist": False,
        }

        def _match_filter(info_dict, incomplete):
            if self.is_cancel_requested():
                raise DownloadCancelled("Cancelled by user during metadata fetch")
            return None

        ydl_opts["match_filter"] = _match_filter

        if source_url:
            cookie_file = self.auth_mgr.ensure_cookies_for_url(source_url, log_cb=log_cb)
            if cookie_file:
                ydl_opts["cookiefile"] = cookie_file
                log_cb(f"[auth] Using cookie file: {cookie_file}")

        return YoutubeDL(ydl_opts)

    def _download_thumbnail(self, thumbnail_url, user_dir, video_id) -> Tuple[Optional[str], Optional[str]]:
        """
        Download thumbnail; return (relative_path, error_tag).

        - relative_path: relative path from user_dir (e.g. "thumbnails/ID.jpg") or None
        - error_tag: None, or "http_403", "http_404", "http_other", "url_error", "exception"
        """
        if not thumbnail_url:
            return None, "no_url"

        thumbnails_dir = os.path.join(user_dir, "thumbnails")
        ensure_dir(thumbnails_dir)

        ext = "jpg"
        lower = (thumbnail_url or "").lower()
        if ".png" in lower:
            ext = "png"
        elif ".webp" in lower:
            ext = "webp"

        filename = "{}.{}".format(video_id, ext)
        path = os.path.join(thumbnails_dir, filename)

        try:
            resp = urllib.request.urlopen(thumbnail_url, timeout=15)
            data = resp.read()
            with open(path, "wb") as f:
                f.write(data)
            rel_path = os.path.join("thumbnails", filename)
            return rel_path, None

        except urllib.error.HTTPError as e:
            code = getattr(e, "code", None)
            if code == 403:
                logger.warning("Thumbnail HTTP 403 (access denied) for %s: %s", video_id, thumbnail_url)
                return None, "http_403"
            if code == 404:
                logger.warning("Thumbnail HTTP 404 (not found) for %s: %s", video_id, thumbnail_url)
                return None, "http_404"
            logger.warning("Thumbnail HTTP error for %s (code=%s): %s", video_id, code, thumbnail_url)
            return None, "http_other"

        except urllib.error.URLError as e:
            logger.warning("Thumbnail URL error for %s: %s", video_id, e)
            return None, "url_error"

        except Exception as e:
            logger.warning("Failed to download thumbnail for %s: %s", video_id, e)
            return None, "exception"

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

            if remote_ids is not None:
                info["deleted_remote"] = (vid not in remote_ids)

        meta["videos"] = videos
        self.metadata_manager.save_profile(profile_name, meta)

    # -------------------------------------------------------------------------
    # PUBLIC API: reusable single-video thumbnail repair / download
    # -------------------------------------------------------------------------

    def download_thumbnail_for_video(
        self,
        profile_name: str,
        video_id: str,
        *,
        force: bool = False,
        log_cb: Optional[Callable[[str], None]] = None,
        meta: Optional[dict] = None,
        return_meta: bool = False,
        save: bool = True,
    ) -> dict:
        """
        Download/repair ONE thumbnail for ONE video and update profile metadata.

        Key design change:
        - If `meta` is provided, we mutate THAT dict (single source of truth),
          avoiding the "stale meta overwrites thumbnail_local" bug.

        Enhancements:
        - If we hit access denied (HTTP 403) or similar failure, we try to re-fetch
          the video metadata via yt-dlp (download=False) to get a fresh thumbnail URL,
          then attempt the thumbnail download again.

        Returns (stable shape):
            {
              "status": "downloaded" | "fixed" | "skipped" | "error",
              "reason": "<str optional>",
              "thumbnail_local": "<rel path optional>",
              "error": "<str optional>",
              "meta": <dict optional if return_meta=True>
            }
        """
        if log_cb is None:
            log_cb = lambda msg: None

        # Use caller-provided meta if available, otherwise load fresh.
        if meta is None:
            meta = self.metadata_manager.load_profile(profile_name)

        if not meta:
            out = {"status": "error", "error": "profile metadata not found"}
            if return_meta:
                out["meta"] = meta
            return out

        videos = meta.get("videos", {}) or {}
        info = videos.get(video_id)
        if not info:
            out = {"status": "error", "error": "video not found in metadata"}
            if return_meta:
                out["meta"] = meta
            return out

        if info.get("ignored"):
            out = {"status": "skipped", "reason": "ignored"}
            if return_meta:
                out["meta"] = meta
            return out

        user_dir = meta.get("base_path") or self.metadata_manager.get_profile_dir(profile_name)
        thumb_local = info.get("thumbnail_local")

        # Resolve and validate current file
        if thumb_local and not force:
            thumb_path = thumb_local if os.path.isabs(thumb_local) else os.path.join(user_dir, thumb_local)
            if os.path.exists(thumb_path):
                out = {"status": "skipped", "reason": "thumbnail_exists", "thumbnail_local": thumb_local}
                if return_meta:
                    out["meta"] = meta
                return out
            # stale pointer -> clear it so we can re-download
            info["thumbnail_local"] = None

        url = info.get("url")  # used for refetch if needed

        def _try_download_current_url() -> Tuple[Optional[str], Optional[str]]:
            thumb_url = info.get("thumbnail_url")
            if not thumb_url:
                return None, "no_thumbnail_url"
            return self._download_thumbnail(thumb_url, user_dir, video_id)

        # First attempt: use stored thumbnail_url
        rel, err_tag = _try_download_current_url()
        if rel:
            info["thumbnail_local"] = rel
            videos[video_id] = info
            meta["videos"] = videos
            if save:
                self.metadata_manager.save_profile(profile_name, meta)
            log_cb(f"[thumb] downloaded {profile_name}/{video_id} -> {rel}")
            out = {"status": "downloaded", "thumbnail_local": rel}
            if return_meta:
                out["meta"] = meta
            return out

        if err_tag == "no_thumbnail_url":
            videos[video_id] = info
            meta["videos"] = videos
            if save:
                self.metadata_manager.save_profile(profile_name, meta)
            out = {"status": "skipped", "reason": "no_thumbnail_url"}
            if return_meta:
                out["meta"] = meta
            return out

        # If download failed and we have a video URL, try refetching metadata once
        if url and err_tag in ("http_403", "http_other", "http_404", "url_error", "exception"):
            try:
                log_cb(f"[thumb] retry: re-fetching metadata for {profile_name}/{video_id} (err={err_tag})")
                with self._make_ydl(user_dir, source_url=url, log_cb=log_cb) as ydl:
                    vinfo = ydl.extract_info(url, download=False)

                new_thumb_url = None
                if vinfo:
                    new_thumb_url = (
                        vinfo.get("thumbnail")
                        or (vinfo.get("thumbnails", [{}])[0].get("url") if vinfo.get("thumbnails") else None)
                    )

                if new_thumb_url and new_thumb_url != info.get("thumbnail_url"):
                    info["thumbnail_url"] = new_thumb_url
                    videos[video_id] = info
                    meta["videos"] = videos
                    if save:
                        self.metadata_manager.save_profile(profile_name, meta)
                    log_cb(f"[thumb] updated thumbnail_url from refetch for {profile_name}/{video_id}")

                    # Second attempt
                    rel2, err_tag2 = _try_download_current_url()
                    if rel2:
                        info["thumbnail_local"] = rel2
                        videos[video_id] = info
                        meta["videos"] = videos
                        if save:
                            self.metadata_manager.save_profile(profile_name, meta)
                        log_cb(f"[thumb] fixed after refetch {profile_name}/{video_id} -> {rel2}")
                        out = {"status": "fixed", "thumbnail_local": rel2, "reason": "refetched_metadata"}
                        if return_meta:
                            out["meta"] = meta
                        return out

                    if save:
                        self.metadata_manager.save_profile(profile_name, meta)
                    out = {"status": "error", "error": f"thumbnail_download_failed_after_refetch:{err_tag2}"}
                    if return_meta:
                        out["meta"] = meta
                    return out

                if save:
                    self.metadata_manager.save_profile(profile_name, meta)
                out = {"status": "error", "error": f"thumbnail_download_failed:{err_tag}"}
                if return_meta:
                    out["meta"] = meta
                return out

            except DownloadCancelled:
                logger.info("Thumbnail refetch cancelled by user during extract_info()")
                out = {"status": "error", "error": "cancelled_during_thumbnail_refetch"}
                if return_meta:
                    out["meta"] = meta
                return out
            except Exception as e:
                logger.warning("Thumbnail metadata refetch failed for %s: %s", video_id, e)
                if save:
                    self.metadata_manager.save_profile(profile_name, meta)
                out = {"status": "error", "error": f"thumbnail_refetch_failed:{e}"}
                if return_meta:
                    out["meta"] = meta
                return out

        if save:
            self.metadata_manager.save_profile(profile_name, meta)
        out = {"status": "error", "error": f"thumbnail_download_failed:{err_tag}"}
        if return_meta:
            out["meta"] = meta
        return out

    # --------------------------------------------------
    # refresh_user
    # --------------------------------------------------
    def refresh_user(self, source_url, progress_cb=None, log_cb=None, *, thumbnails=True, videos=True):
        self.clear_cancel_request()

        def log(msg):
            logger.info(msg)
            if log_cb:
                log_cb(msg)

        log(f"Starting refresh for: {source_url} (videos={videos}, thumbnails={thumbnails})")
        if progress_cb:
            progress_cb("start", 0, 0, "Fetching remote entries...")

        entries, main_info = self.fetch_remote_entries(source_url)

        if entries is None:
            log("Refresh cancelled while fetching remote entries.")
            if progress_cb:
                progress_cb("cancelled", 0, 0, "Cancelled while fetching remote entries.")
            return 0, 0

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
            progress_cb("fetch", len(entries), len(entries), f"Fetched {len(entries)} entries from remote.")

        platform, profile_id, display_name = self._extract_profile_info(main_info, source_url)
        profile_name, meta = self.metadata_manager.create_or_update_profile(
            source_url, platform, profile_id, display_name
        )
        user_dir = self.metadata_manager.get_profile_dir(profile_name)
        log(f"Using profile folder: {profile_name}")

        videos_meta = meta.setdefault("videos", {})
        meta["base_path"] = user_dir
        self.metadata_manager.save_profile(profile_name, meta)

        remote_ids = set()

        # Populate / update metadata from remote entries
        for entry in entries:
            vid = entry.get("id") or entry.get("url")
            if not vid:
                continue
            remote_ids.add(vid)

            if self.is_cancel_requested():
                log("Cancellation requested while processing remote entries.")
                if progress_cb:
                    progress_cb("cancelled", 0, len(entries), "Cancelled while processing remote entries.")
                return 0, len(meta.get("videos", {}))

            thumb_url = (
                entry.get("thumbnail")
                or (entry.get("thumbnails", [{}])[0].get("url") if entry.get("thumbnails") else None)
            )

            if vid not in videos_meta:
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

                videos_meta[vid] = {
                    "title": title,
                    "url": url,
                    "creation_time": creation_time,
                    "download_time": None,
                    "filename": None,
                    "thumbnail_local": None,
                    "thumbnail_url": thumb_url,
                    "ignored": False,
                    "deleted_remote": False,
                    "deleted_local": False,
                }
                self.metadata_manager.save_profile(profile_name, meta)
            else:
                info = videos_meta[vid] or {}
                if entry.get("title"):
                    info["title"] = entry.get("title") or info.get("title")
                if not info.get("url"):
                    info["url"] = entry.get("webpage_url") or entry.get("url") or info.get("url") or ""
                if thumb_url:
                    info["thumbnail_url"] = thumb_url
                videos_meta[vid] = info

        self._reconcile_existing_videos(profile_name, meta, remote_ids)

        # Determine videos to download
        to_download = []
        base_path = meta.get("base_path") or user_dir
        meta["base_path"] = base_path

        if videos:
            for vid, info in videos_meta.items():
                if info.get("ignored"):
                    continue
                filename = info.get("filename")
                full_path = os.path.join(base_path, filename) if filename else info.get("filepath")
                if full_path and os.path.exists(full_path):
                    continue
                if not info.get("url"):
                    continue
                to_download.append(vid)

            if progress_cb:
                progress_cb("prepare_download", 0, len(to_download), f"Found {len(to_download)} videos to download.")

        downloaded_count = 0

        # Download missing videos
        if videos and to_download:
            with self._make_ydl(user_dir, source_url=source_url, log_cb=log) as ydl:
                total = len(to_download)
                for idx, vid in enumerate(to_download, start=1):
                    if self.is_cancel_requested():
                        log("Cancellation requested during download loop.")
                        if progress_cb:
                            progress_cb("cancelled", idx - 1, total, "Cancelled by user during download.")
                        return downloaded_count, len(videos_meta)

                    info = videos_meta.get(vid) or {}
                    url = info.get("url")
                    if not url:
                        continue

                    if progress_cb:
                        progress_cb("download", idx, total, f"Downloading {idx}/{total}: {info.get('title') or vid}")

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
                        videos_meta[vid] = info
                        meta["videos"] = videos_meta
                        self.metadata_manager.save_profile(profile_name, meta)

                        thumb_res = self.download_thumbnail_for_video(
                            profile_name,
                            vid,
                            force=False,
                            log_cb=log_cb,
                            meta=meta,             
                            return_meta=True,     
                            save=True,
                        )
                        meta = thumb_res.get("meta") or meta
                        videos_meta = meta.get("videos", {}) or videos_meta

                        downloaded_count += 1

                    except DownloadCancelled:
                        log("Cancellation requested from yt-dlp during download.")
                        if progress_cb:
                            progress_cb("cancelled", idx - 1, total, "Cancelled by user during download.")
                        return downloaded_count, len(videos_meta)
                    except Exception as e:
                        logger.warning("Failed to download %s: %s", url, e)
                        log(f"Failed to download {url}: {e}")

        # Thumbnails-only pass
        if thumbnails:
            targets = []
            for vid, info in videos_meta.items():
                if info.get("ignored"):
                    continue
                if not info.get("thumbnail_url"):
                    continue

                tl = info.get("thumbnail_local")
                if tl:
                    tpath = tl if os.path.isabs(tl) else os.path.join(user_dir, tl)
                    if os.path.exists(tpath):
                        continue
                targets.append(vid)

            if progress_cb:
                progress_cb("thumbnails_prepare", 0, len(targets), f"Found {len(targets)} thumbnails to download/repair.")

            total_t = len(targets)
            for i, vid in enumerate(targets, start=1):
                if self.is_cancel_requested():
                    log("Cancellation requested during thumbnail repair loop.")
                    if progress_cb:
                        progress_cb("cancelled", i - 1, total_t, "Cancelled by user during thumbnail repair.")
                    return downloaded_count, len(videos_meta)

                if progress_cb:
                    title = (videos_meta.get(vid) or {}).get("title") or vid
                    progress_cb("thumbnails", i, total_t, f"Downloading thumbnail {i}/{total_t}: {title}")

                thumb_res = self.download_thumbnail_for_video(
                    profile_name,
                    vid,
                    force=False,
                    log_cb=log_cb,
                    meta=meta,
                    return_meta=True,
                    save=True,
                )
                meta = thumb_res.get("meta") or meta
                videos_meta = meta.get("videos", {}) or videos_meta

        # Local deletions pass
        for vid, info in videos_meta.items():
            filename = info.get("filename")
            fpath = os.path.join(base_path, filename) if filename else info.get("filepath")
            if fpath and not os.path.exists(fpath):
                info["deleted_local"] = True

        meta["videos"] = videos_meta
        self.metadata_manager.save_profile(profile_name, meta)

        if progress_cb:
            progress_cb("finalize", len(videos_meta), len(videos_meta), "Finalizing metadata...")

        log(f"Refresh complete: {downloaded_count} new downloads, {len(videos_meta)} total videos.")
        if progress_cb:
            progress_cb("done", len(videos_meta), len(videos_meta), "Done.")

        return downloaded_count, len(videos_meta)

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
        fpath = os.path.join(base, filename) if filename else info.get("filepath")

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
