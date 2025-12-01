Build notes — Creating platform executables
=========================================

This project supports building a bundled executable using PyInstaller. By default the binary is created from `main.py` and is named `Video Downloader`.

Prerequisites
-------------
- Python 3.8+
- PyInstaller installed (pip install pyinstaller)
- (Optional) PyQt6-WebEngine if using the PyQt webengine in the GUI: pip install PyQt6-WebEngine

Quick build (Linux/macOS/WSL):
```bash
./scripts/build_exe.sh
```

Quick build (Windows):
```powershell
scripts\build_exe.bat
```

Customize build:
```bash
python scripts/build_exe.py --entry main.py --name "Video Downloader" --icon files/logo.png --onefile --windowed
```

Artifacts
---------
- Output executables are placed under `dist/` by default.

Notes
-----
 - Provide `files/logo.ico` for the Windows icon. If you have `logo.png` and want to generate an ICO, use `scripts/convert_logo_to_ico.py` (requires Pillow).
- The script autos-includes `files/` and `config.yaml` in the package so assets and defaults are bundled in the executable.
 - To check whether requirements are already installed, use: `./scripts/build_exe.sh --check-deps` or run on Windows `scripts\build_exe.bat --check-deps`.
 - To install requirements and then build automatically, use: `./scripts/build_exe.sh --install-deps`.
