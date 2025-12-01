# Copilot Instructions for VideoDownloader

> NOTE: This file contains internal Copilot & contributor guidance — for user-facing usage and build instructions, see `../README.md`.

## Project Overview
This VideoDownloader project is a Python-based wrapper around `yt-dlp` for downloading and managing metadata for videos from platforms like YouTube and TikTok. It supports both CLI and GUI interfaces, with per-user profiles, metadata management, and optional authentication via browser cookies.

## Architecture & Key Components
- **Entry Points:**
  - `main.py`: Launches GUI by default, CLI with `--cli` argument.
  - `main_cli.py` / `main_gui.py`: Direct entry for CLI/GUI modes.
- **Core Logic:**
  - `core/downloader.py`: Main video download logic, metadata updates, thumbnail handling, and file operations.
  - `core/metadata_manager.py`: Handles profile-based metadata, atomic JSON writes, and profile folder management.
  - `core/auth.py`: Manages per-site authentication using browser cookies (via `browser-cookie3`).
  - `core/config.py`: Loads and manages configuration, including paths for downloads, logs, and auth.
- **Interfaces:**
  - `interfaces/cli_app.py`: CLI argument parsing and command dispatch.
  - `interfaces/gui_app.py`: PyQt6-based GUI for user interaction.
  - `interfaces/grid_manager.py`: Grid layout logic for GUI.

## Developer Workflows
- **Install dependencies:**
  ```bash
  pip install -r requirements.txt
  ```
- **Run CLI:**
  ```bash
  python main.py --cli refresh --url <SOURCE_URL>
  ```
- **Run GUI:**
  ```bash
  python main.py
  ```
  Use `scripts/build_exe.py` for automated builds. Example:
  ```bash
  ./scripts/build_exe.sh
  # or on Windows (cmd/powershell)
  scripts\build_exe.bat
  ```
  - Default name: `Video Downloader` (entry: `main.py`).
  - Icon source: `files/logo.ico` — provide ICO for best results on Windows.
  - Additional options: `--onefile`, `--no-onefile`, `--windowed`, `--console`, `--distpath`.
  See `BUILD.md` for more details.

- **Build script flags:**
  - `--check-deps`: Verify that packages listed in `requirements.txt` are installed (returns non-zero if not).
  - `--install-deps`: Attempt to install missing requirements from `requirements.txt` before building.
  - The shell wrapper (`scripts/build_exe.sh`) and batch wrapper (`scripts/build_exe.bat`) honor `--check-deps` and `--install-deps` and will call pip accordingly. To convert a PNG to ICO before removing the PNG, use `scripts/convert_logo_to_ico.py` (requires Pillow).

## Project-Specific Patterns
- **Metadata:**
  - Each user/profile has a dedicated folder and metadata file (`_metadata.json`).
  - Root metadata is stored in `_root_metadata.json` in the download root.
  - Atomic writes for metadata to avoid corruption (see `core/metadata_manager.py`).
- **Auth:**
  - Cookie files are managed per-site and stored in a dedicated auth directory.
  - Auth config is loaded from `config.yaml` or default config in `core/config.py`.
- **Download Logic:**
  - Uses `yt-dlp` with custom output templates and optional cookies.
  - Thumbnails are downloaded and stored locally per video.
  - Videos are tracked for local/remote deletion and ignored status.

## Conventions & Integration Points
- **Configurable paths** for downloads, logs, and auth (see `core/config.py`).
- **Extensible command structure** in CLI (`interfaces/cli_app.py`).
- **GUI and CLI share core logic** via `core/downloader.py` and `core/metadata_manager.py`.
- **External dependencies:**
  - `yt-dlp`, `PyQt6`, `browser-cookie3`, `pyyaml`, `pyinstaller`.

## Examples
- To refresh and download missing videos for a user/channel:
  ```bash
  python main.py --cli refresh --url https://www.youtube.com/@exampleuser
  ```
- To list known videos:
  ```bash
  python main.py --cli list --url https://www.youtube.com/@exampleuser
  ```

## Key Files & Directories
- `core/` — Core logic and utilities
- `interfaces/` — CLI and GUI entry points
- `config.yaml` — User configuration
- `requirements.txt` — Python dependencies
- `build/` — PyInstaller build artifacts

---
_If any section is unclear or missing important details, please provide feedback to improve these instructions._
