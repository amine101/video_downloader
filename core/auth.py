# core/auth.py

import os
import json
import time
import logging
from urllib.parse import urlparse
import sys

try:
    import winreg  # Windows registry (py >=3)
except ImportError:
    winreg = None

import browser_cookie3

from .utils import ensure_dir

DEFAULT_VALIDITY_DAYS = 30

logger = logging.getLogger(__name__)


class SiteAuthManager:
    """
    Manages per-site cookies (for yt-dlp) and site metadata.
    Cookie files are stored as Netscape cookie files so yt-dlp can use them.
    """

    def __init__(self, auth_config: dict):
        # auth_config example (from YAML):
        # auth:
        #   cookie_dir: "~/.my_downloader/cookies"
        #   sites:
        #     tiktok:
        #       name: "TikTok"
        #       login_url: "https://www.tiktok.com/login"
        #       domains: [".tiktok.com"]
        #     youtube:
        #       name: "YouTube"
        #       login_url: "https://accounts.google.com/ServiceLogin?service=youtube"
        #       domains: [".youtube.com"]
        self.config = auth_config or {}
        cookie_dir = self.config.get("cookie_dir", "./cookies")
        self.cookie_dir = os.path.abspath(os.path.expanduser(cookie_dir))
        ensure_dir(self.cookie_dir)

        self.sites = self.config.get("sites", {})
        self._last_cookie_errors: list[tuple[str, str]] = []   # (browser_name, error_message)

       # Detect default browser on Windows (if possible)
        self.default_browser = self._detect_default_browser()
        logger.info(
            "Initialized SiteAuthManager with cookie_dir=%s, %d site(s) configured, default_browser=%s",
            self.cookie_dir,
            len(self.sites),
            self.default_browser,
        )

    @property
    def last_cookie_errors(self) -> list[tuple[str, str]]:
        return self._last_cookie_errors

    def _detect_default_browser(self) -> str | None:
        """
        Best-effort detection of the default HTTPS handler browser on Windows.

        Returns a logical browser name matching browser_cookie3 loaders:
        'chrome', 'edge', 'firefox', 'opera', 'vivaldi', 'brave', or None.
        """
        if sys.platform != "win32" or winreg is None:
            logger.debug("Default browser detection skipped (platform=%s)", sys.platform)
            return None

        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
            )
            progid, _ = winreg.QueryValueEx(key, "ProgId")
            winreg.CloseKey(key)
        except OSError as e:
            logger.debug("Could not read UserChoice registry for default browser: %s", e)
            return None

        progid = str(progid)
        logger.debug("Default browser ProgId=%s", progid)

        # Map common ProgId values to browser_cookie3 names
        mapping = {
            "ChromeHTML": "chrome",
            "MSEdgeHTM": "edge",
            "FirefoxURL": "firefox",
            "OperaStable": "opera",
            "OperaHTML": "opera",
            "VivaldiHTM": "vivaldi",
            "BraveHTML": "brave",
        }

        for prefix, name in mapping.items():
            if progid.startswith(prefix):
                logger.debug(
                    "Detected default browser from ProgId=%s -> %s", progid, name
                )
                return name

        logger.debug("No known browser mapping for ProgId=%s", progid)
        return None
    



    # ---------- public API used by downloader ----------

    def ensure_cookies_for_url(self, url: str, log_cb=None) -> str | None:
        """
        Given a URL, figure out which site it belongs to and return the cookie file path
        if we have valid cookies for it. Otherwise return None.
        """
        log = log_cb or (lambda msg: None)

        logger.debug("ensure_cookies_for_url called with url=%s", url)
        site_id = self._site_id_from_url(url)
        if not site_id:
            logger.debug("No matching site found for url=%s", url)
            return None

        logger.debug("Matched url=%s to site_id=%s", url, site_id)
        if not self.has_valid_cookies(site_id):
            msg = f"[auth] No valid cookies for site '{site_id}'."
            logger.info(msg)
            log(msg)
            return None

        cookie_file = self.cookie_file_for_site(site_id)
        msg = f"[auth] Found cookie file for '{site_id}': {cookie_file}"
        logger.info(msg)
        log(msg)
        return cookie_file

    # ---------- public API used by GUI ----------

    def list_sites(self):
        """
        Return list of dicts:
        [
          {
            "id": "tiktok",
            "name": "TikTok",
            "logged_in": True/False,
            "last_updated": timestamp or None,
          },
          ...
        ]
        """
        result = []
        for site_id, sconf in self.sites.items():
            status = self.get_cookie_status(site_id)
            result.append(
                {
                    "id": site_id,
                    "name": sconf.get("name", site_id),
                    "logged_in": status["valid"],
                    "last_updated": status["last_updated"],
                }
            )

        logger.debug("list_sites -> %s", result)
        return result

    def cookie_file_for_site(self, site_id: str) -> str:
        return os.path.join(self.cookie_dir, f"{site_id}.txt")

    def cookie_meta_file_for_site(self, site_id: str) -> str:
        return os.path.join(self.cookie_dir, f"{site_id}.meta.json")

    def get_cookie_status(self, site_id: str) -> dict:
        """
        Simple heuristic: cookie file exists, and meta 'last_updated'
        is not older than DEFAULT_VALIDITY_DAYS.
        """
        cookie_file = self.cookie_file_for_site(site_id)
        if not os.path.isfile(cookie_file):
            logger.debug(
                "Cookie file missing for site_id=%s: %s", site_id, cookie_file
            )
            return {"valid": False, "last_updated": None}

        meta_file = self.cookie_meta_file_for_site(site_id)
        last_updated = None

        if os.path.isfile(meta_file):
            try:
                with open(meta_file, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                    last_updated = meta.get("last_updated")
                    logger.debug(
                        "Meta file for site_id=%s: last_updated=%s",
                        site_id,
                        last_updated,
                    )
            except Exception as e:
                logger.warning(
                    "Failed to read meta file for site_id=%s: %s", site_id, e
                )

        if last_updated is None:
            # fallback: use mtime of cookie file
            last_updated = int(os.path.getmtime(cookie_file))
            logger.debug(
                "Using cookie file mtime as last_updated for site_id=%s: %s",
                site_id,
                last_updated,
            )

        age_days = (time.time() - last_updated) / 86400.0
        valid_days = self.config.get("validity_days", DEFAULT_VALIDITY_DAYS)
        valid = age_days <= valid_days

        logger.debug(
            "Cookie status for site_id=%s: age_days=%.2f, limit_days=%s, valid=%s",
            site_id,
            age_days,
            valid_days,
            valid,
        )

        return {"valid": valid, "last_updated": last_updated}

    def has_valid_cookies(self, site_id: str) -> bool:
        status = self.get_cookie_status(site_id)
        return status["valid"]

    def get_login_url(self, site_id: str) -> str | None:
        site = self.sites.get(site_id) or {}
        login_url = site.get("login_url")
        logger.debug("get_login_url(site_id=%s) -> %s", site_id, login_url)
        return login_url

    def get_domains_for_site(self, site_id: str) -> list[str]:
        site = self.sites.get(site_id) or {}
        domains = site.get("domains", [])
        logger.debug("get_domains_for_site(site_id=%s) -> %s", site_id, domains)
        return domains

    def save_netscape_cookie_file(self, site_id: str, netscape_lines: list[str]):
        """
        GUI calls this after user logged in and we captured cookies
        in Netscape (yt-dlp compatible) format.
        """
        cookie_file = self.cookie_file_for_site(site_id)
        logger.info(
            "Saving %d cookie line(s) to cookie file for site_id=%s: %s",
            len(netscape_lines),
            site_id,
            cookie_file,
        )

        with open(cookie_file, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n")
            for line in netscape_lines:
                f.write(line)

        meta_file = self.cookie_meta_file_for_site(site_id)
        meta = {"last_updated": int(time.time())}
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(meta, f)

        logger.debug("Updated meta file for site_id=%s: %s", site_id, meta_file)


    def delete_cookies(self, site_id: str) -> bool:
        """
        Delete the stored cookies and metadata for a site.

        Returns True if at least one file was deleted, False otherwise.
        """
        cookie_file = self.cookie_file_for_site(site_id)
        meta_file = self.cookie_meta_file_for_site(site_id)

        deleted_any = False

        try:
            if os.path.isfile(cookie_file):
                os.remove(cookie_file)
                logger.info(
                    "Deleted cookie file for site_id=%s: %s",
                    site_id,
                    cookie_file,
                )
                deleted_any = True
        except Exception as e:
            logger.warning(
                "Failed to delete cookie file for site_id=%s (%s): %s",
                site_id,
                cookie_file,
                e,
            )

        try:
            if os.path.isfile(meta_file):
                os.remove(meta_file)
                logger.info(
                    "Deleted cookie meta file for site_id=%s: %s",
                    site_id,
                    meta_file,
                )
                deleted_any = True
        except Exception as e:
            logger.warning(
                "Failed to delete cookie meta file for site_id=%s (%s): %s",
                site_id,
                meta_file,
                e,
            )

        # after deleting, the site will show "Not logged in" via get_cookie_status()
        return deleted_any

    # ---------- helpers ----------

    def _site_id_from_url(self, url: str) -> str | None:
        parsed = urlparse(url)
        host = parsed.netloc.lower()

        logger.debug("_site_id_from_url: host=%s", host)

        for site_id, sconf in self.sites.items():
            for domain in sconf.get("domains", []):
                d = domain.lower()
                if host == d.lstrip(".") or host.endswith(d):
                    logger.debug(
                        "Matched host=%s to site_id=%s via domain=%s", host, site_id, d
                    )
                    return site_id

        logger.debug("No site_id matched for host=%s", host)
        return None
    

    def collect_cookies_from_browsers(self, site_id: str) -> list[str]:
        """
        Read cookies from known browsers for this site, and return Netscape
        cookie lines. Does NOT write to disk by itself.

        - Tries the OS default browser first (if detected and supported).
        - Then falls back to the rest.
        - Records browser-specific loader errors in self._last_cookie_errors.
        """
        allowed_domains = [d.lower() for d in self.get_domains_for_site(site_id)]
        logger.info(
            "Collecting cookies from browsers for site_id=%s, allowed_domains=%s",
            site_id,
            allowed_domains,
        )

        self._last_cookie_errors = []  # reset on each call

        if not allowed_domains:
            logger.warning(
                "collect_cookies_from_browsers called for site_id=%s but no domains configured",
                site_id,
            )
            return []

        netscape_lines: list[str] = []

        # Base loader map: name -> loader function (or None if not supported)
        base_loaders = {
            "chrome":   browser_cookie3.chrome,
            "chromium": browser_cookie3.chromium,
            "edge":     browser_cookie3.edge,
            "firefox":  browser_cookie3.firefox,
            "brave":    browser_cookie3.brave,
            "opera":    browser_cookie3.opera,
            "vivaldi":  getattr(browser_cookie3, "vivaldi", None),
        }

        # Build ordered list: default browser first (if known + supported), then others
        ordered_names: list[str] = []
        if self.default_browser in base_loaders and base_loaders[self.default_browser]:
            ordered_names.append(self.default_browser)

        for name in base_loaders.keys():
            if name not in ordered_names:
                ordered_names.append(name)

        logger.debug(
            "Browser cookie loader order for site_id=%s: %s",
            site_id,
            ordered_names,
        )

        jars = []
        for name in ordered_names:
            fn = base_loaders.get(name)
            if fn is None:
                logger.debug("Browser %s not supported by browser_cookie3", name)
                continue
            try:
                jar = fn()
                jars.append((name, jar))
                logger.debug("Loaded cookies from browser: %s", name)
            except Exception as e:
                msg = f"{e}"
                logger.warning("Failed to load cookies from browser %s: %s", name, msg)
                self._last_cookie_errors.append((name, msg))

        total_cookies_considered = 0
        total_cookies_kept = 0

        for name, jar in jars:
            browser_kept = 0
            browser_total = 0
            for c in jar:
                browser_total += 1
                domain = (c.domain or "").lower()
                if not domain:
                    continue

                # Keep only cookies for configured domains
                if not any(
                    domain == d.lstrip(".") or domain.endswith(d)
                    for d in allowed_domains
                ):
                    continue

                include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
                path = c.path or "/"
                secure = "TRUE" if c.secure else "FALSE"
                expires = int(c.expires) if getattr(c, "expires", None) else 0

                name_ = c.name or ""
                value = c.value or ""

                line = (
                    f"{domain}\t{include_subdomains}\t{path}\t{secure}\t"
                    f"{expires}\t{name_}\t{value}\n"
                )
                netscape_lines.append(line)
                browser_kept += 1

            total_cookies_considered += browser_total
            total_cookies_kept += browser_kept
            logger.debug(
                "Browser %s: considered=%d, kept=%d",
                name,
                browser_total,
                browser_kept,
            )

        logger.info(
            "Finished collecting cookies for site_id=%s: considered=%d, kept=%d",
            site_id,
            total_cookies_considered,
            total_cookies_kept,
        )

        if not netscape_lines:
            logger.warning(
                "No cookies collected for site_id=%s from any browser; "
                "are you logged in only in an unsupported browser or profile?",
                site_id,
            )

        return netscape_lines


