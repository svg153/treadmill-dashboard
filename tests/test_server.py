"""HTTP API tests for the dashboard server."""

from __future__ import annotations

import http.client
import json
import threading
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from treadmill_dashboard.config import Settings
from treadmill_dashboard.server import DashboardApp, DashboardServer
from treadmill_dashboard.store import SessionStore
from treadmill_dashboard.tracker import SessionTracker


class FakeHA:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def call_service(self, domain: str, service: str, data: dict[str, Any]) -> list[Any]:
        self.calls.append((domain, service, data))
        return []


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


def request(
    base: str, method: str, path: str, body: dict[str, Any] | None = None
) -> tuple[int, Any, dict[str, str]]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            raw = response.read().decode("utf-8")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = raw
            return response.status, payload, dict(response.headers)
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        return err.code, payload, dict(err.headers)


def make_server():
    settings = Settings(ha_token="test")
    fake_ha = FakeHA()
    store = SessionStore(":memory:")
    tracker = SessionTracker(store)
    app = DashboardApp(settings, fake_ha, store, tracker)  # type: ignore[arg-type]
    server = DashboardServer(("127.0.0.1", 0), app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return server, base, fake_ha, store, tracker


def teardown(server, store) -> None:
    server.shutdown()
    server.server_close()
    store.close()


def test_live_summary_and_static() -> None:
    server, base, _ha, store, tracker = make_server()
    try:
        tracker.process(snap("idle"))
        status, payload, _ = request(base, "GET", "/api/live")
        assert status == 200
        assert payload["online"] is True
        assert payload["state"]["status"] == "idle"
        assert payload["goal_steps"] == 8000

        status, payload, _ = request(base, "GET", "/api/summary?period=day")
        assert status == 200
        assert payload["totals"]["steps"] == 0

        status, payload, _ = request(base, "GET", "/api/summary?period=decade")
        assert status == 400
        assert payload["error"] == "invalid_period"

        status, body, headers = request(base, "GET", "/")
        assert status == 200
        assert "Cinta de correr" in body
        assert "Content-Security-Policy" in headers
        assert headers.get("X-Content-Type-Options") == "nosniff"

        status, payload, _ = request(base, "GET", "/api/does-not-exist")
        assert status == 404
    finally:
        teardown(server, store)


def test_control_guards_and_service_calls() -> None:
    server, base, ha, store, tracker = make_server()
    try:
        tracker.process(snap("idle"))
        status, payload, _ = request(base, "POST", "/api/control", {"action": "start"})
        assert status == 400
        assert payload["error"] == "confirmation_required"

        tracker.process(snap("safety_key"))
        status, payload, _ = request(
            base, "POST", "/api/control", {"action": "start", "confirm": True}
        )
        assert status == 409
        assert payload["error"] == "safety_key_missing"

        tracker.process(snap("idle"))
        status, payload, _ = request(
            base, "POST", "/api/control", {"action": "start", "confirm": True}
        )
        assert status == 200
        assert payload["ok"] is True
        assert ha.calls[-1] == (
            "button",
            "press",
            {"entity_id": "button.toputuretp6_start"},
        )

        status, payload, _ = request(base, "POST", "/api/control", {"action": "pause"})
        assert status == 409
        assert payload["error"] == "belt_not_running"

        status, payload, _ = request(base, "POST", "/api/control", {"action": "stop"})
        assert status == 200
        assert ha.calls[-1] == (
            "button",
            "press",
            {"entity_id": "button.toputuretp6_stop"},
        )

        tracker.process(snap("running", speed="2.0"))
        status, payload, _ = request(
            base,
            "POST",
            "/api/speed",
            {"speed": 2.5, "confirm": True},
        )
        assert status == 200
        assert ha.calls[-1] == (
            "number",
            "set_value",
            {"entity_id": "number.toputuretp6_target_speed", "value": 2.5},
        )
        status, payload, _ = request(base, "POST", "/api/speed", {"speed": 2.5})
        assert status == 400
        status, payload, _ = request(base, "POST", "/api/speed", {"speed": 99, "confirm": True})
        assert status == 400
        assert payload["error"] == "speed_out_of_range"

        status, payload, _ = request(base, "POST", "/api/goal", {"goal": 9000})
        assert status == 200
        assert ha.calls[-1] == (
            "input_number",
            "set_value",
            {"entity_id": "input_number.cinta_objetivo_pasos", "value": 9000},
        )
        status, payload, _ = request(base, "POST", "/api/goal", {"goal": 10})
        assert status == 400
    finally:
        teardown(server, store)


def raw_request(
    base: str, method: str, path: str, headers: dict[str, str], body: bytes = b""
) -> tuple[int, Any]:
    parsed = urlsplit(base)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for key, value in headers.items():
        conn.putheader(key, value)
    if body:
        conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    response = conn.getresponse()
    data = response.read().decode("utf-8")
    status = response.status
    conn.close()
    try:
        payload = json.loads(data)
    except json.JSONDecodeError:
        payload = data
    return status, payload


def test_host_origin_and_content_type_guards() -> None:
    server, base, _ha, store, tracker = make_server()
    try:
        tracker.process(snap("idle"))
        port = urlsplit(base).port
        status, payload = raw_request(base, "GET", "/api/health", {"Host": "evil.example"})
        assert status == 403
        assert payload["error"] == "invalid_host"

        status, _ = raw_request(base, "GET", "/api/health", {"Host": f"127.0.0.1:{port}"})
        assert status == 200

        body = json.dumps({"action": "stop"}).encode()
        status, payload = raw_request(
            base,
            "POST",
            "/api/control",
            {"Host": f"127.0.0.1:{port}", "Content-Type": "text/plain"},
            body,
        )
        assert status == 415
        assert payload["error"] == "unsupported_media_type"

        status, payload = raw_request(
            base,
            "POST",
            "/api/control",
            {
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "Origin": "http://evil.example",
            },
            body,
        )
        assert status == 403
        assert payload["error"] == "invalid_origin"

        status, payload = raw_request(
            base,
            "POST",
            "/api/control",
            {
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "Origin": base,
            },
            body,
        )
        assert status == 200
        assert payload["ok"] is True
    finally:
        teardown(server, store)


def test_sessions_and_csv_export() -> None:
    server, base, _ha, store, tracker = make_server()
    try:
        store.add_session(
            {
                "started_at": "2026-01-10T10:00:00+00:00",
                "ended_at": "2026-01-10T10:05:00+00:00",
                "duration_s": 300,
                "distance_m": 500,
                "steps": 700,
                "calories": 25,
                "max_speed_kmh": 3.0,
                "avg_speed_kmh": 2.4,
                "steps_estimated": True,
            }
        )
        status, payload, _ = request(base, "GET", "/api/sessions?limit=5")
        assert status == 200
        assert len(payload["sessions"]) == 1
        assert payload["sessions"][0]["steps"] == 700
        status, body, headers = request(base, "GET", "/api/export.csv")
        assert status == 200
        assert "text/csv" in headers["Content-Type"]
        assert "started_at" in body
        assert "2026-01-10T10:00:00+00:00" in body
    finally:
        teardown(server, store)
