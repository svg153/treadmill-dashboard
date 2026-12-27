"""Tests for the Home Assistant REST client using a stub HTTP server."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from treadmill_dashboard.ha import HomeAssistantClient, HomeAssistantError


class StubHA(BaseHTTPRequestHandler):
    calls: list[tuple[str, str, Any]] = []
    fail_auth = False

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).calls.append((self.path, self.headers.get("Authorization", ""), body))
        if type(self).fail_auth:
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"unauthorized")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if self.path == "/api/template":
            snapshot = {
                "status": "idle",
                "speed": "0.0",
                "distance": "unknown",
                "elapsed": "0",
                "steps": "unknown",
                "steps_source": None,
                "calories": "unknown",
                "target_speed": "unknown",
                "goal": "8000",
            }
            self.wfile.write(json.dumps(snapshot).encode())
        else:
            self.wfile.write(b"[]")


def run_stub():
    StubHA.calls = []
    StubHA.fail_auth = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), StubHA)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_get_snapshot_and_service_call() -> None:
    server, url = run_stub()
    try:
        client = HomeAssistantClient(url, "secret-token", timeout=3)
        entities = {
            "status": "sensor.test_status",
            "speed": "sensor.test_speed",
            "distance": "sensor.test_distance",
            "elapsed": "sensor.test_elapsed",
            "steps": "sensor.test_steps",
            "calories": "sensor.test_calories",
            "target_speed": "number.test_target",
            "goal": "input_number.test_goal",
        }
        snapshot = client.get_snapshot(entities)
        assert snapshot["status"] == "idle"
        assert snapshot["steps_source"] is None
        client.call_service("button", "press", {"entity_id": "button.test_start"})
        template_call, service_call = StubHA.calls
        assert template_call[0] == "/api/template"
        assert template_call[1] == "Bearer secret-token"
        template = template_call[2]["template"]
        assert "states('sensor.test_status')" in template
        assert "state_attr('sensor.test_steps', 'source')" in template
        assert service_call == (
            "/api/services/button/press",
            "Bearer secret-token",
            {"entity_id": "button.test_start"},
        )
    finally:
        server.shutdown()
        server.server_close()


def test_http_error_is_wrapped() -> None:
    server, url = run_stub()
    try:
        StubHA.fail_auth = True
        client = HomeAssistantClient(url, "bad", timeout=3)
        with pytest.raises(HomeAssistantError, match="401"):
            client.call_service("button", "press", {"entity_id": "button.test_start"})
    finally:
        server.shutdown()
        server.server_close()
