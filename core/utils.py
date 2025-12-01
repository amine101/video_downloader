import os
import sys
import re
import hashlib
import datetime
import subprocess


def now_iso():
    """Return current UTC time as ISO 8601 string."""
    return datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def user_key_from_url(source_url):
    """Legacy helper; kept for potential reuse."""
    h = hashlib.sha1(source_url.encode("utf-8")).hexdigest()
    return h[:12]


def slugify(value):
    """
    Make a filesystem-safe slug from a profile ID / username.
    """
    value = str(value or "").strip()
    if not value:
        return "profile"
    value = value.replace(os.sep, "_").replace("/", "_")
    value = re.sub(r"[^0-9A-Za-z._-]+", "_", value)
    value = value.strip("._-")
    if not value:
        value = "profile"
    return value[:64]


def shorten_text(text, max_len=60):
    """Shorten text for display."""
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."

def ensure_dir(path):
    """
    Create directory if it does not exist.
    """
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)


def open_path(path):
    """
    Open a file or folder with the default associated application.
    """
    path = os.path.abspath(path)
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform.startswith("darwin"):
        subprocess.run(["open", path])
    else:
        subprocess.run(["xdg-open", path])


def open_folder(path):
    """
    Open a file manager window.

    - If 'path' is a file, try to open the folder AND select/highlight the file.
      * Windows: explorer /select,<file>
      * macOS: open -R <file>
      * Linux/other: open the containing folder (selection not guaranteed).
    - If 'path' is a directory, just open that directory.
    """
    if not path:
        return

    path = os.path.abspath(path)

    if os.path.isfile(path):
        folder = os.path.dirname(path)
        # Select/highlight file where possible
        if sys.platform.startswith("win"):
            # explorer /select,<filepath>
            try:
                subprocess.run(["explorer", "/select,", path])
            except Exception:
                # Fallback: just open folder
                subprocess.run(["explorer", folder])
        elif sys.platform.startswith("darwin"):
            # open -R <filepath> reveals the file in Finder
            try:
                subprocess.run(["open", "-R", path])
            except Exception:
                # Fallback: open the folder
                subprocess.run(["open", folder])
        else:
            # On most Linux DEs there is no universal "select file" CLI,
            # so open the containing folder as a best effort.
            try:
                subprocess.run(["xdg-open", folder])
            except Exception:
                pass
    else:
        # Path is a directory (or does not exist): open directory if possible
        folder = path
        if sys.platform.startswith("win"):
            try:
                subprocess.run(["explorer", folder])
            except Exception:
                pass
        elif sys.platform.startswith("darwin"):
            try:
                subprocess.run(["open", folder])
            except Exception:
                pass
        else:
            try:
                subprocess.run(["xdg-open", folder])
            except Exception:
                pass
