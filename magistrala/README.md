# Magistrala integration

Printer telemetry is mirrored into a [Magistrala](https://github.com/absmach/magistrala)
workspace ("Print Fleet") by `Backend/devices/magistrala.py`, and viewed in Magistrala's UI.

## Running Magistrala locally

Magistrala runs from its own clone (next to this repo), not from this repository:

```bash
git clone --depth 1 https://github.com/absmach/magistrala.git ../magistrala
cd ../magistrala
scripts/generate-atom-secrets.sh   # first run only
make check_certs                   # first run only
```

This machine already uses host ports 80, 8080, 5433 and 3000, so add
`../magistrala/docker/docker-compose.override.yaml`:

```yaml
services:
  nginx:
    ports: !override ["8088:80", "443:443", "1883:1883", "8883:8883", "5682:5682"]
  atom:
    ports: !override ["8085:8080"]
  timescale:
    ports: !override ["5435:5432"]
  ui:                       # reached through the ui-skin proxy below
    ports: !override []
```

Then start it (the Makefile's `run_latest` ignores override files, so call compose directly):

```bash
docker compose -f docker/docker-compose.yaml -f docker/docker-compose.override.yaml \
  --env-file docker/.env --env-file docker/.env.tokens -p magistrala up -d
```

## Bridge settings (`.env`)

```
MG_ENABLED=true
MG_URL=http://localhost:8088     # Magistrala nginx as seen from the host-network celery worker
MG_USERNAME=admin
MG_PASSWORD=...                  # Magistrala admin password
```

The `devices.sync_magistrala` task runs every 30 s: it creates the workspace, the
`printer-telemetry` channel, the storage rule and one device per printer, then publishes each
printer's state as SenML. Metric names: `online`, `status`, `health`, `page_count`, `latency`,
`toner_black|cyan|magenta|yellow`, `waste_toner`, `maintenance_kit`, `errors` (comma-separated
conditions the printer reports, e.g. `low_paper,service_requested`, or `none`), `error_count`,
the Kyocera lifetime counters `pages_printed`, `pages_copied`, `pages_faxed`, `pages_mono`,
`pages_color` and `scans_total`, and `axis_max` (constant 100, used by dashboards to keep charts
on a 0-100 % scale).

## UI skin

`docker-compose.ui-skin.yml` puts a small nginx in front of the Magistrala UI on
http://localhost:3000 and injects `ui-skin/fleet.css`, which hides features the printer fleet
does not use (Groups, Gateways, Device Types, Bootstraps, Rules, Custom Nodes, and the Groups
card on Home).

```bash
docker compose -f magistrala/docker-compose.ui-skin.yml up -d
```

To show a hidden item again, delete its selector from `fleet.css` and reload the page
(no restart needed; the file is mounted read-only into the proxy).
