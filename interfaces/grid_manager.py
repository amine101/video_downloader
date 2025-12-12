#interfaces\grid_manager.py

import os

from PyQt6.QtGui import QPixmap


class GridManager(object):
    """
    Central place for grid size / aspect / column calculations.
    """

    def __init__(self, app_config):
        gui_cfg = app_config.get("gui", {})
        self.grid_defaults = gui_cfg.get("grid", {})
        self.presets = gui_cfg.get("grid_presets", {})
        self.platform_aspect = gui_cfg.get("platform_aspect", {})

        self.mode = "medium"
        # profile_name -> "vertical" / "horizontal"
        self._profile_orientation_cache = {}

    # ---------- mode management ----------

    def set_mode(self, mode_name):
        self.mode = (mode_name or "medium").lower()

    def get_mode(self):
        return self.mode

    # ---------- internal config helpers ----------

    def _mode_cfg(self):
        return self.presets.get(self.mode, {})

    def _sizes_for_orientation(self, orientation):
        """
        Return dict: thumb_width, thumb_height, tile_padding, min_columns
        for current mode and given orientation ("vertical"/"horizontal").
        """
        base = self.grid_defaults
        mode_cfg = self._mode_cfg()

        orient_cfg = (
            mode_cfg.get(orientation)
            or mode_cfg.get("horizontal")
            or mode_cfg.get("vertical")
            or {}
        )

        thumb_w = orient_cfg.get("thumb_width", base.get("thumb_width", 240))
        thumb_h = orient_cfg.get("thumb_height", base.get("thumb_height", 135))

        tile_padding = mode_cfg.get("tile_padding", base.get("tile_padding", 40))
        min_cols = mode_cfg.get("min_columns", base.get("min_columns", 1))

        return {
            "thumb_width": int(thumb_w),
            "thumb_height": int(thumb_h),
            "tile_padding": int(tile_padding),
            "min_columns": int(min_cols),
        }

    # ---------- public API ----------

    def calc_columns(self, available_width):
        """
        Compute number of columns so we use as much width as possible,
        with no explicit max. Uses width of the horizontal (or vertical) preset.
        """
        sizes = self._sizes_for_orientation("horizontal")
        thumb_w = sizes["thumb_width"]
        tile_padding = sizes["tile_padding"]
        min_cols = sizes["min_columns"]

        effective_tile = max(1, thumb_w + tile_padding)
        cols = max(1, available_width // effective_tile)
        if cols < min_cols:
            cols = min_cols
        return cols

    def get_thumb_size_for_orientation(self, orientation):
        """
        Return (thumb_width, thumb_height) for the given orientation.
        """
        sizes = self._sizes_for_orientation(
            "vertical" if orientation == "vertical" else "horizontal"
        )
        return sizes["thumb_width"], sizes["thumb_height"]

    def determine_orientation_for_profile(self, profile_name, meta, videos):
        """
        Decide "vertical" / "horizontal" for a profile:
          1. Check platform_aspect mapping.
          2. If unknown, inspect first thumbnail's aspect ratio.
          3. Default to "horizontal".
        Result is cached per profile.
        """
        if profile_name in self._profile_orientation_cache:
            return self._profile_orientation_cache[profile_name]

        platform = (meta or {}).get("platform") or ""
        orientation = self.platform_aspect.get(platform)
        if orientation in ("vertical", "horizontal"):
            self._profile_orientation_cache[profile_name] = orientation
            return orientation

        base_path = (meta or {}).get("base_path") or ""
        orientation = "horizontal"

        for video_id, info in videos:
            thumb_local = info.get("thumbnail_local")
            if not thumb_local:
                continue

            if os.path.isabs(thumb_local):
                thumb_path = thumb_local
            else:
                thumb_path = os.path.join(base_path, thumb_local)

            if not os.path.exists(thumb_path):
                continue

            pm = QPixmap(thumb_path)
            if pm.isNull():
                continue

            if pm.height() > pm.width():
                orientation = "vertical"
            else:
                orientation = "horizontal"
            break

        self._profile_orientation_cache[profile_name] = orientation
        return orientation

    def clear_profile_orientation_cache(self):
        self._profile_orientation_cache.clear()
