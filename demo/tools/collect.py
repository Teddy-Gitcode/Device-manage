"""Record the seeded backend's responses as the demo's fixtures.

Lists are saved whole (every page joined), so the demo can filter them itself.
Usage: collect.py <base url> <token> <out.json>
"""
import json
import sys
import urllib.request

BASE, TOKEN, OUT = sys.argv[1:4]


def get(path):
    req = urllib.request.Request(BASE + path, headers={"Authorization": f"Token {TOKEN}"})
    return json.load(urllib.request.urlopen(req))


def every(path):
    sep = "&" if "?" in path else "?"
    url, rows = f"{path}{sep}page_size=100", []
    while url:
        page = get(url)
        rows += page["results"] if isinstance(page, dict) and "results" in page else page
        nxt = page.get("next") if isinstance(page, dict) else None
        url = nxt[len(BASE):] if nxt else None
    return rows


fx = {
    "printers": every("/devices/printers/"),
    "consumables": every("/devices/consumables/"),
    "logs": every("/devices/logs/"),
    "daily_stats": every("/devices/daily-stats/"),
    "print_jobs": every("/devices/print-jobs/"),
    "user_stats": get("/devices/print-jobs/user-stats/"),
    "sre_signals": get("/devices/printers/sre-signals/"),
    "alert_config": get("/devices/settings/alert/"),
    "me": get("/auth/me/"),
    "users": get("/auth/users/"),
}
fx["printer_detail"] = {str(p["id"]): get(f"/devices/printers/{p['id']}/") for p in fx["printers"]}
json.dump(fx, open(OUT, "w"), separators=(",", ":"))
print({k: len(v) if isinstance(v, (list, dict)) else v for k, v in fx.items()})
