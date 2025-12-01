#!/usr/bin/env python3
"""
scripts/build_exe.py

Build a distributable executable with PyInstaller for this project.

Defaults:
 - Entry: main.py (GUI by default)
 - Name: "Video Downloader"
 - Icon: files/logo.ico (use ICO directly; prefer providing ICO for Windows)
 - Onefile: True
 - Windowed: True (no console window on Windows)

Usage examples:
  python scripts/build_exe.py
  python scripts/build_exe.py --onefile --name "Video Downloader" --icon files/logo.png
"""

from __future__ import annotations
import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def _is_windows() -> bool:
    return platform.system().lower().startswith("win")


def ensure_pillow_installed() -> bool:
    try:
        import PIL  # noqa: F401
        return True
    except Exception:
        return False


def convert_png_to_ico(png_path: Path, ico_path: Path) -> bool:
    """Try to convert PNG to ICO using Pillow. Return True if successful.
    This helper remains available but the build script defaults to ICOs.
    """
    try:
        from PIL import Image
    except Exception:
        return False

    img = Image.open(png_path)
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    img.save(ico_path, format="ICO", sizes=sizes)
    return True


def build_executable(
    entry: Path,
    name: str,
    icon: Path | None,
    onefile: bool = True,
    windowed: bool = True,
    add_data: list[tuple] | None = None,
    distpath: Path | None = None,
    clean: bool = True,
    extra_args: list[str] | None = None,
):
    entry = Path(entry)
    if not entry.exists():
        raise SystemExit(f"Entry point not found: {entry}")

    # __file__ is scripts/build_exe.py; parents[1] is repo root — ensure cwd is repo root
    cwd = Path(__file__).resolve().parents[1]
    os.chdir(cwd)

    if clean:
        shutil.rmtree("build", ignore_errors=True)
        shutil.rmtree("dist", ignore_errors=True)

    cmd = [sys.executable, "-m", "PyInstaller", "--name", name, "--noconfirm"]
    if onefile:
        cmd.append("--onefile")
    if windowed:
        cmd.append("--windowed")

    # Use the provided icon if it exists (we use .ico by default now).
    if icon:
        icon = Path(icon)
        if not icon.exists():
            print(f"Warning: Icon file not found: {icon}. Skipping icon option.")
            icon = None
        else:
            if icon.exists():
                cmd.extend(["--icon", str(icon)])

    # Add data files
    add_data = add_data or []
    for src, dest in add_data:
        src = Path(src)
        # PyInstaller uses different separators on windows vs posix
        sep = ";" if _is_windows() else ":"
        if src.exists():
            cmd.extend(["--add-data", f"{str(src)}{sep}{dest}"])

    if distpath:
        cmd.extend(["--distpath", str(distpath)])

    if extra_args:
        cmd.extend(extra_args)

    cmd.append(str(entry))

    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd)
    if res.returncode != 0:
        raise SystemExit("PyInstaller failed")

    print("Build complete. Output in: dist/")


def parse_requirements(req_path: Path | str = "requirements.txt") -> list[str]:
    """Return a list of top-level package names parsed from requirements.txt.
    The parsing is intentionally simple (splits on '==', '>=', '~=', '<').
    """
    p = Path(req_path)
    if not p.exists():
        return []
    pkgs: list[str] = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Remove extras and index/pip options: stuff after ; or @ or URLS
        # Ex: package[extra]==1.2.3 -> package
        if "@" in line and (line.startswith("http") or "git+" in line):
            # ignore VCS or direct URLs
            continue
        # Strip markers like 'package>=1.0' -> 'package'
        for sep in ["==", ">=", "<=", "~=", "<", ">"]:
            if sep in line:
                line = line.split(sep)[0]
                break
        # Remove extras like pkg[extra]
        if "[" in line:
            line = line.split("[")[0]
        # Remove inline options
        if ";" in line:
            line = line.split(";")[0]
        line = line.strip()
        if not line:
            continue
        pkgs.append(line)
    return pkgs


