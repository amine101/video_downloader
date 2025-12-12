# core/metadata_manager.py
import os
import json
import shutil
import time
from datetime import datetime, timedelta

from .utils import ensure_dir, now_iso, slugify
from .config import load_config


def _atomic_write_json(path, data, max_retries=10, delay_base=0.05):
    """
    Atomically write JSON to `path` using a temp file + os.replace,
    with retries (Windows-safe).
    """
    path = os.path.abspath(path)
    dir_name = os.path.dirname(path)
    ensure_dir(dir_name)
    tmp = path + ".tmp"

    last_err = None
    for attempt in range(max_retries):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            return
        except (PermissionError, OSError) as e:
            last_err = e
            time.sleep(delay_base * (attempt + 1))

    raise last_err if last_err else PermissionError("Failed to write JSON to " + path)


def _safe_rmtree(path: str):
    """
    Best-effort directory deletion for Windows. Removes read-only flags when needed.
    """
    path = os.path.abspath(path)

    def _onerror(func, p, exc_info):
        try:
            os.chmod(p, 0o700)
            func(p)
        except Exception:
            # swallow - caller decides how to surface failure
            pass

    shutil.rmtree(path, onerror=_onerror)


# -----------------------------
# Schedule / time helpers
# -----------------------------

def _iso_to_dt(s: str | None) -> datetime | None:
    """
    Best-effort parse for naive ISO strings like:
      - 2025-12-12T11:00:00
      - 2025-12-12 11:00:00
      - 2025-12-12T11:00:00Z  (Z stripped)
    """
    if not s or not isinstance(s, str):
        return None
    try:
        s = s.strip().replace("Z", "")
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _dt_to_iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _ceil_to_next_hour(dt: datetime) -> datetime:
    """
    Round UP to the next whole hour.
    If dt is already exactly on the hour, keep it.
    """
    dt = dt.replace(microsecond=0)
    if dt.minute == 0 and dt.second == 0:
        return dt
    return dt.replace(minute=0, second=0) + timedelta(hours=1)


def _compute_next_run_at(now: datetime, every_n: int, unit: str) -> datetime:
    every_n = max(1, int(every_n or 1))
    unit = (unit or "hours").lower().strip()
    if unit not in ("hours", "days"):
        unit = "hours"

    if unit == "days":
        candidate = now + timedelta(days=every_n)
    else:
        candidate = now + timedelta(hours=every_n)

    return _ceil_to_next_hour(candidate)


