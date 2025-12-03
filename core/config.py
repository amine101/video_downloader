# core/config.py

import os
import sys
import yaml
import copy
import logging

logging.basicConfig(
    level=logging.DEBUG,  # or INFO
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)


def _get_app_base_dir():
    """
    Return a per-user application data directory, suitable for packaging.
    Used for config, logs, and auth cookie files.
    """
    app_name = "VideoDownloader"
    home = os.path.expanduser("~")

    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA", home)
        return os.path.join(base, app_name)
    elif sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", app_name)
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
        return os.path.join(base, app_name)


APP_DIR = _get_app_base_dir()
os.makedirs(APP_DIR, exist_ok=True)

CONFIG_PATH = os.path.join(APP_DIR, "config.yaml")
LOG_DIR = os.path.join(APP_DIR, "logs")
AUTH_DIR = os.path.join(APP_DIR, "auth")
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(AUTH_DIR, exist_ok=True)


DEFAULT_CONFIG = {
    "paths": {
        "download_root": "~/Videos",
        "ask_download_root_on_start": True,
        "root_metadata_filename": "_root_metadata.json",
        "profile_metadata_filename": "_metadata.json",
    },
    "gui": {
        "window": {
            "default_width": 1300,
            "default_height": 850,
            "min_width": 1150,
            "min_height": 750,
        },
        "layout": {
            "width": {
                "left": 0.75,
                "log": 0.25,
            },
            "height_left": {
                "download": 0.25,
                "profiles": 0.75,
            },
        },
        "grid": {
            "min_columns": 1,
            "thumb_width": 240,
            "thumb_height": 135,
            "tile_padding": 40,
        },
        "grid_presets": {
            "small": {
                "min_columns": 2,
                "tile_padding": 32,
                "vertical": {
                    "thumb_width": 180,
                    "thumb_height": 320,
                },
                "horizontal": {
                    "thumb_width": 180,
                    "thumb_height": 101,
                },
            },
            "medium": {
                "min_columns": 1,
                "tile_padding": 40,
                "vertical": {
                    "thumb_width": 240,
                    "thumb_height": 400,
                },
                "horizontal": {
                    "thumb_width": 240,
                    "thumb_height": 135,
                },
            },
            "large": {
                "min_columns": 1,
                "tile_padding": 48,
                "vertical": {
                    "thumb_width": 320,
                    "thumb_height": 540,
                },
                "horizontal": {
                    "thumb_width": 320,
                    "thumb_height": 180,
                },
            },
        },
        "platform_aspect": {
            "www.tiktok.com": "vertical",
            "tiktok.com": "vertical",
            "m.tiktok.com": "vertical",
            "www.youtube.com": "horizontal",
            "youtube.com": "horizontal",
            "m.youtube.com": "horizontal",
            "youtu.be": "horizontal",
        },
        "preview": {
            "max_rows": 1,
        },
        "sections": {
            "min_heights": {
                "download": 150,
                "profiles": 250,
            },
        },
        "log_panel_min_width": 260,

        # Theme definitions & default theme key
        "themes": {
            "light": {
                "label": "Light",
                "stylesheet": """
QMenu {
    background-color: #FFFFFF;
    color: #000000;
}
QMenu::item:selected {
    background-color: #E5E5E5;
}
""",
                "use_system_palette": True,
            },
            "dark": {
                "label": "Dark",
                "stylesheet": """
QWidget {
    background-color: #232629;
    color: #F0F0F0;
}
QLineEdit, QPlainTextEdit, QComboBox, QTextEdit, QTreeView, QTableView, QListView {
    background-color: #2E3338;
    color: #F0F0F0;
    border: 1px solid #444;
}
QPushButton {
    background-color: #444A50;
    border: 1px solid #555;
    padding: 3px 8px;
}
QPushButton:hover {
    background-color: #4F5660;
}
QToolButton {
    background-color: transparent;
}
QMenu {
    background-color: #2E3338;
    color: #F0F0F0;
}
QMenu::item:selected {
    background-color: #444A50;
}
QScrollArea {
    background-color: #232629;
}
""",
                "use_system_palette": False,
            },
        },
        "default_theme": "light",
    },
    "cli": {
        "spinner_chars": ["|", "/", "-", "\\"],
    },
    # auth layout for SiteAuthManager + login GUI
    "auth": {
        # Where Netscape-style cookie files live
        "cookie_dir": os.path.join(AUTH_DIR, "cookies"),
        # How long cookies are considered valid (in days)
        "validity_days": 30,
        # Supported sites + login URLs + domains
        "sites": {
            "tiktok": {
                "name": "TikTok",
                "login_url": "https://www.tiktok.com/login",
                "domains": [".tiktok.com"],
            },
            "youtube": {
                "name": "YouTube",
                "login_url": "https://accounts.google.com/ServiceLogin?service=youtube",
                "domains": [".youtube.com", ".youtu.be"],
            },
        },
    },
}

_config = None


def _merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def load_config():
    """
    Load configuration, merging user config (if present) into DEFAULT_CONFIG.
    """
    global _config

    if _config is not None:
        logger.debug("Config already loaded; using cached config object (from %s).", CONFIG_PATH)
        return _config

    logger.debug("Loading configuration from %s", CONFIG_PATH)
    cfg = copy.deepcopy(DEFAULT_CONFIG)

    if os.path.isfile(CONFIG_PATH):
        logger.debug("Found existing config file at %s; merging with defaults.", CONFIG_PATH)
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user_cfg = yaml.safe_load(f) or {}
            if isinstance(user_cfg, dict):
                _merge(cfg, user_cfg)
                logger.debug("User configuration successfully merged with defaults.")
            else:
                logger.warning(
                    "Config file %s did not contain a dict; using defaults only.",
                    CONFIG_PATH,
                )
        except Exception as e:
            logger.exception("Failed to load config file %s; using defaults only. Error: %s",
                             CONFIG_PATH, e)
    else:
        logger.debug("Config file %s does not exist; using default configuration only.", CONFIG_PATH)

    dr = cfg.get("paths", {}).get("download_root", "~/Videos")
    cfg["paths"]["download_root"] = os.path.abspath(os.path.expanduser(dr))
    logger.debug("Effective download_root: %s", cfg["paths"]["download_root"])

    _config = cfg
    return _config


def save_config():
    """
    Save current configuration to CONFIG_PATH.
    """
    cfg = load_config()
    logger.debug("Saving configuration to %s", CONFIG_PATH)
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
        logger.debug("Configuration saved successfully.")
    except Exception as e:
        logger.exception("Failed to save configuration to %s: %s", CONFIG_PATH, e)


def set_download_root(path):
    cfg = load_config()
    new_root = os.path.abspath(path)
    logger.debug("Updating download_root to %s (config path: %s)", new_root, CONFIG_PATH)
    cfg["paths"]["download_root"] = new_root
    cfg["paths"]["ask_download_root_on_start"] = False
    save_config()


def set_default_theme(theme_key: str):
    """
    Persist the last used theme key in the config, so the app
    can restore it next time.
    """
    cfg = load_config()
    gui_cfg = cfg.setdefault("gui", {})
    gui_cfg["default_theme"] = theme_key
    logger.debug("Setting default_theme to '%s' in config.", theme_key)
    save_config()


def get_log_dir():
    os.makedirs(LOG_DIR, exist_ok=True)
    logger.debug("Using log directory: %s", LOG_DIR)
    return LOG_DIR


def get_auth_dir():
    os.makedirs(AUTH_DIR, exist_ok=True)
    logger.debug("Using auth directory: %s", AUTH_DIR)
    return AUTH_DIR
