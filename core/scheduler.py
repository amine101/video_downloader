# core/scheduler.py
#
# Core (non-UI) scheduler for profile auto-updates.
#
# Responsibilities:
# - Read per-profile schedule metadata from MetadataManager
# - Determine which profiles are due
# - Trigger updates via a caller-provided callback (enqueue_cb)
# - Advance next_run_at immediately when scheduled, to avoid repeated triggers
#
# Schedule format stored in profile metadata:
#   "schedule": {
#       "enabled": True,
#       "every_n": 6,
#       "unit": "hours" or "days",
#       "next_run_at": "2025-12-12T12:00:00",
#       "updated_at": "2025-12-12T11:14:03"
#   }
#
# Notes:
# - next_run_at is computed as (now + interval), then rounded UP to next whole hour.
# - Metadata uses naive ISO strings (no timezone) to match your existing app.

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple


def now_local_dt() -> datetime:
    """Return naive local datetime without microseconds (matches app convention)."""
    return datetime.now().replace(microsecond=0)


def dt_to_iso(dt: datetime) -> str:
    """Convert dt to naive ISO string without microseconds."""
    return dt.replace(microsecond=0).isoformat()


def iso_to_dt(s: str) -> Optional[datetime]:
    """Parse naive ISO string. Returns None if invalid."""
    if not s or not isinstance(s, str):
        return None
    try:
        # expects "YYYY-MM-DDTHH:MM:SS"
        return datetime.fromisoformat(s)
    except Exception:
        return None


def ceil_to_next_hour(dt: datetime) -> datetime:
    """
    Round UP to the next whole hour.
    If dt is already exactly on the hour, keep it.
    """
    dt = dt.replace(microsecond=0)
    if dt.minute == 0 and dt.second == 0:
        return dt
    return (dt.replace(minute=0, second=0) + timedelta(hours=1))


def compute_next_run_at(now: datetime, every_n: int, unit: str) -> datetime:
    """
    Compute next run time from 'now' based on (every_n, unit),
    then round UP to the next whole hour.
    """
    every_n = max(1, int(every_n or 1))
    unit = (unit or "hours").lower().strip()
    if unit not in ("hours", "days"):
        unit = "hours"

    if unit == "days":
        candidate = now + timedelta(days=every_n)
    else:
        candidate = now + timedelta(hours=every_n)

    return ceil_to_next_hour(candidate)


def schedule_to_display(schedule: Dict[str, Any]) -> str:
    """Human-friendly one-liner for UI display."""
    if not schedule or not isinstance(schedule, dict):
        return "Off"
    if not schedule.get("enabled"):
        return "Off"
    n = int(schedule.get("every_n") or 1)
    unit = (schedule.get("unit") or "hours").lower()
    if n == 1:
        unit_label = "day" if unit == "days" else "hour"
    else:
        unit_label = "days" if unit == "days" else "hours"

    next_run = schedule.get("next_run_at")
    if next_run:
        return f"Every {n} {unit_label} (next: {next_run})"
    return f"Every {n} {unit_label}"


@dataclass
class ScheduleConfig:
    enabled: bool = False
    every_n: int = 24
    unit: str = "hours"  # "hours" or "days"
    next_run_at: Optional[str] = None
    updated_at: Optional[str] = None

    @classmethod
    def from_meta(cls, meta: Dict[str, Any]) -> "ScheduleConfig":
        raw = (meta or {}).get("schedule")
        if not isinstance(raw, dict):
            return cls()
        enabled = bool(raw.get("enabled", False))
        every_n = int(raw.get("every_n") or 24)
        unit = (raw.get("unit") or "hours").lower().strip()
        if unit not in ("hours", "days"):
            unit = "hours"

        return cls(
            enabled=enabled,
            every_n=max(1, every_n),
            unit=unit,
            next_run_at=raw.get("next_run_at"),
            updated_at=raw.get("updated_at"),
        )

    def to_meta_dict(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "every_n": int(max(1, self.every_n)),
            "unit": (self.unit or "hours").lower().strip(),
            "next_run_at": self.next_run_at,
            "updated_at": self.updated_at,
        }


