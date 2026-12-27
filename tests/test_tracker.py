"""Tests for session tracking and statistics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from treadmill_dashboard.store import SessionStore
from treadmill_dashboard.tracker import SessionTracker, summarize


def snap(status: str = "idle", **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "status": status,
        "speed": "0.0",
        "distance": "unknown",
        "elapsed": "0",
        "steps": "unknown",
        "steps_source": None,
        "calories": "unknown",
        "target_speed": "unknown",
        "goal": "8000",
    }
    base.update(overrides)
    return base


def test_session_is_recorded_with_estimated_steps() -> None:
    store = SessionStore(":memory:")
    tracker = SessionTracker(store, stride_length_m=0.70)
    t0 = datetime(2026, 1, 10, 10, 0, tzinfo=UTC)
    tracker.process(snap("idle", distance="unknown"), now=t0)
    tracker.process(
        snap("running", speed="2.0", distance="0", elapsed="0", steps="0", calories="0"),
        now=t0 + timedelta(seconds=1),
    )
    tracker.process(
        snap("running", speed="2.0", distance="10", elapsed="10", steps="0", calories="0"),
        now=t0 + timedelta(seconds=11),
    )
    tracker.process(
        snap("stopped", speed="0.0", distance="10", elapsed="21", steps="0", calories="0"),
        now=t0 + timedelta(seconds=21),
    )
    sessions = store.list_sessions()
    assert len(sessions) == 1
    session = sessions[0]
    assert session["duration_s"] == 21.0
    assert session["distance_m"] == 10.0
    assert session["steps_estimated"] is True
    assert session["steps"] == round(10.0 / 0.70)
    assert session["max_speed_kmh"] == 2.0
    assert session["avg_speed_kmh"] == round(10.0 / 21.0 * 3.6, 1)
    assert session["started_at"] == "2026-01-10T10:00:01+00:00"
    assert session["ended_at"] == "2026-01-10T10:00:21+00:00"


def test_treadmill_steps_take_precedence() -> None:
    store = SessionStore(":memory:")
    tracker = SessionTracker(store)
    t0 = datetime(2026, 1, 10, 11, 0, tzinfo=UTC)
    tracker.process(
        snap(
            "running", speed="2.0", distance="0", elapsed="0", steps="0", steps_source="treadmill"
        ),
        now=t0,
    )
    tracker.process(
        snap(
            "running",
            speed="2.0",
            distance="10",
            elapsed="10",
            steps="25",
            steps_source="treadmill",
        ),
        now=t0 + timedelta(seconds=10),
    )
    tracker.process(
        snap("idle", distance="10", elapsed="20", steps="40", steps_source="treadmill"),
        now=t0 + timedelta(seconds=20),
    )
    session = store.list_sessions()[0]
    assert session["steps"] == 40
    assert session["steps_estimated"] is False


def test_short_blip_is_not_recorded() -> None:
    store = SessionStore(":memory:")
    tracker = SessionTracker(store)
    t0 = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
    tracker.process(snap("running", speed="0.0"), now=t0)
    tracker.process(snap("idle"), now=t0 + timedelta(milliseconds=200))
    assert store.list_sessions() == []


def test_live_reports_active_session() -> None:
    store = SessionStore(":memory:")
    tracker = SessionTracker(store)
    t0 = datetime.now(UTC) - timedelta(seconds=5)
    tracker.process(snap("running", speed="2.0", distance="0", elapsed="0"), now=t0)
    live = tracker.live()
    assert live["online"] is True
    assert live["state"]["status"] == "running"
    assert live["active_session"] is not None
    assert live["active_session"]["started_at"].startswith(t0.date().isoformat())


def test_summarize_periods_streak_and_gamification() -> None:
    store = SessionStore(":memory:")
    now = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)

    def add(days_ago: int, steps: int, distance: float, duration: float, calories: int) -> None:
        start = now.replace(hour=8) - timedelta(days=days_ago)
        store.add_session(
            {
                "started_at": start.isoformat(),
                "ended_at": (start + timedelta(seconds=duration)).isoformat(),
                "duration_s": duration,
                "distance_m": distance,
                "steps": steps,
                "calories": calories,
                "max_speed_kmh": 3.0,
                "avg_speed_kmh": 2.5,
                "steps_estimated": True,
            }
        )

    add(0, 9000, 2000, 600, 100)
    add(1, 8000, 1500, 500, 90)
    add(2, 4000, 800, 300, 50)
    add(10, 10000, 5000, 1800, 300)

    day = summarize(store.list_sessions(), period="day", now=now, goal_steps=8000, camino_km=770.0)
    assert day["totals"]["steps"] == 9000
    assert day["totals"]["distance_m"] == 2000.0
    assert day["totals"]["sessions"] == 1
    assert len(day["daily"]) == 7
    assert day["daily"][-1]["steps"] == 9000
    assert day["streak_days"] == 2
    assert day["all_time"]["sessions"] == 4
    assert day["all_time"]["steps"] == 31000
    assert day["camino"]["km"] == 9.3
    unlocked = {a["key"]: a["unlocked"] for a in day["achievements"]}
    assert unlocked == {
        "first_km": True,
        "ten_k_day": True,
        "streak_7": False,
        "ten_sessions": False,
    }
    assert day["level"]["name"] == "Marchoso"

    week = summarize(store.list_sessions(), period="week", now=now, goal_steps=8000)
    assert week["totals"]["steps"] == 21000
    assert week["totals"]["sessions"] == 3

    total = summarize(store.list_sessions(), period="total", now=now, goal_steps=8000)
    assert total["totals"]["sessions"] == 4

    with pytest.raises(ValueError):
        summarize([], period="decade", now=now)
