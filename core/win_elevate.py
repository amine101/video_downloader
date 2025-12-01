# core/win_elevate.py
import os
import sys
import ctypes
import logging

logger = logging.getLogger(__name__)

def is_windows() -> bool:
    return os.name == "nt"

def is_user_admin() -> bool:
    if not is_windows():
        return False
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False

def relaunch_as_admin() -> bool:
    """
    Relaunch the current script with administrative rights (UAC prompt).
    Returns True if the launch request was successful (not the child exit code).
    """
    if not is_windows():
        logger.warning("relaunch_as_admin called on non-Windows platform")
        return False

    # Build command line: current script + args
    try:
        executable = sys.executable
        script = sys.argv[0]
        params = " ".join(f'"{arg}"' for arg in sys.argv[1:])
        cmd = f'"{script}" {params}'.strip()

        logger.info("Requesting elevation via ShellExecuteW: %s %s", executable, cmd)

        # SW_SHOWNORMAL = 1
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", executable, cmd, None, 1
        )
        # According to docs, >32 means success
        if ret <= 32:
            logger.error("ShellExecuteW(runAs) failed, return code=%s", ret)
            return False

        return True
    except Exception as e:
        logger.exception("Failed to relaunch as admin: %s", e)
        return False
