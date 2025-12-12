#core\metadata_manager.py
import os
import json
import shutil
import time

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


class MetadataManager(object):
    """
    Handles metadata for multiple profiles.

    Root metadata file (in download_root):
        <download_root>/<root_metadata_filename>

    Each profile folder has:
        <profile_dir>/<profile_metadata_filename>

    For thumbnails:
        video_info["thumbnail_local"] = relative path from base_path
        e.g.: "thumbnails\\7572626978130464007.jpg"

    Each profile belongs to exactly one collection.
    By default, profiles are in the "main" collection.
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
        # default collection name for profiles that don't have one yet
        self.default_collection = "main"

    # ---------- root metadata ----------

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
        _atomic_write_json(self.root_meta_path, data)

    def _register_profile_dir(self, profile_name, profile_dir, collection=None):
        """
        Ensure a profile exists in the root metadata with a path AND collection.
        If collection is None, keep existing collection or use default.
        """
        profile_dir = os.path.abspath(profile_dir)
        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})

        entry = profiles.get(profile_name, {})
        entry["path"] = profile_dir

        if collection is None:
            # keep existing collection if present, otherwise default
            collection = entry.get("collection") or self.default_collection
        entry["collection"] = collection

        profiles[profile_name] = entry
        self._save_root_meta(data)

    def _get_root_collection(self, profile_name):
        """
        Internal helper: get the collection from root metadata only.
        Returns the collection string or None if not present.
        """
        data = self._load_root_meta()
        profiles = data.get("profiles", {})
        entry = profiles.get(profile_name)
        if not entry:
            return None
        return entry.get("collection")

    def _set_root_collection(self, profile_name, collection, profile_dir=None):
        """
        Internal helper: set collection (and optionally path) in root metadata.
        """
        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})
        entry = profiles.get(profile_name, {})
        if profile_dir is not None:
            entry["path"] = os.path.abspath(profile_dir)
        entry["collection"] = collection
        profiles[profile_name] = entry
        self._save_root_meta(data)

    # ---------- profile paths ----------

    def get_profile_dir(self, profile_name):
        """
        Get (and if needed, initialize) the folder for a profile.
        Root metadata always stores its location and collection.
        """
        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})
        entry = profiles.get(profile_name)

        if entry and entry.get("path"):
            path = entry["path"]
            collection = entry.get("collection") or self.default_collection
            # make sure collection is persisted
            if entry.get("collection") != collection:
                entry["collection"] = collection
                profiles[profile_name] = entry
                self._save_root_meta(data)
        else:
            # brand new profile: put into default collection
            path = os.path.join(self.download_root, profile_name)
            collection = self.default_collection
            profiles[profile_name] = {"path": path, "collection": collection}
            self._save_root_meta(data)

        ensure_dir(path)
        return os.path.abspath(path)

    def _metadata_path_from_dir(self, profile_dir):
        return os.path.join(profile_dir, self.profile_metadata_filename)

    def _metadata_path(self, profile_name):
        return self._metadata_path_from_dir(self.get_profile_dir(profile_name))

    # ---------- profile loading / saving ----------

    def get_profiles(self):
        """
        Return a list of profiles described in root metadata.

        Each item: { "profile_name": <name>, "meta": <dict> }

        The meta dict includes a "collection" key.
        """
        data = self._load_root_meta()
        profiles = data.get("profiles", {})
        result = []

        changed_root = False

        for name, info in sorted(profiles.items()):
            pdir = info.get("path") or self.get_profile_dir(name)
            collection = info.get("collection") or self.default_collection

            # ensure root metadata has a collection stored
            if info.get("collection") != collection:
                info["collection"] = collection
                profiles[name] = info
                changed_root = True

            mpath = self._metadata_path_from_dir(pdir)
            meta = {}
            if os.path.isfile(mpath):
                try:
                    with open(mpath, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                except Exception:
                    meta = {}

            # ensure profile metadata also carries the collection
            if meta.get("collection") != collection:
                meta["collection"] = collection

            result.append({"profile_name": name, "meta": meta})

        if changed_root:
            self._save_root_meta(data)

        return result

    def load_profile(self, profile_name):
        """
        Load profile metadata from its JSON file.

        Ensures that:
        - base_path is set
        - collection is set (using root metadata or default)
        """
        path = self._metadata_path(profile_name)
        if not os.path.exists(path):
            return None

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        profile_dir = self.get_profile_dir(profile_name)
        data.setdefault("base_path", profile_dir)

        # prefer collection stored in profile metadata, otherwise root, otherwise default
        collection = data.get("collection")
        if not collection:
            collection = self._get_root_collection(profile_name) or self.default_collection
            data["collection"] = collection

        return data

    def save_profile(self, profile_name, data):
        """
        Save profile metadata atomically with retries.

        Also ensures root metadata is updated with correct path + collection.
        """
        profile_dir = self.get_profile_dir(profile_name)
        data.setdefault("profile_name", profile_name)
        data["base_path"] = profile_dir

        # determine collection to store
        collection = data.get("collection")
        if not collection:
            # root collection if any, otherwise default
            collection = self._get_root_collection(profile_name) or self.default_collection
        data["collection"] = collection

        # write profile metadata file
        path = self._metadata_path_from_dir(profile_dir)
        _atomic_write_json(path, data)

        # sync root metadata (path + collection)
        self._set_root_collection(profile_name, collection, profile_dir=profile_dir)

    # ---------- collections public API ----------

    def get_profile_collection(self, profile_name):
        """
        Public method: get the collection that a profile belongs to.

        Returns:
            collection name (str). Defaults to self.default_collection.
        """
        # 1) try root metadata
        collection = self._get_root_collection(profile_name)
        if collection:
            return collection

        # 2) try profile metadata file directly
        mpath = os.path.join(
            self.get_profile_dir(profile_name), self.profile_metadata_filename
        )
        meta = None
        if os.path.exists(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                meta = None

        if meta:
            collection = meta.get("collection")
            if collection:
                # sync to root metadata
                profile_dir = meta.get("base_path") or self.get_profile_dir(profile_name)
                self._set_root_collection(profile_name, collection, profile_dir=profile_dir)
                return collection

        # 3) nothing found: assign and persist default collection
        profile_dir = self.get_profile_dir(profile_name)
        self._set_root_collection(profile_name, self.default_collection, profile_dir=profile_dir)
        return self.default_collection

    def set_profile_collection(self, profile_name, collection):
        """
        Public method: set the collection of a profile.

        Updates BOTH:
            - root metadata (path + collection)
            - profile metadata file ("collection" key)
        """
        profile_dir = self.get_profile_dir(profile_name)

        # update root metadata
        self._set_root_collection(profile_name, collection, profile_dir=profile_dir)

        # update profile metadata
        mpath = self._metadata_path_from_dir(profile_dir)
        if os.path.exists(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                meta = {}
        else:
            meta = {}

        meta.setdefault("profile_name", profile_name)
        meta.setdefault("videos", meta.get("videos", {}))
        meta["base_path"] = meta.get("base_path") or profile_dir
        meta["collection"] = collection

        _atomic_write_json(mpath, meta)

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

        # Ensure root metadata has this profile registered with a path + collection.
        # If it already exists, its collection is preserved; otherwise default.
        self._register_profile_dir(folder_name, profile_dir)
        collection = self.get_profile_collection(folder_name)

        mpath = self._metadata_path_from_dir(profile_dir)
        if os.path.exists(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {
                    "profile_name": folder_name,
                    "platform": platform,
                    "profile_id": profile_id,
                    "display_name": display_name or profile_id or folder_name,
                    "created_at": now_iso(),
                    "source_urls": [],
                    "base_path": profile_dir,
                    "videos": {},
                    "collection": collection,
                }
        else:
            ensure_dir(profile_dir)
            data = {
                "profile_name": folder_name,
                "platform": platform,
                "profile_id": profile_id,
                "display_name": display_name or profile_id or folder_name,
                "created_at": now_iso(),
                "source_urls": [],
                "base_path": profile_dir,
                "videos": {},
                "collection": collection,
            }

        urls = data.setdefault("source_urls", [])
        if source_url not in urls:
            urls.append(source_url)

        if platform:
            data["platform"] = platform
        if profile_id:
            data["profile_id"] = profile_id
        if display_name:
            data["display_name"] = display_name

        # keep collection consistent
        if not data.get("collection"):
            data["collection"] = collection
        else:
            collection = data["collection"]

        data["base_path"] = profile_dir

        # Saving will also sync root metadata with the final collection value.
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
        preserving the profile's collection.
        """
        new_parent_dir = os.path.abspath(new_parent_dir)
        ensure_dir(new_parent_dir)

        data = self._load_root_meta()
        profiles = data.setdefault("profiles", {})
        entry = profiles.get(profile_name)
        if entry and entry.get("path"):
            old_dir = entry["path"]
            collection = entry.get("collection") or self.default_collection
        else:
            old_dir = self.get_profile_dir(profile_name)
            collection = self.get_profile_collection(profile_name)

        if not os.path.isdir(old_dir):
            return False

        new_dir = os.path.join(new_parent_dir, os.path.basename(old_dir))
        new_dir = os.path.abspath(new_dir)
        if new_dir == os.path.abspath(old_dir):
            return True

        if os.path.exists(new_dir):
            return False

        shutil.copytree(old_dir, new_dir)

        profiles[profile_name] = {"path": new_dir, "collection": collection}
        self._save_root_meta(data)

        old_meta_path = self._metadata_path_from_dir(old_dir)
        if os.path.isfile(old_meta_path):
            try:
                with open(old_meta_path, "r", encoding="utf-8") as f:
                    old_meta = json.load(f)
            except Exception:
                old_meta = {}
            old_meta["relocate_to"] = new_dir
            _atomic_write_json(old_meta_path, old_meta)

        new_meta_path = self._metadata_path_from_dir(new_dir)
        if os.path.isfile(new_meta_path):
            try:
                with open(new_meta_path, "r", encoding="utf-8") as f:
                    new_meta = json.load(f)
            except Exception:
                new_meta = {}
        else:
            new_meta = {
                "profile_name": profile_name,
                "base_path": new_dir,
                "videos": {},
                "collection": collection,
            }

        new_meta["base_path"] = new_dir
        new_meta["relocate_to"] = new_dir
        new_meta["relocate_from"] = old_dir
        new_meta.setdefault("collection", collection)
        _atomic_write_json(new_meta_path, new_meta)

        try:
            shutil.rmtree(old_dir)
            try:
                with open(new_meta_path, "r", encoding="utf-8") as f:
                    final_meta = json.load(f)
            except Exception:
                final_meta = new_meta
            final_meta.pop("relocate_to", None)
            final_meta.pop("relocate_from", None)
            final_meta["base_path"] = new_dir
            final_meta.setdefault("collection", collection)
            _atomic_write_json(new_meta_path, final_meta)
        except Exception:
            pass

        return True
