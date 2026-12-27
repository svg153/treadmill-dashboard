"""Minimal Home Assistant REST client (stdlib only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class HomeAssistantError(RuntimeError):
    """Home Assistant request failed."""


def state_attr_expr(entity_id: str) -> str:
    return f"state_attr('{entity_id}', 'source')"


class HomeAssistantClient:
    """Read state via a single template call and call services."""

    def __init__(self, base_url: str, token: str, timeout: float = 8.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace")[:300]
            raise HomeAssistantError(f"Home Assistant HTTP {err.code}: {detail}") from err
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            raise HomeAssistantError(f"Home Assistant unreachable: {err}") from err
        if not body:
            return None
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return body

    def get_snapshot(self, entities: dict[str, str]) -> dict[str, Any]:
        """Fetch the configured entities in one template request."""
        mapping = {
            key: f"states('{entity_id}')"
            for key, entity_id in entities.items()
            if key != "steps_source"
        }
        if "steps" in entities:
            mapping["steps_source"] = state_attr_expr(entities["steps"])
        pairs = ", ".join(f'"{key}": {expr}' for key, expr in mapping.items())
        template = "{{ {" + pairs + "} | to_json }}"
        rendered = self._request("POST", "/api/template", {"template": template})
        if isinstance(rendered, str):
            try:
                rendered = json.loads(rendered)
            except json.JSONDecodeError as err:
                raise HomeAssistantError("Unexpected template response") from err
        if not isinstance(rendered, dict):
            raise HomeAssistantError("Unexpected template response type")
        return rendered

    def call_service(self, domain: str, service: str, data: dict[str, Any]) -> Any:
        return self._request("POST", f"/api/services/{domain}/{service}", data)
