# VideoDownloader

VideoDownloader is a Python-based wrapper around `yt-dlp` for downloading and managing videos and metadata from platforms like YouTube and TikTok. It provides both a command-line interface (CLI) and a PyQt6 GUI, supports per-user profiles, metadata management, and optional authentication using browser cookies.

---

## Features ✅

- Cross-platform: Python-based and runnable on Windows, macOS, and Linux
- GUI (PyQt6) and CLI interfaces
- Metadata management (per-profile and root metadata JSONs) with atomic writes
- Optional authentication via browser cookies (using `browser-cookie3`)
- Thumbnails and video file management
- Configurable download paths, logs, and auth settings

---

## Quick start 💡

Prerequisites:
- Python 3.9+ (3.10 / 3.11 recommended)
- Install dependencies:

```bash
pip install -r requirements.txt
```

Run the GUI (default):

```bash
python main.py
```

Run an example CLI command (refresh and download missing videos from a channel):

```bash
python main.py --cli refresh --url https://www.youtube.com/@exampleuser
```

List known videos via CLI:

```bash
python main.py --cli list --url https://www.youtube.com/@exampleuser
```

---


### Player Application



## Configuration ⚙️

This project reads options from `config.yaml` in the repo root. The `core/config.py` file contains logic for loading defaults and merging user-provided config values.

Key configurable areas:
- Downloads path
- Authentication cookies location
- Logging directory
- Per-site and per-profile settings

---

## Architecture & Important Files 🔧

- `main.py`: Launches GUI by default; pass `--cli` for CLI mode
- `main_cli.py` / `main_gui.py`: Direct entry points for CLI/GUI
- `player_appy.py`: Standalone video player application
- `core/downloader.py`: Main download logic, metadata updates, thumbnail handling
- `core/metadata_manager.py`: Profile-based metadata handling and atomic writes
- `core/auth.py`: Cookie-based auth handling
- `core/config.py`: Configuration loader
- `core/player_controller.py`: Video player control logic
- `core/player_metadata_manager.py`: Player-specific metadata management
- `core/playlist_manager.py`: Playlist management utilities
- `interfaces/gui_app.py` / `interfaces/cli_app.py`: Frontend interfaces
- `interfaces/video_player_window.py`: Video player GUI window
- `scripts/`: Build and helper scripts (e.g., `build_exe.sh`, `build_exe.bat`, `build_exe.py`)


---

## License & Credits

This project builds on `yt-dlp` and uses multiple open-source packages. Be sure to comply with their licenses. Add a LICENSE file if needed.