class Scheduler:
    """
    Core scheduler engine.

    This class does NOT depend on Qt.
    You call poll() periodically (e.g., from a QTimer in the GUI).

    Required meta_mgr methods:
      - get_profiles() -> list[dict] with {"profile_name": str, "meta": dict}
      - load_profile(profile_name) -> dict
      - save_profile(profile_name, meta_dict) -> None
    """

    def __init__(
        self,
        meta_mgr,
        *,
        max_triggers_per_poll: int = 3,
        grace_seconds: int = 10,
    ):
        self.meta_mgr = meta_mgr
        self.max_triggers_per_poll = max(1, int(max_triggers_per_poll))
        self.grace_seconds = max(0, int(grace_seconds))

    def poll(
        self,
        *,
        enqueue_cb: Callable[[str, str], None],
        log_cb: Optional[Callable[[str], None]] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Scan schedules and enqueue due profiles.

        enqueue_cb(profile_url, profile_name) should queue an update.
        We pass both url and profile_name so GUI can show queued/updating states.

        Returns a report dict.
        """
        now = (now or now_local_dt()).replace(microsecond=0)

        try:
            profiles = self.meta_mgr.get_profiles() or []
        except Exception as e:
            self._log(log_cb, f"[sched] ERROR: get_profiles failed: {e!r}")
            return {"ok": False, "error": repr(e), "triggered": [], "checked": 0}

        due = self._find_due_profiles(profiles, now=now, log_cb=log_cb)

        triggered: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []

        for item in due[: self.max_triggers_per_poll]:
            profile_name = item["profile_name"]
            meta = item["meta"]

            url = self._get_primary_url(meta)
            if not url:
                skipped.append({"profile_name": profile_name, "reason": "no source_urls"})
                self._log(log_cb, f"[sched] skip '{profile_name}': no source_urls")
                # still advance next_run_at? arguably no; user should fix URLs.
                continue

            # Advance schedule BEFORE enqueue to avoid repeated triggers if UI freezes
            try:
                self._advance_next_run(profile_name, meta, now=now, log_cb=log_cb)
            except Exception as e:
                skipped.append({"profile_name": profile_name, "reason": f"advance failed: {e!r}"})
                self._log(log_cb, f"[sched] ERROR: advance schedule failed for '{profile_name}': {e!r}")
                continue

            try:
                enqueue_cb(url, profile_name)
                triggered.append(
                    {"profile_name": profile_name, "url": url, "previous_next_run_at": item.get("next_run_at")}
                )
                self._log(log_cb, f"[sched] queued update: profile='{profile_name}' url='{url}'")
            except Exception as e:
                skipped.append({"profile_name": profile_name, "reason": f"enqueue failed: {e!r}"})
                self._log(log_cb, f"[sched] ERROR: enqueue failed for '{profile_name}': {e!r}")

        report = {
            "ok": True,
            "checked": len(profiles),
            "due": len(due),
            "triggered": triggered,
            "skipped": skipped,
            "now": dt_to_iso(now),
        }
        return report

    # -------------------------
    # internals
    # -------------------------

    def _find_due_profiles(
        self,
        profiles: List[Dict[str, Any]],
        *,
        now: datetime,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Return list of due profiles (dicts with profile_name, meta, next_run_at),
        sorted by earliest next_run_at first.
        """
        due: List[Dict[str, Any]] = []

        for p in profiles:
            profile_name = (p or {}).get("profile_name") or ""
            meta = (p or {}).get("meta") or {}

            if not profile_name:
                continue

            cfg = ScheduleConfig.from_meta(meta)
            if not cfg.enabled:
                continue

            # If next_run_at missing, compute an initial one from now.
            next_dt = iso_to_dt(cfg.next_run_at) if cfg.next_run_at else None
            if next_dt is None:
                # lazily initialize schedule on first poll
                next_dt = compute_next_run_at(now, cfg.every_n, cfg.unit)
                cfg.next_run_at = dt_to_iso(next_dt)
                cfg.updated_at = dt_to_iso(now)
                try:
                    meta2 = dict(meta)
                    meta2["schedule"] = cfg.to_meta_dict()
                    self.meta_mgr.save_profile(profile_name, meta2)
                    self._log(log_cb, f"[sched] initialized next_run_at for '{profile_name}' -> {cfg.next_run_at}")
                except Exception as e:
                    self._log(log_cb, f"[sched] ERROR: failed initializing schedule for '{profile_name}': {e!r}")
                    continue

            # due if now >= next_run_at - grace
            if next_dt <= (now + timedelta(seconds=self.grace_seconds)):
                due.append({"profile_name": profile_name, "meta": meta, "next_run_at": cfg.next_run_at})

        # stable ordering: earliest next_run_at first
        def _key(x):
            dt = iso_to_dt(x.get("next_run_at") or "") or datetime.max
            return dt

        due.sort(key=_key)
        return due

    def _advance_next_run(
        self,
        profile_name: str,
        meta: Dict[str, Any],
        *,
        now: datetime,
        log_cb: Optional[Callable[[str], None]] = None,
    ):
        """
        Advance next_run_at to the next interval from NOW (rounded up),
        and persist into metadata.
        """
        cfg = ScheduleConfig.from_meta(meta)
        if not cfg.enabled:
            return

        next_dt = compute_next_run_at(now, cfg.every_n, cfg.unit)
        cfg.next_run_at = dt_to_iso(next_dt)
        cfg.updated_at = dt_to_iso(now)

        meta2 = dict(meta)
        meta2["schedule"] = cfg.to_meta_dict()
        self.meta_mgr.save_profile(profile_name, meta2)

        self._log(log_cb, f"[sched] advanced next_run_at: '{profile_name}' -> {cfg.next_run_at}")

    def _get_primary_url(self, meta: Dict[str, Any]) -> str:
        urls = (meta or {}).get("source_urls") or []
        if isinstance(urls, list) and urls:
            u = urls[0]
            return (u or "").strip()
        return ""

    def _log(self, log_cb: Optional[Callable[[str], None]], msg: str):
        if log_cb:
            try:
                log_cb(msg)
            except Exception:
                pass
