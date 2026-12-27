"""Session tracking and statistics/gamification computations."""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .store import SessionStore

_LOGGER = logging.getLogger(__name__)

VALID_PERIODS = ("day", "week", "month", "year", "total")
LEVELS: tuple[tuple[int, str], ...] = (
    (0, "Sedentario"),
    (500, "Paseante"),
    (1500, "Caminante"),
    (3500, "Marchoso"),
    (7000, "Incansable"),
    (12000, "Leyenda"),
)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text in ("", "unknown", "unavailable", "None", "none"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _to_int(value: Any) -> int | None:
    number = _to_float(value)
    return int(round(number)) if number is not None else None


def _ensure_aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds")


def normalize_snapshot(raw: dict[str, Any], default_goal_steps: int) -> dict[str, Any]:
    """Convert raw HA entity strings into a typed snapshot."""
    status = str(raw.get("status", "unknown")).strip().lower()
    if status in ("", "none"):
        status = "unknown"
    goal = _to_int(raw.get("goal"))
    if goal is None or goal <= 0:
        goal = default_goal_steps
    return {
        "status": status,
        "speed_kmh": _to_float(raw.get("speed")),
        "distance_m": _to_float(raw.get("distance")),
        "elapsed_s": _to_float(raw.get("elapsed")),
        "steps": _to_int(raw.get("steps")),
        "steps_source": raw.get("steps_source") or None,
        "calories": _to_int(raw.get("calories")),
        "target_speed_kmh": _to_float(raw.get("target_speed")),
        "goal_steps": goal,
    }


class SessionTracker:
    """Background poller + session state machine."""

    def __init__(
        self,
        store: SessionStore,
        *,
        stride_length_m: float = 0.70,
        poll_interval_s: float = 1.0,
        default_goal_steps: int = 8000,
        camino_km: float = 770.0,
    ) -> None:
        self.store = store
        self.stride_length_m = stride_length_m
        self.poll_interval_s = poll_interval_s
        self.default_goal_steps = default_goal_steps
        self.camino_km = camino_km
        self._lock = threading.Lock()
        self._snapshot: dict[str, Any] = normalize_snapshot({}, default_goal_steps)
        self._active: dict[str, Any] | None = None
        self._online = False
        self._last_error: str | None = None
        self._last_poll: datetime | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- Background polling --------------------------------------------------

    def start(self, fetcher: Callable[[], dict[str, Any]]) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(fetcher,), name="treadmill-poller", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self, fetcher: Callable[[], dict[str, Any]]) -> None:
        while not self._stop.is_set():
            try:
                raw = fetcher()
                self.process(raw)
            except Exception as err:  # keep polling regardless of HA hiccups
                _LOGGER.warning("Home Assistant poll failed: %s", err)
                with self._lock:
                    self._online = False
                    self._last_error = "upstream_error"
            if self._stop.wait(self.poll_interval_s):
                break

    # --- State machine -------------------------------------------------------

    def process(self, raw: dict[str, Any], now: datetime | None = None) -> None:
        """Process one HA snapshot."""
        moment = _ensure_aware(now)
        snapshot = normalize_snapshot(raw, self.default_goal_steps)
        with self._lock:
            self._snapshot = snapshot
            self._online = True
            self._last_error = None
            self._last_poll = moment
            if snapshot["status"] == "running":
                if self._active is None:
                    self._active = self._new_active(snapshot, moment)
                else:
                    self._update_metrics(self._active, snapshot, moment)
            elif self._active is not None:
                self._finalize(snapshot, moment)

    def _new_active(self, snapshot: dict[str, Any], moment: datetime) -> dict[str, Any]:
        return {
            "start_time": moment,
            "last_time": moment,
            "last_distance_m": snapshot["distance_m"],
            "last_elapsed_s": snapshot["elapsed_s"],
            "last_steps": snapshot["steps"],
            "last_calories": snapshot["calories"],
            "distance_sensor_m": 0.0,
            "integrated_m": 0.0,
            "elapsed_sensor_s": 0.0,
            "steps_sensor": 0,
            "calories_delta": 0,
            "max_speed_kmh": snapshot["speed_kmh"] or 0.0,
            "steps_source": snapshot["steps_source"],
        }

    @staticmethod
    def _delta(active: dict[str, Any], key: str, current: float | int | None) -> float:
        if current is None:
            return 0.0
        last = active[key]
        active[key] = current
        if last is None:
            return 0.0
        if current >= last:
            return float(current - last)
        return float(current)  # device counter reset to zero

    def _update_metrics(
        self, active: dict[str, Any], snapshot: dict[str, Any], moment: datetime
    ) -> None:
        dt = max(0.0, (moment - active["last_time"]).total_seconds())
        active["last_time"] = moment
        speed = max(0.0, snapshot["speed_kmh"] or 0.0)
        active["integrated_m"] += speed * 1000 / 3600 * dt
        active["max_speed_kmh"] = max(active["max_speed_kmh"], speed)
        active["distance_sensor_m"] += self._delta(
            active, "last_distance_m", snapshot["distance_m"]
        )
        active["elapsed_sensor_s"] += self._delta(active, "last_elapsed_s", snapshot["elapsed_s"])
        active["steps_sensor"] += int(self._delta(active, "last_steps", snapshot["steps"]))
        active["calories_delta"] += int(self._delta(active, "last_calories", snapshot["calories"]))
        if snapshot["steps_source"]:
            active["steps_source"] = snapshot["steps_source"]

    def _finalize(self, snapshot: dict[str, Any], moment: datetime) -> None:
        active = self._active
        self._active = None
        assert active is not None
        self._update_metrics(active, snapshot, moment)
        duration = max(0.0, (moment - active["start_time"]).total_seconds())
        duration = max(duration, active["elapsed_sensor_s"])
        distance_m = max(active["distance_sensor_m"], active["integrated_m"])
        if duration < 1.0 and distance_m < 1.0:
            return
        steps_source = active["steps_source"]
        if active["steps_sensor"] > 0:
            steps = active["steps_sensor"]
            estimated = steps_source != "treadmill"
        else:
            steps = round(distance_m / self.stride_length_m) if self.stride_length_m > 0 else 0
            estimated = True
        avg_speed = (distance_m / duration * 3.6) if duration > 0 else 0.0
        session = {
            "started_at": _iso(active["start_time"]),
            "ended_at": _iso(moment),
            "duration_s": round(duration, 1),
            "distance_m": round(distance_m, 1),
            "steps": steps,
            "calories": active["calories_delta"],
            "max_speed_kmh": round(active["max_speed_kmh"], 1),
            "avg_speed_kmh": round(avg_speed, 1),
            "steps_estimated": estimated,
        }
        self.store.add_session(session)

    # --- Live state ----------------------------------------------------------

    def _active_summary(self) -> dict[str, Any] | None:
        active = self._active
        if active is None:
            return None
        now = datetime.now(UTC)
        duration = max(0.0, (now - active["start_time"]).total_seconds())
        distance_m = max(active["distance_sensor_m"], active["integrated_m"])
        steps = active["steps_sensor"]
        if steps <= 0:
            steps = round(distance_m / self.stride_length_m) if self.stride_length_m > 0 else 0
        return {
            "started_at": _iso(active["start_time"]),
            "duration_s": round(duration, 1),
            "distance_m": round(distance_m, 1),
            "steps": steps,
            "max_speed_kmh": round(active["max_speed_kmh"], 1),
        }

    def live(self) -> dict[str, Any]:
        with self._lock:
            return {
                "online": self._online,
                "state": dict(self._snapshot),
                "active_session": self._active_summary(),
                "last_poll": _iso(self._last_poll) if self._last_poll else None,
                "last_error": self._last_error,
            }

    # --- Summary / gamification ---------------------------------------------

    def summary(self, period: str = "day", now: datetime | None = None) -> dict[str, Any]:
        if period not in VALID_PERIODS:
            raise ValueError(f"invalid period: {period}")
        with self._lock:
            goal = self._snapshot["goal_steps"]
        sessions = self.store.list_sessions()
        return summarize(
            sessions,
            period=period,
            now=now,
            goal_steps=goal,
            camino_km=self.camino_km,
        )