def check_requirements(req_path: str | Path = "requirements.txt") -> list[str]:
    """Check whether package *names* in requirements.txt can be imported by Python.
    Returns a list of missing package names.
    """
    pkgs = parse_requirements(req_path)
    missing = []
    # Special mappings for package -> import path variations
    import_map = {
        "pyqt6-webengine": ["PyQt6.QtWebEngineWidgets"],
        "pyqt6": ["PyQt6"],
        "pyyaml": ["yaml"],
        "pyinstaller": ["PyInstaller"],
        "yt-dlp": ["yt_dlp"],
        "browser-cookie3": ["browser_cookie3"],
        "winregistry": ["winregistry", "winreg"],
    }

    for pkg in pkgs:
        # Some package names differ from import names (e.g., PyQt6-WebEngine -> PyQt6.QtWebEngineWidgets)
        # Try a few simple heuristics: import pkg lowercased, try the top name itself.
        try:
            __import__(pkg)
            continue
        except Exception:
            # Try common derived module import (dash/underscore -> dot)
            name = pkg.replace("-", "_")
            try:
                __import__(name)
                continue
            except Exception:
                pass
            # Try mapping table
            key = pkg.lower()
            try_paths = import_map.get(key, [])
            tried = False
            for tp in try_paths:
                tried = True
                try:
                    __import__(tp)
                    break
                except Exception:
                    pass
            if tried:
                # If mapping provided and all mapping attempts failed, consider missing
                # Fall-through to append below
                pass
            else:
                # no mapping provided; try fallback name
                pass
            if key in import_map and any((__import__(p, {}, {}, []) is not None) for p in import_map.get(key, []) if True):
                # If any import in map succeeds, we don't add missing
                continue
            # Still missing
            missing.append(pkg)
    return missing


def install_requirements(req_path: str | Path = "requirements.txt") -> int:
    """Install requirements from path using pip. Returns the subprocess return code."""
    req = str(req_path)
    print(f"Installing from: {req}")
    return subprocess.run([sys.executable, "-m", "pip", "install", "-r", req]).returncode


def main():
    parser = argparse.ArgumentParser(description="Build binary with PyInstaller")
    parser.add_argument("--entry", default="main.py", help="Entry point for the build (default: main.py)")
    parser.add_argument("--name", default="Video Downloader", help="Name of the executable")
    parser.add_argument("--icon", default="files/logo.ico", help="Icon file for the executable (ico)")
    parser.add_argument("--onefile", action="store_true", default=True, help="Build onefile executable (default: True)")
    parser.add_argument("--no-onefile", dest="onefile", action="store_false", help="Don't build as onefile")
    parser.add_argument("--windowed", dest="windowed", action="store_true", default=True, help="Windowed app (no console) — default true")
    parser.add_argument("--console", dest="windowed", action="store_false", help="Open with console")
    parser.add_argument("--distpath", default=None, help="dist path (optional)")
    parser.add_argument("--clean/--no-clean", dest="clean", default=True)
    parser.add_argument("--add-data", action="append", nargs=2, metavar=("SRC", "DST"), help="Add data files (SRC DST)")
    parser.add_argument("--extra", nargs=argparse.REMAINDER, help="Extra args passed to PyInstaller")
    parser.add_argument("--check-deps", action="store_true", help="Check whether requirements in requirements.txt are installed")
    parser.add_argument("--install-deps", action="store_true", help="Install missing requirements from requirements.txt before building")
    args = parser.parse_args()

    # Check/install dependencies if requested
    if args.check_deps or args.install_deps:
        missing = check_requirements()
        if missing:
            print("Missing packages:", ", ".join(missing))
            if args.install_deps:
                print("Installing missing packages from requirements.txt...")
                rc = install_requirements()
                if rc != 0:
                    raise SystemExit("Failed to install requirements")
            else:
                print("Run with --install-deps to attempt to install them.")
                # If only checking, stop here and return non-zero so CI can fail safely
                raise SystemExit(1)
        else:
            print("All requirements from requirements.txt appear to be installed.")

    add_data = []
    if args.add_data:
        for src, dst in args.add_data:
            add_data.append((src, dst))

    build_executable(
        entry=args.entry,
        name=args.name,
        icon=args.icon if args.icon else None,
        onefile=args.onefile,
        windowed=args.windowed,
        add_data=add_data if add_data else [("files", "files"), ("config.yaml", ".")],
        distpath=Path(args.distpath) if args.distpath else None,
        clean=args.clean,
        extra_args=args.extra if args.extra else None,
    )


if __name__ == "__main__":
    main()
