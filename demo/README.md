# Fleet Tracker — demo

A self-contained copy of `UserInterface/` that runs without the Django backend,
for a public portfolio demo. It shows a fictional company's fleet of 22
printers across 15 models (Kyocera, HP, Canon, Ricoh, Brother, Lexmark, Xerox,
Epson), with toner levels, faults, 60 days of history and live notifications.
No real data.

## How it works

- `lib/demo-fixtures.json` holds real API responses, recorded from a scratch
  backend seeded with `tools/seed.py`.
- `lib/demo/api.ts` answers the API from those fixtures. It shifts every date
  forward to today, filters lists, and accepts writes without saving them.
  `instrumentation.ts` / `lib/demo/server-fetch.ts` route server-side fetches
  to it.
- `hooks/usePrinterEvents.ts` stands in for the WebSocket. It replays the
  open faults, then every 8–15 s plays a jam, open cover, low toner, empty
  tray, printer going offline, finished job or fix. `components/demo/LiveToasts.tsx`
  pops faults and fixes up as toasts; the bell keeps the history.
- `middleware.ts` signs every visitor in as the demo admin.

## Run

    npm ci
    npm run build && npm start   # http://localhost:3000

## Deploy (Vercel)

New project from this repo with **Root Directory** `demo`. No environment
variables are needed.

## Re-record the fixtures

In a throwaway copy of `Backend/` with a fresh SQLite DB (never a real `.env`):

    python manage.py migrate
    python manage.py shell < ../demo/tools/seed.py   # prints the API token
    python manage.py runserver 127.0.0.1:8766
    python ../demo/tools/collect.py http://127.0.0.1:8766/api <token> ../demo/lib/demo-fixtures.json

Then set `RECORDED_AT` in `lib/demo/api.ts` to the time of recording.
