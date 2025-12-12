Build notes — Creating platform executables
=========================================

This project supports building bundled executables using PyInstaller. The project includes two main applications:
- **Video Downloader**: Main download and management application (from `main.py`)
- **Video Player**: Standalone video player (from `player_app.py`)

System Requirements
-------------------
- Python 3.9+ (3.10 / 3.11 recommended)
- PyInstaller installed: `pip install pyinstaller`
- All dependencies from `requirements.txt` installed
- (Optional) PyQt6-WebEngine for web content display: `pip install PyQt6-WebEngine`

Quick build (Linux/macOS/WSL):
```bash
./scripts/build_exe.sh
```

Quick build (Windows):
```powershell
scripts\build_exe.bat
```

Customize build (Video Downloader):
```bash
python scripts/build_exe.py --entry main.py --name "Video Downloader" --icon files/Downloader_logo.ico --onefile --windowed
```

Customize build (Video Player):
```bash
python scripts/build_exe.py --entry player_appy.py --name "Video Player" --icon files/Player_logo.ico --onefile --windowed
```

Artifacts
---------
- Output executables are placed under `dist/` by default.

Building Both Applications
--------------------------
To build both the main downloader and player as standalone executables:

```bash
# Build Video Downloader
python scripts/build_exe.py --entry main.py --name "Video Downloader" --icon files/Downloader_logo.ico --onefile --windowed --install-deps

# Build Video Player
python scripts/build_exe.py --entry player_app.py --name "Video Player" --icon files/Player_logo.ico --onefile --windowed --install-deps
```

Notes
-----
 - Icon files are included: `files/Downloader_logo.ico` for the downloader and `files/Player_logo.ico` for the player.
- The script autos-includes `files/` and `config.yaml` in the package so assets and defaults are bundled in the executable.
 - To check whether requirements are already installed, use: `./scripts/build_exe.sh --check-deps` or run on Windows `scripts\build_exe.bat --check-deps`.
 - To install requirements and then build automatically, use: `./scripts/build_exe.sh --install-deps`.
 - The `--entry` parameter specifies the main Python entry point: use `main.py` for the downloader or `player_appy.py` for the player application.

Troubleshooting Build Issues
----------------------------

**Issue: PyInstaller not found**
```bash
pip install pyinstaller
```

**Issue: Missing dependencies during build**
```bash
python scripts/build_exe.py --entry main.py --name "Video Downloader" --install-deps --onefile --windowed
```

**Issue: Icon not included in executable**
- Ensure `files/Downloader_logo.ico` (for downloader) or `files/Player_logo.ico` (for player) exists
- Icon files should already be in the `files/` directory

**Issue: Build succeeds but executable crashes on startup**
- Try without `--onefile` first: `python scripts/build_exe.py --entry main.py --name "Video Downloader" --windowed`
- Check console output for error messages by building with `--console` instead of `--windowed`

**Issue: Built executable is very large**
- This is normal for PyInstaller bundles with PyQt6
- Use `--onefile` to get a single executable instead of a directory

Platform-Specific Notes
-----------------------

### Windows
- Use `scripts\build_exe.bat` for easy building
- Executables are created in `dist\` directory
- Ensure Python is in your PATH

### macOS/Linux
- Use `./scripts/build_exe.sh` for building
- May need to make script executable: `chmod +x scripts/build_exe.sh`
- Executables are created in `dist/` directory

Build Verification
-------------------

After building, verify the executable:
```bash
# Windows
dist\Video\ Downloader.exe --version
# or macOS/Linux
./dist/Video\ Downloader --version
```