class MetadataManager(object):
    """
    Handles metadata for multiple profiles.

    Root metadata file (in download_root):
        <download_root>/<root_metadata_filename>

    Each profile folder has:
        <profile_dir>/<profile_metadata_filename>

    COLLECTION RULE (IMPORTANT):
      - Each profile belongs to exactly one collection.
      - The collection is stored ONLY in the profile metadata file.
      - Root metadata stores profile paths only (no collection there).
      - If a profile doesn't have a collection yet, default is "main".

    GHOST PROFILES:
      - A "ghost profile" is a folder under download_root (recursively) that contains
        a profile metadata file, but is not referenced in root metadata.

    SCHEDULING:
      - Scheduling config is stored in the profile metadata file under key "schedule".
      - last_updated_at is stored on the profile root level (like created_at).
      - We round scheduled run times UP to the next whole hour (11:00, 12:00, ...).
    """

    def __init__(self, download_root):
        self.download_root = os.path.abspath(download_root)
        ensure_dir(self.download_root)

        cfg = load_config()
        paths_cfg = cfg.get("paths", {})
        self.root_metadata_filename = paths_cfg.get(
            "root_metadata_filename", "_root_metadata.json"
        )
        self.profile_metadata_filename = paths_cfg.get(
            "profile_metadata_filename", "_metadata.json"
        )

        self.root_meta_path = os.path.join(self.download_root, self.root_metadata_filename)
        self.default_collection = "main"

        # Default schedule template (disabled by default)
        self.default_schedule = {
            "enabled": False,
            "every_n": 24,
            "unit": "hours",     # "hours" or "days"
            "next_run_at": None, # ISO string
            "updated_at": None,  # ISO string - when schedule settings changed
        }

    # ---------- root metadata (paths only) ----------

    def _load_root_meta(self):
        if not os.path.exists(self.root_meta_path):
            return {"profiles": {}}
        try:
            with open(self.root_meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {"profiles": {}}
        data.setdefault("profiles", {})
        return data

    def _save_root_meta(self, data):
        data.setdefault("profiles", {})
        # defensively strip any accidentally stored collection info
        for _, entry in (data.get("profiles") or {}).items():
            if isinstance(entry, dict):
                entry.pop("collection", None)
        _atomic_write_json(self.root_meta_path, data)

    def _register_profile_dir(self, profile_name, profile_dir):
        """
        Ensure a profile exists in the root metadata with a path.
        Root metadata stores ONLY paths.
        """
        profile_dir = os.path.abspath(profile_dir)
        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})

        entry = profiles.get(profile_name, {})
        entry["path"] = profile_dir
        entry.pop("collection", None)  # in case legacy data sneaks in
        profiles[profile_name] = entry

        self._save_root_meta(data)

    # ---------- profile paths ----------

    def get_profile_dir(self, profile_name):
        """
        Get (and if needed, initialize) the folder for a profile.
        Root metadata stores its location only.
        """
        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})
        entry = profiles.get(profile_name)

        if entry and entry.get("path"):
            path = entry["path"]
        else:
            path = os.path.join(self.download_root, profile_name)
            profiles[profile_name] = {"path": path}
            self._save_root_meta(data)

        ensure_dir(path)
        return os.path.abspath(path)

    def _metadata_path_from_dir(self, profile_dir):
        return os.path.join(profile_dir, self.profile_metadata_filename)

    def _metadata_path(self, profile_name):
        return self._metadata_path_from_dir(self.get_profile_dir(profile_name))

    # ---------- scheduling helpers (NEW) ----------

    def normalize_schedule(self, meta: dict) -> dict:
        """
        Ensure meta["schedule"] exists and has expected keys.
        This is intentionally conservative: it won't enable scheduling automatically.
        """
        if meta is None:
            return {}
        sched = meta.get("schedule")
        if not isinstance(sched, dict):
            sched = {}

        normalized = dict(self.default_schedule)
        normalized.update({k: sched.get(k) for k in sched.keys()})

        # sanitize unit / every_n
        unit = (normalized.get("unit") or "hours").lower().strip()
        if unit not in ("hours", "days"):
            unit = "hours"
        normalized["unit"] = unit

        try:
            normalized["every_n"] = max(1, int(normalized.get("every_n") or 24))
        except Exception:
            normalized["every_n"] = 24

        normalized["enabled"] = bool(normalized.get("enabled", False))

        # keep strings or None
        nra = normalized.get("next_run_at")
        normalized["next_run_at"] = nra if isinstance(nra, str) else None

        ua = normalized.get("updated_at")
        normalized["updated_at"] = ua if isinstance(ua, str) else None

        meta["schedule"] = normalized
        return meta

    def set_profile_schedule(self, profile_name: str, *, enabled: bool, every_n: int, unit: str):
        """
        Persist scheduling configuration into profile metadata,
        and compute next_run_at from 'now' (rounded to the next hour).
        """
        meta = self.load_profile(profile_name) or {}
        meta = self.normalize_schedule(meta)

        now_dt = datetime.now().replace(microsecond=0)
        meta["schedule"]["enabled"] = bool(enabled)
        meta["schedule"]["every_n"] = max(1, int(every_n or 1))
        meta["schedule"]["unit"] = (unit or "hours").lower().strip()
        if meta["schedule"]["unit"] not in ("hours", "days"):
            meta["schedule"]["unit"] = "hours"

        if meta["schedule"]["enabled"]:
            nxt = _compute_next_run_at(now_dt, meta["schedule"]["every_n"], meta["schedule"]["unit"])
            meta["schedule"]["next_run_at"] = _dt_to_iso(nxt)
        else:
            meta["schedule"]["next_run_at"] = None

        meta["schedule"]["updated_at"] = now_iso()

        self.save_profile(profile_name, meta)

    def compute_profile_next_run_at(self, meta: dict, *, now: datetime | None = None) -> str | None:
        """
        Compute (not necessarily persist) the next run time given meta's schedule.
        Returns ISO string or None if not enabled.
        """
        if meta is None:
            return None
        meta = self.normalize_schedule(meta)
        sched = meta.get("schedule") or {}
        if not sched.get("enabled"):
            return None

        now_dt = (now or datetime.now()).replace(microsecond=0)
        nxt = _compute_next_run_at(now_dt, sched.get("every_n") or 1, sched.get("unit") or "hours")
        return _dt_to_iso(nxt)

    def is_profile_due(self, meta: dict, *, now: datetime | None = None) -> bool:
        """
        A profile is "due" if scheduling is enabled AND now >= next_run_at.

        Important nuance:
        - If next_run_at is missing while enabled, we compute it and treat it as NOT due.
          (This avoids surprise immediate runs after enabling.)
        """
        if meta is None:
            return False
        meta = self.normalize_schedule(meta)
        sched = meta.get("schedule") or {}
        if not sched.get("enabled"):
            return False

        now_dt = (now or datetime.now()).replace(microsecond=0)
        nra = _iso_to_dt(sched.get("next_run_at"))
        if nra is None:
            # Compute but don't treat as due on first enable.
            return False
        return now_dt >= nra

    def list_due_profiles(self, *, now: datetime | None = None) -> list[dict]:
        """
        Return list of profiles (same shape as get_profiles()) whose schedule is due.
        This can be used by an external runner / timer.
        """
        now_dt = (now or datetime.now()).replace(microsecond=0)
        due = []
        for p in self.get_profiles():
            meta = p.get("meta") or {}
            meta = self.normalize_schedule(meta)
            if self.is_profile_due(meta, now=now_dt):
                due.append(p)
        return due

    def mark_profile_updated(self, profile_name: str, *, when_iso: str | None = None) -> dict | None:
        """
        Call this after a successful refresh/update of a profile.

        Sets:
          - meta["last_updated_at"] = when_iso (default now_iso())
          - if schedule enabled: meta["schedule"]["next_run_at"] = computed from when_dt (rounded hour)

        Returns updated meta dict.
        """
        meta = self.load_profile(profile_name)
        if not meta:
            return None

        meta = self.normalize_schedule(meta)

        when_iso = when_iso or now_iso()
        meta["last_updated_at"] = when_iso

        sched = meta.get("schedule") or {}
        if sched.get("enabled"):
            when_dt = _iso_to_dt(when_iso) or datetime.now().replace(microsecond=0)
            nxt = _compute_next_run_at(when_dt, sched.get("every_n") or 1, sched.get("unit") or "hours")
            sched["next_run_at"] = _dt_to_iso(nxt)
            meta["schedule"] = sched

        self.save_profile(profile_name, meta)
        return meta

    # ---------- profile loading / saving ----------

    def get_profiles(self):
        """
        Return a list of profiles described in root metadata.

        Each item: { "profile_name": <name>, "meta": <dict> }

        The meta dict includes a "collection" key (from profile metadata file).
        """
        data = self._load_root_meta()
        profiles = data.get("profiles", {})
        result = []

        for name, info in sorted(profiles.items()):
            pdir = info.get("path") or self.get_profile_dir(name)
            pdir = os.path.abspath(pdir)

            mpath = self._metadata_path_from_dir(pdir)
            meta = {}
            if os.path.isfile(mpath):
                try:
                    with open(mpath, "r", encoding="utf-8") as f:
                        meta = json.load(f) or {}
                except Exception:
                    meta = {}

            meta.setdefault("base_path", pdir)
            meta.setdefault("profile_name", name)
            if not meta.get("collection"):
                meta["collection"] = self.default_collection

            if not meta.get("last_updated_at"):
                if meta.get("created_at"):
                    meta["last_updated_at"] = meta.get("created_at")
                else:
                    meta.setdefault("last_updated_at", None)

            meta = self.normalize_schedule(meta)

            result.append({"profile_name": name, "meta": meta})

        return result

    def load_profile(self, profile_name):
        """
        Load profile metadata from its JSON file.

        Ensures that:
        - base_path is set
        - collection is set (profile metadata only; default if missing)
        - last_updated_at exists 
        - schedule dict is normalized
        """
        path = self._metadata_path(profile_name)
        if not os.path.exists(path):
            return None

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f) or {}

        profile_dir = self.get_profile_dir(profile_name)
        data.setdefault("base_path", profile_dir)
        data.setdefault("profile_name", profile_name)

        if not data.get("collection"):
            data["collection"] = self.default_collection

        if not data.get("last_updated_at"):
            if data.get("created_at"):
                data["last_updated_at"] = data.get("created_at")
            else:
                data.setdefault("last_updated_at", None)

        data = self.normalize_schedule(data)

        return data

    def save_profile(self, profile_name, data):
        """
        Save profile metadata atomically with retries.

        Root metadata is kept in sync with path only (no collection stored there).
        """
        profile_dir = self.get_profile_dir(profile_name)
        data.setdefault("profile_name", profile_name)
        data["base_path"] = profile_dir

        if not data.get("collection"):
            data["collection"] = self.default_collection

        if not data.get("last_updated_at"):
            if data.get("created_at"):
                data["last_updated_at"] = data.get("created_at")
            else:
                data.setdefault("last_updated_at", None)

        data = self.normalize_schedule(data)

        path = self._metadata_path_from_dir(profile_dir)
        _atomic_write_json(path, data)

        self._register_profile_dir(profile_name, profile_dir)

    # ---------- collections public API (profile metadata only) ----------

    def get_profile_collection(self, profile_name):
        """
        Public method: get the collection that a profile belongs to.
        """
        meta = self.load_profile(profile_name)
        if meta and meta.get("collection"):
            return meta["collection"]

        profile_dir = self.get_profile_dir(profile_name)
        self._register_profile_dir(profile_name, profile_dir)
        return self.default_collection

    def set_profile_collection(self, profile_name, collection):
        """
        Public method: set the collection of a profile.

        Updates ONLY:
            - profile metadata file ("collection" key)

        Root metadata is untouched except for ensuring the profile path exists.
        """
        profile_dir = self.get_profile_dir(profile_name)
        self._register_profile_dir(profile_name, profile_dir)

        mpath = self._metadata_path_from_dir(profile_dir)
        if os.path.exists(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    meta = json.load(f) or {}
            except Exception:
                meta = {}
        else:
            meta = {}

        meta.setdefault("profile_name", profile_name)
        meta.setdefault("videos", meta.get("videos", {}))
        meta["base_path"] = meta.get("base_path") or profile_dir
        meta["collection"] = collection or self.default_collection


        _atomic_write_json(mpath, meta)

    # ---------- profile deletion ----------

    def delete_profile(self, profile_name, delete_folder=False):
        """
        Delete a profile from root metadata; optionally delete its folder too.

        Args:
            profile_name (str): profile key in root metadata
            delete_folder (bool): if True, delete the profile directory on disk

        Returns:
            dict with details:
              {
                "removed_from_root": bool,
                "profile_dir": "<abs path or None>",
                "folder_deleted": bool,
                "folder_delete_error": "<str or None>"
              }
        """
        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})

        entry = profiles.get(profile_name) or {}
        profile_dir = os.path.abspath(entry["path"]) if entry.get("path") else None

        removed = profile_name in profiles
        if removed:
            profiles.pop(profile_name, None)
            self._save_root_meta(data)

        folder_deleted = False
        folder_delete_error = None

        if delete_folder:
            if not profile_dir:
                profile_dir = os.path.abspath(os.path.join(self.download_root, profile_name))

            if os.path.isdir(profile_dir):
                try:
                    _safe_rmtree(profile_dir)
                    folder_deleted = not os.path.exists(profile_dir)
                    if not folder_deleted:
                        folder_delete_error = "Folder still exists after deletion attempt."
                except Exception as e:
                    folder_delete_error = str(e)

        return {
            "removed_from_root": removed,
            "profile_dir": profile_dir,
            "folder_deleted": folder_deleted,
            "folder_delete_error": folder_delete_error,
        }

    # ---------- ghost discovery / restoration ----------

    def discover_ghost_profiles(self):
        """
        Discover profile folders under download_root that contain a profile metadata file
        but are NOT referenced in root metadata.
        """
        root = self._load_root_meta()
        profiles = root.get("profiles", {}) or {}

        registered_paths = set()
        for _, info in profiles.items():
            if isinstance(info, dict) and info.get("path"):
                registered_paths.add(os.path.abspath(info["path"]))

        ghosts = []
        for dirpath, dirnames, filenames in os.walk(self.download_root):
            if self.profile_metadata_filename in filenames:
                folder = os.path.abspath(dirpath)
                if folder in registered_paths:
                    continue

                mpath = os.path.join(folder, self.profile_metadata_filename)
                meta = {}
                try:
                    with open(mpath, "r", encoding="utf-8") as f:
                        meta = json.load(f) or {}
                except Exception:
                    meta = {}

                profile_name = meta.get("profile_name") or os.path.basename(folder)
                collection = meta.get("collection") or self.default_collection

                ghosts.append(
                    {
                        "path": folder,
                        "metadata_path": mpath,
                        "profile_name": profile_name,
                        "collection": collection,
                        "display_name": meta.get("display_name"),
                        "platform": meta.get("platform"),
                        "created_at": meta.get("created_at"),
                    }
                )

        ghosts.sort(key=lambda g: (g.get("profile_name") or "", g.get("path") or ""))
        return ghosts

    def restore_ghost_profiles(self, ghosts=None):
        """
        Restore ghost profiles into root metadata (paths only).
        """
        if ghosts is None:
            ghosts = self.discover_ghost_profiles()

        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})

        def _make_unique_name(desired: str) -> str:
            desired = (desired or "").strip() or "profile"
            if desired not in profiles:
                return desired
            i = 2
            while True:
                candidate = f"{desired}__restored{i}"
                if candidate not in profiles:
                    return candidate
                i += 1

        restored = []
        skipped = []

        for g in ghosts:
            folder = os.path.abspath(g.get("path") or "")
            if not folder or not os.path.isdir(folder):
                skipped.append({"reason": "missing_folder", "ghost": g})
                continue

            meta_path = os.path.join(folder, self.profile_metadata_filename)
            if not os.path.isfile(meta_path):
                skipped.append({"reason": "missing_metadata_file", "ghost": g})
                continue

            desired_name = g.get("profile_name") or os.path.basename(folder)
            name = _make_unique_name(desired_name)

            profiles[name] = {"path": folder}
            restored.append({"profile_name": name, "path": folder})

        self._save_root_meta(data)
        return {"restored": restored, "skipped": skipped}

    # ---------- videos listing ----------

    def list_videos(self, profile_name):
        """
        Return sorted list of videos for a profile:
        [ (video_id, info_dict), ... ], newest first.
        """
        meta = self.load_profile(profile_name)
        if not meta:
            return []
        videos = meta.get("videos", {})
        items = []
        for vid, info in videos.items():
            entry = dict(info)
            entry["id"] = vid
            items.append((vid, entry))

        def sort_key(item):
            info = item[1]
            return info.get("creation_time") or info.get("download_time") or ""

        items.sort(key=lambda x: sort_key(x), reverse=True)
        return items

    # ---------- helpers for paths ----------

    def get_video_full_path(self, profile_name, video_id):
        meta = self.load_profile(profile_name)
        if not meta:
            return None
        videos = meta.get("videos", {})
        info = videos.get(video_id)
        if not info:
            return None
        base = meta.get("base_path") or self.get_profile_dir(profile_name)
        filename = info.get("filename")
        if filename:
            return os.path.join(base, filename)
        fp = info.get("filepath")
        if fp:
            return fp
        return None

    # ---------- profile creation / update ----------

    def create_or_update_profile(self, source_url, platform, profile_id, display_name):
        """
        Create or load a profile given source URL and info from yt-dlp.
        Returns (profile_name, metadata_dict).

        The profile will always have a collection assigned.
        New profiles go into the default collection by default.
        """
        folder_name = slugify(profile_id or "profile")
        profile_dir = os.path.join(self.download_root, folder_name)

        self._register_profile_dir(folder_name, profile_dir)

        mpath = self._metadata_path_from_dir(profile_dir)
        if os.path.exists(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
            except Exception:
                data = {}
        else:
            ensure_dir(profile_dir)
            data = {}

        created = data.get("created_at") or now_iso()

        data.setdefault("profile_name", folder_name)
        data.setdefault("platform", platform)
        data.setdefault("profile_id", profile_id)
        data.setdefault("display_name", display_name or profile_id or folder_name)
        data.setdefault("created_at", created)
        data.setdefault("source_urls", [])
        data.setdefault("base_path", profile_dir)
        data.setdefault("videos", {})
        data.setdefault("collection", self.default_collection)

        #  last_updated_at seeded from created_at 
        data.setdefault("last_updated_at", data.get("created_at"))

        urls = data.setdefault("source_urls", [])
        if source_url and source_url not in urls:
            urls.append(source_url)

        if platform:
            data["platform"] = platform
        if profile_id:
            data["profile_id"] = profile_id
        if display_name:
            data["display_name"] = display_name

        data["base_path"] = profile_dir
        if not data.get("collection"):
            data["collection"] = self.default_collection

        data = self.normalize_schedule(data)

        self.save_profile(folder_name, data)
        return folder_name, data

    # ---------- profile search ----------

    def find_profile_by_url(self, source_url):
        """
        Find an existing profile that contains this source URL.
        Returns (profile_name, meta) or (None, None).
        """
        for p in self.get_profiles():
            meta = p["meta"]
            urls = meta.get("source_urls", [])
            old_url = meta.get("source_url")
            if source_url in urls or (old_url and old_url == source_url):
                return p["profile_name"], meta
        return None, None

    # ---------- profile move ----------

    def move_profile(self, profile_name, new_parent_dir):
        """
        Move a profile directory to a different parent directory
        and adjust root and profile metadata accordingly,
        preserving the profile's collection (stored in profile metadata).
        """
        new_parent_dir = os.path.abspath(new_parent_dir)
        ensure_dir(new_parent_dir)

        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})
        entry = profiles.get(profile_name)
        if entry and entry.get("path"):
            old_dir = os.path.abspath(entry["path"])
        else:
            old_dir = self.get_profile_dir(profile_name)

        if not os.path.isdir(old_dir):
            return False

        new_dir = os.path.join(new_parent_dir, os.path.basename(old_dir))
        new_dir = os.path.abspath(new_dir)
        if new_dir == os.path.abspath(old_dir):
            return True

        if os.path.exists(new_dir):
            return False

        shutil.copytree(old_dir, new_dir)

        profiles[profile_name] = {"path": new_dir}
        self._save_root_meta(data)

        old_meta_path = self._metadata_path_from_dir(old_dir)
        if os.path.isfile(old_meta_path):
            try:
                with open(old_meta_path, "r", encoding="utf-8") as f:
                    old_meta = json.load(f) or {}
            except Exception:
                old_meta = {}
            old_meta["relocate_to"] = new_dir
            _atomic_write_json(old_meta_path, old_meta)

        new_meta_path = self._metadata_path_from_dir(new_dir)
        if os.path.isfile(new_meta_path):
            try:
                with open(new_meta_path, "r", encoding="utf-8") as f:
                    new_meta = json.load(f) or {}
            except Exception:
                new_meta = {}
        else:
            new_meta = {"profile_name": profile_name, "videos": {}}

        new_meta.setdefault("collection", self.default_collection)
        new_meta["base_path"] = new_dir
        new_meta["relocate_to"] = new_dir
        new_meta["relocate_from"] = old_dir

        _atomic_write_json(new_meta_path, new_meta)

        try:
            shutil.rmtree(old_dir)
            try:
                with open(new_meta_path, "r", encoding="utf-8") as f:
                    final_meta = json.load(f) or {}
            except Exception:
                final_meta = new_meta

            final_meta.pop("relocate_to", None)
            final_meta.pop("relocate_from", None)
            final_meta["base_path"] = new_dir
            final_meta.setdefault("collection", self.default_collection)

            _atomic_write_json(new_meta_path, final_meta)
        except Exception:
            pass

        return True

    # -----------------------------------------------------------------
    # Thumbnails repair
    # -----------------------------------------------------------------

    def fix_all_thumbnails(self, *, download_thumbnail_cb, progress_cb=None, log_cb=None) -> dict:
        """
        Loop all profiles and call fix_profile_thumbnails() for each.

        download_thumbnail_cb: callable that performs the actual download + metadata update, e.g.
            downloader.download_thumbnail_for_video
        """
        if log_cb is None:
            log_cb = lambda msg: None

        profiles = self.get_profiles()
        total_profiles = len(profiles)

        report = {
            "profiles": total_profiles,
            "videos_scanned": 0,
            "fixed": 0,
            "skipped": 0,
            "errors": [],
            "per_profile": [],
        }

        for idx, p in enumerate(profiles, start=1):
            pname = p.get("profile_name")
            if progress_cb:
                progress_cb("profiles", idx, total_profiles, f"Fixing thumbnails: {pname} ({idx}/{total_profiles})")

            try:
                pr = self.fix_profile_thumbnails(
                    pname,
                    download_thumbnail_cb=download_thumbnail_cb,
                    progress_cb=progress_cb,
                    log_cb=log_cb,
                )
                report["videos_scanned"] += pr.get("videos_scanned", 0)
                report["fixed"] += pr.get("fixed", 0)
                report["skipped"] += pr.get("skipped", 0)
                report["errors"].extend(pr.get("errors", []))
                report["per_profile"].append({"profile": pname, **pr})
            except Exception as e:
                report["errors"].append({"profile": pname, "video_id": None, "error": str(e)})

        return report

    def fix_profile_thumbnails(self, profile_name: str, *, download_thumbnail_cb, progress_cb=None, log_cb=None) -> dict:
        """
        Loop all videos in a profile and call fix_video_thumbnail().
        """
        if log_cb is None:
            log_cb = lambda msg: None

        meta = self.load_profile(profile_name)
        if not meta:
            return {
                "profile": profile_name,
                "videos_scanned": 0,
                "fixed": 0,
                "skipped": 0,
                "errors": [{"profile": profile_name, "video_id": None, "error": "profile metadata not found"}],
            }

        videos = meta.get("videos", {}) or {}
        video_ids = list(videos.keys())

        out = {
            "profile": profile_name,
            "videos_scanned": 0,
            "fixed": 0,
            "skipped": 0,
            "errors": [],
        }

        total = len(video_ids)
        for i, vid in enumerate(video_ids, start=1):
            if progress_cb:
                progress_cb("videos", i, total, f"{profile_name}: fixing thumbnails {i}/{total}")

            try:
                r = self.fix_video_thumbnail(
                    profile_name,
                    vid,
                    download_thumbnail_cb=download_thumbnail_cb,
                    log_cb=log_cb,
                )
                out["videos_scanned"] += 1
                if r.get("status") == "fixed":
                    out["fixed"] += 1
                elif r.get("status") == "skipped":
                    out["skipped"] += 1
                elif r.get("status") == "error":
                    out["errors"].append({"profile": profile_name, "video_id": vid, "error": r.get("error")})
            except Exception as e:
                out["videos_scanned"] += 1
                out["errors"].append({"profile": profile_name, "video_id": vid, "error": str(e)})

        return out

    def fix_video_thumbnail(self, profile_name: str, video_id: str, *, download_thumbnail_cb, log_cb=None) -> dict:
        """
        Validate thumbnail presence; if missing/broken, delegate the actual download
        to the supplied callback (VideoDownloader.download_thumbnail_for_video).

        Returns:
            {"status": "fixed"|"skipped"|"error", ...}
        """
        if log_cb is None:
            log_cb = lambda msg: None

        meta = self.load_profile(profile_name)
        if not meta:
            return {"status": "error", "error": "profile metadata not found"}

        videos = meta.get("videos", {}) or {}
        info = videos.get(video_id)
        if not info:
            return {"status": "error", "error": "video not found in metadata"}

        if info.get("ignored"):
            return {"status": "skipped", "reason": "ignored"}

        profile_dir = meta.get("base_path") or self.get_profile_dir(profile_name)

        # Fast path: if thumbnail_local points to an existing file -> skip
        tl = info.get("thumbnail_local")
        if tl:
            tpath = tl if os.path.isabs(tl) else os.path.join(profile_dir, tl)
            if os.path.exists(tpath):
                return {"status": "skipped", "reason": "thumbnail_exists", "thumbnail_local": tl}

        # Delegate the repair/download to downloader (single authority for network ops)
        result = download_thumbnail_cb(profile_name, video_id, force=False, log_cb=log_cb)

        if not isinstance(result, dict):
            return {"status": "error", "error": "download_thumbnail_cb returned non-dict"}

        return result
