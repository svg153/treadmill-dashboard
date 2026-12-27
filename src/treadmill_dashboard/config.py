"""Environment-driven configuration."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


def _entity(value: str, name: str) -> str:
    value = value.strip()
    if not ENTITY_RE.match(value):
        raise ValueError(f"{name} is not a valid Home Assistant entity id: {value!r}")
    return value


@dataclass(frozen=True)
class Settings:
    """Dashboard settings (all overridable through environment variables)."""

    ha_url: str = "http://localhost:8123"
    ha_token: str = ""
    host: str = "127.0.0.1"
    port: int = 8766
    db_path: str = "treadmill.db"
    poll_interval_s: float = 1.0
    stride_length_m: float = 0.70
    default_goal_steps: int = 8000
    camino_km: float = 770.0
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")
    entities: dict[str, str] = field(
        default_factory=lambda: {
            "status": "sensor.toputuretp6_status",
            "speed": "sensor.toputuretp6_speed",
            "distance": "sensor.toputuretp6_distance",
            "elapsed": "sensor.toputuretp6_elapsed_time",
            "steps": "sensor.toputuretp6_steps",
            "calories": "sensor.toputuretp6_calories",
            "target_speed": "number.toputuretp6_target_speed",
            "goal": "input_number.cinta_objetivo_pasos",
        }
    )
    buttons: dict[str, str] = field(
        default_factory=lambda: {
            "start": "button.toputuretp6_start",
            "pause": "button.toputuretp6_pause",
            "stop": "button.toputuretp6_stop",
        }
    )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        entities = {
            "status": _entity(
                env.get("ENTITY_STATUS", "sensor.toputuretp6_status"), "ENTITY_STATUS"
            ),
            "speed": _entity(env.get("ENTITY_SPEED", "sensor.toputuretp6_speed"), "ENTITY_SPEED"),
            "distance": _entity(
                env.get("ENTITY_DISTANCE", "sensor.toputuretp6_distance"), "ENTITY_DISTANCE"
            ),
            "elapsed": _entity(
                env.get("ENTITY_ELAPSED", "sensor.toputuretp6_elapsed_time"), "ENTITY_ELAPSED"
            ),
            "steps": _entity(env.get("ENTITY_STEPS", "sensor.toputuretp6_steps"), "ENTITY_STEPS"),
            "calories": _entity(
                env.get("ENTITY_CALORIES", "sensor.toputuretp6_calories"), "ENTITY_CALORIES"
            ),
            "target_speed": _entity(
                env.get("ENTITY_TARGET_SPEED", "number.toputuretp6_target_speed"),
                "ENTITY_TARGET_SPEED",
            ),
            "goal": _entity(
                env.get("ENTITY_GOAL", "input_number.cinta_objetivo_pasos"), "ENTITY_GOAL"
            ),
        }
        buttons = {
            "start": _entity(env.get("BUTTON_START", "button.toputuretp6_start"), "BUTTON_START"),
            "pause": _entity(env.get("BUTTON_PAUSE", "button.toputuretp6_pause"), "BUTTON_PAUSE"),
            "stop": _entity(env.get("BUTTON_STOP", "button.toputuretp6_stop"), "BUTTON_STOP"),
        }
        return cls(
            ha_url=env.get("HA_URL", "http://localhost:8123").rstrip("/"),
            ha_token=env.get("HA_TOKEN", ""),
            host=env.get("HOST", "127.0.0.1"),
            port=int(env.get("PORT", "8766")),
            db_path=env.get("DB_PATH", "treadmill.db"),
            poll_interval_s=float(env.get("POLL_INTERVAL_S", "1.0")),
            stride_length_m=float(env.get("STRIDE_LENGTH_M", "0.70")),
            default_goal_steps=int(env.get("GOAL_STEPS", "8000")),
            camino_km=float(env.get("CAMINO_KM", "770.0")),
            allowed_hosts=tuple(
                host.strip().lower().strip("[]")
                for host in env.get("ALLOWED_HOSTS", "127.0.0.1,localhost,::1").split(",")
                if host.strip()
            ),
            entities=entities,
            buttons=buttons,
        )