def _period_start(period: str, today: date) -> date | None:
    if period == "day":
        return today
    if period == "week":
        return today - timedelta(days=6)
    if period == "month":
        return today - timedelta(days=29)
    if period == "year":
        return today - timedelta(days=364)
    return None


def summarize(
    sessions: list[dict[str, Any]],
    *,
    period: str,
    now: datetime | None = None,
    goal_steps: int = 8000,
    camino_km: float = 770.0,
) -> dict[str, Any]:
    """Aggregate sessions and compute streak, level, Camino and achievements."""
    if period not in VALID_PERIODS:
        raise ValueError(f"invalid period: {period}")
    local_now = now if now is not None else datetime.now().astimezone()
    if local_now.tzinfo is None:
        local_now = local_now.astimezone()
    tz = local_now.tzinfo
    today = local_now.date()
    start_date = _period_start(period, today)

    totals = {"distance_m": 0.0, "duration_s": 0.0, "steps": 0, "calories": 0, "sessions": 0}
    daily: dict[date, dict[str, float]] = defaultdict(
        lambda: {"distance_m": 0.0, "duration_s": 0.0, "steps": 0.0, "sessions": 0.0}
    )
    for session in sessions:
        started = _parse_iso(session["started_at"]).astimezone(tz)
        day = started.date()
        bucket = daily[day]
        bucket["distance_m"] += float(session["distance_m"])
        bucket["duration_s"] += float(session["duration_s"])
        bucket["steps"] += float(session["steps"])
        bucket["sessions"] += 1
        if start_date is None or day >= start_date:
            totals["distance_m"] += float(session["distance_m"])
            totals["duration_s"] += float(session["duration_s"])
            totals["steps"] += int(session["steps"])
            totals["calories"] += int(session["calories"])
            totals["sessions"] += 1

    series = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        bucket = daily.get(
            day, {"distance_m": 0.0, "duration_s": 0.0, "steps": 0.0, "sessions": 0.0}
        )
        series.append(
            {
                "date": day.isoformat(),
                "distance_m": round(bucket["distance_m"], 1),
                "duration_s": round(bucket["duration_s"], 1),
                "steps": int(bucket["steps"]),
                "sessions": int(bucket["sessions"]),
            }
        )

    met_days = {day for day, bucket in daily.items() if bucket["steps"] >= goal_steps}
    streak = 0
    cursor = today
    if cursor not in met_days:
        cursor -= timedelta(days=1)
    while cursor in met_days:
        streak += 1
        cursor -= timedelta(days=1)

    total_sessions = list(sessions)
    all_distance_m = sum(float(s["distance_m"]) for s in total_sessions)
    all_steps = sum(int(s["steps"]) for s in total_sessions)
    xp = all_steps // 10 + 150 * len(met_days)
    level_index = 0
    for index, (threshold, _name) in enumerate(LEVELS):
        if xp >= threshold:
            level_index = index
    level_name = LEVELS[level_index][1]
    next_xp = LEVELS[level_index + 1][0] if level_index + 1 < len(LEVELS) else None
    level_base = LEVELS[level_index][0]
    level_progress = 100.0 if next_xp is None else (xp - level_base) / (next_xp - level_base) * 100

    km = all_distance_m / 1000
    camino_percent = min(100.0, km / camino_km * 100) if camino_km > 0 else 0.0

    achievements = [
        {"key": "first_km", "unlocked": all_distance_m >= 1000},
        {"key": "ten_k_day", "unlocked": any(b["steps"] >= 10000 for b in daily.values())},
        {"key": "streak_7", "unlocked": streak >= 7},
        {"key": "ten_sessions", "unlocked": len(total_sessions) >= 10},
    ]

    return {
        "period": period,
        "goal_steps": goal_steps,
        "totals": {
            "distance_m": round(totals["distance_m"], 1),
            "duration_s": round(totals["duration_s"], 1),
            "steps": totals["steps"],
            "calories": totals["calories"],
            "sessions": totals["sessions"],
        },
        "daily": series,
        "streak_days": streak,
        "camino": {
            "km": round(km, 2),
            "target_km": camino_km,
            "percent": round(camino_percent, 1),
            "remaining_km": round(max(0.0, camino_km - km), 2),
        },
        "level": {
            "name": level_name,
            "xp": xp,
            "next_xp": next_xp,
            "progress_percent": round(level_progress, 1),
        },
        "achievements": achievements,
        "all_time": {
            "distance_m": round(all_distance_m, 1),
            "steps": all_steps,
            "sessions": len(total_sessions),
        },
        "generated_at": _iso(local_now.astimezone(UTC)),
    }
