"""Entry point for the treadmill dashboard."""

from __future__ import annotations

import logging
import os
import signal
import sys

from .config import Settings
from .ha import HomeAssistantClient
from .server import DashboardApp, DashboardServer
from .store import SessionStore
from .tracker import SessionTracker

_LOGGER = logging.getLogger("treadmill_dashboard")


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = Settings.from_env()
    except ValueError as err:
        print(f"Configuration error: {err}", file=sys.stderr)
        return 2
    if not settings.ha_token:
        print("HA_TOKEN is required", file=sys.stderr)
        return 2

    ha = HomeAssistantClient(settings.ha_url, settings.ha_token)
    store = SessionStore(settings.db_path)
    tracker = SessionTracker(
        store,
        stride_length_m=settings.stride_length_m,
        poll_interval_s=settings.poll_interval_s,
        default_goal_steps=settings.default_goal_steps,
        camino_km=settings.camino_km,
    )
    tracker.start(lambda: ha.get_snapshot(settings.entities))
    app = DashboardApp(settings, ha, store, tracker)
    server = DashboardServer((settings.host, settings.port), app)
    _LOGGER.info("dashboard listening on http://%s:%s", settings.host, settings.port)

    def _shutdown(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        tracker.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
