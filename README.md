# NOC Device Monitor

Monitors the network printers of a NOC: an SNMP collector (Celery) polls every printer, Django
stores the readings in PostgreSQL, sends email alerts, tracks consumables, service records and
stock, and serves a REST API, the Django admin and the dashboard.

## Architecture

```
 Browser ──HTTP──► Django (gunicorn, :8000) ◄──► PostgreSQL
                     │  /            dashboard (Backend/frontend/printer-dashboard.html)
                     │  /api/...     REST API (token or session auth)
                     │  /admin/      Django admin (printers, stock, service records)
                     ▼
                   Redis (broker + results)
                     ▲
 Celery Beat ──schedules──► Celery Worker ──SNMP v2c──► network printers
                                  │
                                  └─► email alerts (printer down, low toner, low stock)
```

The dashboard at `/` is a single static page, served byte for byte (not through Django's
template engine). Wiring it to the API is the next step: the page's data does not come from
this backend yet.

## What runs where

| Docker service  | What it does                                               | Port |
|-----------------|------------------------------------------------------------|------|
| `db`            | PostgreSQL 15                                              | 5432 |
| `redis`         | Celery broker and result backend                           | 6379 |
| `backend`       | `migrate`, then `gunicorn printer.wsgi:application`        | 8000 |
| `celery_worker` | SNMP discovery and polling (host network, to reach the LAN) | -   |
| `celery_beat`   | Schedules the tasks below                                  | -    |

Scheduled tasks (`Backend/printer/settings.py`):

| Task                        | When                         | Notes                                   |
|-----------------------------|------------------------------|-----------------------------------------|
| `devices.poll_active_printers` | every 30 s                | status, health, page count, alerts, trays; full supply walk at most every `SUPPLY_POLL_INTERVAL_SECONDS` |
| `devices.discover_printers` | daily at 02:00               | off when `DISCOVERY_ENABLED=false`      |

## Quick start (Docker)

```bash
cp .env.example .env          # then fill in real values
docker compose up -d --build
docker compose exec backend python manage.py createsuperuser
```

Then open:

- Dashboard: http://localhost:8000/
- Django admin: http://localhost:8000/admin/
- API root: http://localhost:8000/api/devices/

Migrations run automatically every time the `backend` container starts.

### After a `git pull` (Windows, Command Prompt)

```bat
docker compose up -d --build --remove-orphans
docker compose ps
```

`--remove-orphans` removes containers for services that no longer exist in
`docker-compose.yml`. Expect `db`, `redis`, `backend`, `celery_worker` and `celery_beat`.
`git pull` does not touch `.env`; compare it with `.env.example` and delete lines that are no
longer listed there.

## Configuration

All settings come from `.env` (see `.env.example`):

| Variable | Purpose |
|----------|---------|
| `SECRET_KEY`, `DEBUG` | Django basics |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL` | Database |
| `REDIS_URL`, `CELERY_BROKER_URL` | Redis |
| `SUBNET_PREFIX`, `DISCOVERY_RANGES`, `DISCOVERY_CONCURRENT_LIMIT`, `DISCOVERY_ENABLED` | Discovery scope and speed |
| `SNMP_COMMUNITY`, `SNMP_TIMEOUT`, `SNMP_RETRIES` | SNMP |
| `POLL_CONCURRENT_LIMIT`, `LOG_MIN_INTERVAL_SECONDS`, `SUPPLY_POLL_INTERVAL_SECONDS` | Polling load |
| `EMAIL_*`, `ALERT_FROM_EMAIL`, `ALERT_EMAIL_RECIPIENTS`, `ALERT_LOW_TONER_THRESHOLD` | Email alerts (Gmail SMTP with an app password) |

Alert recipients and threshold can also be changed at runtime via `/api/devices/settings/alert/`.

## REST API

Every endpoint needs authentication (`Authorization: Token <token>` or a session), except login
and register. See `docs/API.md` for fields and query parameters.

| Path | Purpose |
|------|---------|
| `/api/auth/login/`, `logout/`, `register/`, `me/`, `change-password/` | Authentication |
| `/api/auth/users/`, `users/create/`, `users/<id>/` | User management (admin role) |
| `/api/devices/printers/` | Printers; actions `discover/`, `poll/`, `sre-signals/`, `<id>/refresh/`, `<id>/test-page/`, `test-page-all/` |
| `/api/devices/logs/` | Printer log history |
| `/api/devices/daily-stats/` | Per-day printer statistics |
| `/api/devices/consumables/` | Toner, drums and other consumables |
| `/api/devices/settings/alert/` | Alert recipients and threshold |

**Roles** (`devices/permissions.py`): `viewer` (read), `operator` (trigger polls and discovery,
edit printers and consumables), `admin` (everything, including users). Superusers are admins.

## Service records and stock

The `maintenance` app keeps technician service records and a parts/consumables stock. Stock
changes only through `StockMovement` rows; toner, drum and kit installs detected by SNMP are
booked automatically (`maintenance/stock.py`), and a low-stock email goes out when a part runs
short. For now these are managed in the Django admin; the `Technicians` group has the
permissions for it.

## Project layout

```
Device-manage/
├── docker-compose.yml
├── .env.example
├── docs/API.md
└── Backend/
    ├── Dockerfile
    ├── requirements-docker.txt     # used by the Docker image
    ├── requirements-windows.txt    # local Windows install
    ├── frontend/
    │   └── printer-dashboard.html  # the dashboard, served at /
    ├── printer/                    # Django project: settings, urls, views (dashboard), celery, wsgi
    ├── devices/                    # printers, SNMP tasks, alerts, analytics, signals, REST API
    │   ├── templates/devices/emails/   # alert email templates
    │   └── management/commands/        # discover_printers, scan_printers, debug_printer, ...
    └── maintenance/                # service records and stock (models, admin, stock.py)
```

## Common commands

```bash
docker compose logs -f celery_worker          # watch polling
docker compose exec backend python manage.py shell
>>> from devices.tasks import discover_printers, poll_all_active_printers
>>> discover_printers.delay(); poll_all_active_printers.delay()

docker compose exec db pg_dump -U admin devicemonitor > backup.sql            # backup
docker compose exec -T db psql -U admin devicemonitor < backup.sql            # restore
```

## Unused tables

`PrintJob`, `MagistralaWorkspace` and `MagistralaDevice` (in `devices/models.py`) belong to
features that have been removed. Their tables are left in the database on purpose; drop them in
a later migration, after taking a backup.
