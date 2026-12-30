# treadmill-dashboard

Local web dashboard for a Home Assistant connected treadmill (tested with the
`ha-toputure-tp6` integration and a Toputure TP6). It reads live data from the
Home Assistant REST API, records sessions in SQLite, shows statistics and
gamification, and exposes guarded local controls.

Everything runs locally: the browser never receives the Home Assistant token.

## Features

- Live status, speed, target speed, active session progress.
- Controls: **Start**, **Pause**, **Stop** and target speed. Start and speed
  changes require an explicit browser confirmation; the server additionally
  checks `confirm: true`, the `safety_key` status and that the belt is running
  before changing speed.
- Automatic session recording in SQLite: duration, distance, steps, calories,
  max/avg speed, whether steps were estimated.
- Statistics for today, last 7 days, month, year and all time; 7-day bar chart.
- Daily step goal (read from Home Assistant `input_number`, editable from the
  UI), streak, XP/levels, virtual Camino de Santiago (770 km) and achievements.
- CSV export of sessions.

## Prior art and credits

The gamification concepts (daily step goal, streaks, levels/XP, achievements
and the virtual Camino de Santiago) are inspired by
[mutonby/walkpad](https://github.com/mutonby/walkpad) (MIT), which targets
KingSmith treadmills on macOS. This project is an independent implementation:
it reads from Home Assistant over REST instead of owning the Bluetooth
connection, stores sessions in SQLite, is treadmill-agnostic via configurable
entities, and adds guarded controls plus Host/Origin/Content-Type checks.
No code was copied from WalkPad.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env   # fill HA_URL and HA_TOKEN
treadmill-dashboard
```

Open <http://127.0.0.1:8766>. Create a Home Assistant long-lived access token
for the dashboard user; it only needs to read the treadmill states and call
`button.press`, `number.set_value` and `input_number.set_value`.

## Configuration (environment)

| Variable | Default | Description |
|---|---|---|
| `HA_URL` | `http://localhost:8123` | Home Assistant base URL |
| `HA_TOKEN` | *(required)* | Long-lived access token (never sent to the browser) |
| `HOST` | `127.0.0.1` | Listen address |
| `PORT` | `8766` | Listen port |
| `DB_PATH` | `treadmill.db` | SQLite file |
| `POLL_INTERVAL_S` | `1.0` | Poll interval |
| `STRIDE_LENGTH_M` | `0.70` | Stride used when estimating steps |
| `GOAL_STEPS` | `8000` | Fallback daily goal if the HA goal entity is unavailable |
| `CAMINO_KM` | `770.0` | Gamification route length |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost,::1` | Comma-separated Host allowlist (add your reverse-proxy hostname if used) |
| `ENTITY_STATUS` | `sensor.toputuretp6_status` | Treadmill status entity |
| `ENTITY_SPEED` | `sensor.toputuretp6_speed` | Speed entity |
| `ENTITY_DISTANCE` | `sensor.toputuretp6_distance` | Distance entity |
| `ENTITY_ELAPSED` | `sensor.toputuretp6_elapsed_time` | Elapsed time entity |
| `ENTITY_STEPS` | `sensor.toputuretp6_steps` | Steps entity |
| `ENTITY_CALORIES` | `sensor.toputuretp6_calories` | Calories entity |
| `ENTITY_TARGET_SPEED` | `number.toputuretp6_target_speed` | Target speed entity |
| `ENTITY_GOAL` | `input_number.cinta_objetivo_pasos` | Daily goal helper |
| `BUTTON_START` / `BUTTON_PAUSE` / `BUTTON_STOP` | `button.toputuretp6_*` | Control buttons |

## Docker

```bash
docker build -t treadmill-dashboard:0.1.0 .
docker run -d --name treadmill-dashboard --restart unless-stopped \
  -p 127.0.0.1:8766:8766 --env-file .env \
  -v treadmill-data:/data treadmill-dashboard:0.1.0
```

On Windows Docker Desktop use `HA_URL=http://host.docker.internal:8123` in
`.env`. See `compose.example.yaml`.

## HTTP API

| Method | Path | Description |
|---|---|---|
| GET | `/api/live` | Live state, active session, online flag |
| GET | `/api/summary?period=day\|week\|month\|year\|total` | Totals + gamification + 7-day series |
| GET | `/api/sessions?limit=50` | Completed sessions |
| GET | `/api/export.csv` | Sessions CSV |
| POST | `/api/control` | `{"action":"start\|pause\|stop","confirm":true}` |
| POST | `/api/speed` | `{"speed":2.5,"confirm":true}` (belt must be running) |
| POST | `/api/goal` | `{"goal":8000}` |

## Safety

- Starting the belt is never automated: the UI always asks for confirmation
  and the server rejects start without `confirm: true`, when the treadmill is
  in `safety_key` state, or when it is offline. Only a human should click it,
  with the safety key inserted and standing next to the machine.
- Stop and pause never require confirmation.
- The dashboard has no user authentication of its own. Bind it to localhost
  (default) or put it behind an authenticating reverse proxy; do not expose it
  to the Internet.
- Cross-site and DNS-rebinding guards are enforced: requests with a `Host`
  header outside `ALLOWED_HOSTS` are rejected, mutating endpoints require
  `Content-Type: application/json` (forces a CORS preflight, which is not
  answered), and any `Origin` header must match the request `Host`. Add your
  reverse-proxy hostname to `ALLOWED_HOSTS` when serving through Caddy/nginx.
  Home Assistant error details are logged server-side only, not returned to
  clients.

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest -q
```

## License

MIT — see [LICENSE](LICENSE).

[![CI](https://github.com/svg153/treadmill-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/svg153/treadmill-dashboard/actions/workflows/ci.yml)

## Architecture

```mermaid
flowchart LR
  T[Toputure TP6 treadmill] -->|FTMS/BLE| H[Home Assistant]
  H -->|API| D[treadmill-dashboard]
  D --> U[Browser UI: sessions, stats, safe controls]
```
