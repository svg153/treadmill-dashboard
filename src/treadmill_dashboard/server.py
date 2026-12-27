"""HTTP server: static UI, live state, stats, sessions and guarded controls."""

from __future__ import annotations

import csv
import io
import json
import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .config import Settings
from .ha import HomeAssistantClient, HomeAssistantError
from .store import SessionStore
from .tracker import VALID_PERIODS, SessionTracker

_LOGGER = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "SAMEORIGIN",
}
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'"
)
MAX_BODY = 4096


def normalize_host(value: str) -> str:
    """Return a lower-case hostname from a Host header (strip port and brackets)."""
    host = value.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end != -1 else host
    if ":" in host:
        return host.rsplit(":", 1)[0]
    return host


class DashboardApp:
    """Application state shared by request handlers."""

    def __init__(
        self,
        settings: Settings,
        ha: HomeAssistantClient,
        store: SessionStore,
        tracker: SessionTracker,
    ) -> None:
        self.settings = settings
        self.ha = ha
        self.store = store
        self.tracker = tracker

    def live(self) -> dict[str, Any]:
        payload = self.tracker.live()
        payload["goal_steps"] = self.tracker.live()["state"]["goal_steps"]
        return payload

    def control(self, action: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if action not in self.settings.buttons:
            return HTTPStatus.BAD_REQUEST, {"error": "invalid_action"}
        live = self.tracker.live()
        state = live["state"]
        if action == "start":
            if body.get("confirm") is not True:
                return HTTPStatus.BAD_REQUEST, {"error": "confirmation_required"}
            if state["status"] == "safety_key":
                return HTTPStatus.CONFLICT, {"error": "safety_key_missing"}
            if not live["online"]:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"error": "treadmill_offline"}
        if action == "pause" and state["status"] != "running":
            return HTTPStatus.CONFLICT, {"error": "belt_not_running"}
        try:
            self.ha.call_service(
                "button",
                "press",
                {"entity_id": self.settings.buttons[action]},
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Home Assistant error: %s", err)
            return HTTPStatus.BAD_GATEWAY, {"error": "ha_error"}
        return HTTPStatus.OK, {"ok": True, "action": action}

    def set_speed(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if body.get("confirm") is not True:
            return HTTPStatus.BAD_REQUEST, {"error": "confirmation_required"}
        speed = body.get("speed")
        if isinstance(speed, bool) or not isinstance(speed, (int, float)):
            return HTTPStatus.BAD_REQUEST, {"error": "invalid_speed"}
        speed = round(float(speed), 1)
        if not 0.5 <= speed <= 12.0:
            return HTTPStatus.BAD_REQUEST, {"error": "speed_out_of_range"}
        state = self.tracker.live()["state"]
        if state["status"] != "running":
            return HTTPStatus.CONFLICT, {"error": "belt_not_running"}
        try:
            self.ha.call_service(
                "number",
                "set_value",
                {"entity_id": self.settings.entities["target_speed"], "value": speed},
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Home Assistant error: %s", err)
            return HTTPStatus.BAD_GATEWAY, {"error": "ha_error"}
        return HTTPStatus.OK, {"ok": True, "speed": speed}

    def set_goal(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        goal = body.get("goal")
        if isinstance(goal, bool) or not isinstance(goal, (int, float)):
            return HTTPStatus.BAD_REQUEST, {"error": "invalid_goal"}
        goal = int(goal)
        if not 1000 <= goal <= 30000:
            return HTTPStatus.BAD_REQUEST, {"error": "goal_out_of_range"}
        try:
            self.ha.call_service(
                "input_number",
                "set_value",
                {"entity_id": self.settings.entities["goal"], "value": goal},
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Home Assistant error: %s", err)
            return HTTPStatus.BAD_GATEWAY, {"error": "ha_error"}
        return HTTPStatus.OK, {"ok": True, "goal": goal}

    def export_csv(self) -> str:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "id",
                "started_at",
                "ended_at",
                "duration_s",
                "distance_m",
                "steps",
                "calories",
                "max_speed_kmh",
                "avg_speed_kmh",
                "steps_estimated",
            ]
        )
        for session in self.store.list_sessions():
            writer.writerow(
                [
                    session["id"],
                    session["started_at"],
                    session["ended_at"],
                    session["duration_s"],
                    session["distance_m"],
                    session["steps"],
                    session["calories"],
                    session["max_speed_kmh"],
                    session["avg_speed_kmh"],
                    int(session["steps_estimated"]),
                ]
            )
        return output.getvalue()


class DashboardServer(ThreadingHTTPServer):
    """Threaded HTTP server carrying the app instance."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], app: DashboardApp) -> None:
        self.app = app
        super().__init__(address, RequestHandler)


class RequestHandler(BaseHTTPRequestHandler):
    """Minimal request router."""

    server_version = "TreadmillDashboard/0.1"

    @property
    def app(self) -> DashboardApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        _LOGGER.debug("%s - %s", self.address_string(), format % args)

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(
            status,
            body,
            "application/json; charset=utf-8",
            {"Cache-Control": "no-store"},
        )

    def _host_allowed(self) -> bool:
        header = self.headers.get("Host")
        return bool(header) and normalize_host(header) in self.app.settings.allowed_hosts

    def _reject_foreign_host(self) -> bool:
        if self._host_allowed():
            return False
        self._send_json(HTTPStatus.FORBIDDEN, {"error": "invalid_host"})
        return True

    def _origin_matches_host(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if origin.strip().lower() == "null":
            return False
        try:
            origin_netloc = urlsplit(origin).netloc.lower()
        except ValueError:
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        return bool(origin_netloc) and origin_netloc == host

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0 or length > MAX_BODY:
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if self._reject_foreign_host():
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            return self._serve_static("index.html", csp=True)
        if path in ("/app.js", "/style.css"):
            return self._serve_static(path.lstrip("/"))
        if path == "/api/health":
            return self._send_json(HTTPStatus.OK, {"ok": True})
        if path == "/api/live":
            return self._send_json(HTTPStatus.OK, self.app.live())
        if path == "/api/summary":
            period = query.get("period", ["day"])[0]
            if period not in VALID_PERIODS:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_period"})
            return self._send_json(HTTPStatus.OK, self.app.tracker.summary(period))
        if path == "/api/sessions":
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_limit"})
            limit = max(1, min(limit, 500))
            return self._send_json(HTTPStatus.OK, {"sessions": self.app.store.list_sessions(limit)})
        if path == "/api/export.csv":
            body = self.app.export_csv().encode("utf-8")
            return self._send(
                HTTPStatus.OK,
                body,
                "text/csv; charset=utf-8",
                {
                    "Content-Disposition": 'attachment; filename="treadmill-sessions.csv"',
                    "Cache-Control": "no-store",
                },
            )
        return self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def _serve_static(self, filename: str, *, csp: bool = False) -> None:
        file_path = STATIC_DIR / filename
        if not file_path.is_file():
            return self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
        content_type = MIME_TYPES.get(file_path.suffix, "application/octet-stream")
        headers = {"Cache-Control": "no-cache"}
        if csp:
            headers["Content-Security-Policy"] = CSP
        self._send(HTTPStatus.OK, file_path.read_bytes(), content_type, headers)

    def do_POST(self) -> None:
        if self._reject_foreign_host():
            return
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            return self._send_json(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                {"error": "unsupported_media_type"},
            )
        if not self._origin_matches_host():
            return self._send_json(HTTPStatus.FORBIDDEN, {"error": "invalid_origin"})
        parsed = urlsplit(self.path)
        path = parsed.path
        body = self._read_json()
        if body is None:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json"})
        if path == "/api/control":
            action = str(body.get("action", ""))
            status, payload = self.app.control(action, body)
            return self._send_json(status, payload)
        if path == "/api/speed":
            status, payload = self.app.set_speed(body)
            return self._send_json(status, payload)
        if path == "/api/goal":
            status, payload = self.app.set_goal(body)
            return self._send_json(status, payload)
        return self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
