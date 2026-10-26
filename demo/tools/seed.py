"""Seed a throwaway DB for the Fleet Tracker demo: a fictional company's printer
fleet across many makes and models, with 60 days of history. No real data.
Run with: manage.py shell < seed.py
"""
import random
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.authtoken.models import Token

from devices.models import (
    AlertConfig, Consumable, Printer, PrinterDailyStat, PrinterLog, PrintJob, SupplyLevel, UserProfile,
)

random.seed(20261026)
now = timezone.now()
today = now.date()

# (model, mono?, toner names [K, C, M, Y], drum name, waste?, monthly volume, cost mono, cost colour, firmware)
MODELS = {
    "kyo_c": ("Kyocera ECOSYS M6635cidn", False, ["TK-5270K", "TK-5270C", "TK-5270M", "TK-5270Y"], "DK-5230 Drum Unit", True, 6000, "1.10", "6.80", "2V9_S000.002.508"),
    "kyo_m": ("Kyocera ECOSYS M3655idn", True, ["TK-3190"], "DK-3190 Drum Unit", False, 15000, "0.85", None, "2V4_S000.002.214"),
    "kyo_ta": ("Kyocera TASKalfa 3253ci", False, ["TK-8335K", "TK-8335C", "TK-8335M", "TK-8335Y"], "DK-8350 Drum Unit", True, 25000, "0.95", "5.90", "2TP_S000.003.115"),
    "hp_m": ("HP LaserJet Pro M404dn", True, ["Black Cartridge HP CF259X"], None, False, 5000, "1.40", None, "002.2338A"),
    "hp_c": ("HP Color LaserJet Pro M479fdw", False, ["Black Cartridge HP W2030X", "Cyan Cartridge HP W2031X", "Magenta Cartridge HP W2033X", "Yellow Cartridge HP W2032X"], None, False, 4000, "1.60", "8.20", "002.2340B"),
    "hp_e": ("HP LaserJet Enterprise M607dn", True, ["Black Cartridge HP CF237X"], "HP 110V Maintenance Kit", False, 30000, "0.75", None, "2509304_065023"),
    "canon": ("Canon imageRUNNER ADVANCE DX C3826i", False, ["Black Toner C-EXV54", "Cyan Toner C-EXV54", "Magenta Toner C-EXV54", "Yellow Toner C-EXV54"], "Canon C-EXV54 Drum", True, 20000, "0.90", "6.10", "v39.10"),
    "canon_m": ("Canon i-SENSYS MF445dw", True, ["Canon 057H"], None, False, 3000, "1.30", None, "v05.04"),
    "ricoh": ("Ricoh IM C3000", False, ["Black Toner Ricoh 842311", "Cyan Toner Ricoh 842314", "Magenta Toner Ricoh 842313", "Yellow Toner Ricoh 842312"], "Ricoh D2422240 Drum", True, 18000, "0.95", "6.40", "1.07"),
    "ricoh_m": ("Ricoh SP 5300DN", True, ["Ricoh 418132"], "Ricoh SP 5300 Maintenance Kit", False, 12000, "0.80", None, "1.04"),
    "brother_m": ("Brother HL-L6400DW", True, ["Brother TN-3480"], "Brother DR-3400 Drum", False, 8000, "1.05", None, "1.48"),
    "brother_c": ("Brother MFC-L8900CDW", False, ["Black Toner Brother TN-426BK", "Cyan Toner Brother TN-426C", "Magenta Toner Brother TN-426M", "Yellow Toner Brother TN-426Y"], "Brother DR-421CL Drum", True, 5000, "1.25", "7.40", "Z2108071415"),
    "lexmark": ("Lexmark MS826de", True, ["Lexmark 58D0HA0"], "Lexmark 58D0Z00 Imaging Unit", False, 25000, "0.70", None, "MSNGM.230.037"),
    "xerox": ("Xerox VersaLink C405", False, ["Black Toner Xerox 106R03528", "Cyan Toner Xerox 106R03530", "Magenta Toner Xerox 106R03531", "Yellow Toner Xerox 106R03529"], "Xerox 101R00555 Drum", True, 8000, "1.15", "7.10", "73.61.21"),
    "epson": ("Epson WorkForce Pro WF-C879R", False, ["Black Ink Pack Epson T05A1", "Cyan Ink Pack Epson T05A2", "Magenta Ink Pack Epson T05A3", "Yellow Ink Pack Epson T05A4"], None, True, 10000, "0.45", "1.90", "SF31F7"),
}

# (name, model key, location)
FLEET = [
    ("Finance Colour MFP", "kyo_c", "Head Office · Finance, 2nd floor"),
    ("Finance Mono", "kyo_m", "Head Office · Finance, 2nd floor"),
    ("Reception MFP", "canon", "Head Office · Reception"),
    ("Executive Suite", "hp_c", "Head Office · Executive floor"),
    ("HR Printer", "brother_c", "Head Office · Human Resources"),
    ("IT Lab", "hp_m", "Head Office · IT Lab"),
    ("Legal Mono", "lexmark", "Head Office · Legal"),
    ("Marketing Studio", "xerox", "Head Office · Marketing"),
    ("Print Room A", "kyo_ta", "Head Office · Print room"),
    ("Print Room B", "ricoh", "Head Office · Print room"),
    ("Warehouse Labels", "hp_e", "Warehouse · Dispatch bay"),
    ("Warehouse Office", "brother_m", "Warehouse · Office"),
    ("Dispatch Mono", "ricoh_m", "Warehouse · Loading dock"),
    ("Plant Floor 1", "kyo_m", "Factory · Production floor"),
    ("Plant QA Lab", "canon_m", "Factory · Quality lab"),
    ("Plant Office", "epson", "Factory · Admin office"),
    ("Branch Front Desk", "hp_c", "Coast Branch · Front desk"),
    ("Branch Back Office", "kyo_c", "Coast Branch · Back office"),
    ("Branch Mono", "hp_m", "Coast Branch · Sales"),
    ("Lakeside Sales", "brother_c", "Lakeside Branch · Sales"),
    ("Lakeside Office", "canon", "Lakeside Branch · Office"),
    ("Training Centre", "epson", "Training Centre · Classroom 1"),
]

# What's wrong with the fleet right now, for the dashboard and notifications.
STATE = {
    "Print Room A": ("jam", ["Paper jam in tray 2", "Open the right cover and remove the jammed paper"]),
    "Marketing Studio": ("cover", ["Front cover open"]),
    "Branch Mono": ("down", []),
    "Finance Colour MFP": ("low", ["Cyan toner low"]),
    "HR Printer": ("low", ["Magenta toner low"]),
    "Warehouse Office": ("empty", ["Replace toner cartridge"]),
    "Plant Floor 1": ("paper", ["Tray 1 empty"]),
}
# How hard each printer works against its rated monthly volume: a few are
# overloaded, a few barely used, so the reallocation advice has something to say.
USAGE = {"Print Room A": 1.15, "Warehouse Labels": 1.05, "Finance Mono": 0.95, "Plant Floor 1": 0.9,
         "Training Centre": 0.08, "Legal Mono": 0.12, "Lakeside Office": 0.15, "IT Lab": 0.1}
LOW = {"Finance Colour MFP": {"C": 9}, "HR Printer": {"M": 14}, "Warehouse Office": {"K": 2}, "Executive Suite": {"Y": 17}, "Plant QA Lab": {"K": 12}}

USERS = [
    ("jane.doe", "Jane Doe", "Finance"), ("john.smith", "John Smith", "Finance"),
    ("mary.wanjiru", "Mary Wanjiru", "HR"), ("peter.otieno", "Peter Otieno", "Operations"),
    ("grace.achieng", "Grace Achieng", "Marketing"), ("david.kiprop", "David Kiprop", "IT"),
    ("lucy.njeri", "Lucy Njeri", "Legal"), ("samuel.mutua", "Samuel Mutua", "Warehouse"),
    ("faith.chebet", "Faith Chebet", "Sales"), ("brian.omondi", "Brian Omondi", "Production"),
    ("anne.wambui", "Anne Wambui", "Reception"), ("kevin.mwangi", "Kevin Mwangi", "Executive"),
]
DOCS = ["Invoice batch {n}.pdf", "Payroll summary {m}.xlsx", "Delivery note DN-{n}.pdf", "Board pack {m}.pptx",
        "Purchase order PO-{n}.pdf", "Contract draft v{v}.docx", "Shift roster week {w}.xlsx", "QA checklist {n}.pdf",
        "Shipping labels {n}.pdf", "Campaign proofs {m}.pdf", "Training handout {v}.docx", "Monthly report {m}.docx"]

printers = []
for i, (name, key, location) in enumerate(FLEET):
    model, mono, toners, drum, waste, volume, cpm, cpc, fw = MODELS[key]
    state = STATE.get(name, ("ok", []))[0]
    health = 5 if state == "down" else 3 if state in ("jam", "cover", "low", "empty", "paper") else 2
    p = Printer.objects.create(
        name=name, ip_address=f"10.20.{i // 8 + 1}.{20 + i}", mac_address=":".join(f"{random.randint(0, 255):02X}" for _ in range(6)),
        serial_number=f"{key[:2].upper()}{random.randint(10**7, 10**8 - 1)}", model_name=model, firmware_version=fw,
        sys_name=name.lower().replace(" ", "-"), location=location, active=True,
        current_status=None if state == "down" else random.choice([3, 3, 3, 4, 2]),
        device_health=health, total_page_count=random.randint(40_000, 900_000),
        last_polled_at=now - timedelta(minutes=random.randint(1, 4)) if state != "down" else now - timedelta(hours=3),
        last_latency_ms=None if state == "down" else random.randint(8, 140),
        last_cover_was_open=state == "cover",
        purchase_date=today - timedelta(days=random.randint(300, 1800)),
        warranty_expiry=today + timedelta(days=random.randint(-200, 700)),
        last_serviced_date=today - timedelta(days=random.randint(10, 160)),
        next_servicing_date=today + timedelta(days=random.randint(5, 120)),
        cost_per_page_mono=Decimal(cpm), cost_per_page_color=Decimal(cpc) if cpc else None,
        energy_consumption_rate_watts=random.choice([450, 520, 600, 750, 900]),
        target_monthly_volume=volume, maintenance_kit_capacity=200_000,
    )
    printers.append((p, key, state))

    # Current supply levels.
    channels = ["K"] if mono else ["K", "C", "M", "Y"]
    levels = {}
    for ch in channels:
        levels[ch] = LOW.get(name, {}).get(ch, random.randint(25, 96))
    p.min_supply_percent = min(levels.values())
    p.save(update_fields=["min_supply_percent"])
    drum_pct = random.randint(8, 90) if drum else None

    # 60 days of daily stats. total_pages_printed is the rolling 30-day total,
    # which is what the UI reads as the month's volume.
    usage = USAGE.get(name, random.uniform(0.35, 0.85))
    daily = []
    for d in range(60):
        day = today - timedelta(days=d)
        weekday = day.weekday() < 5
        pages = int(volume * usage / 22 * random.uniform(0.6, 1.4)) if weekday else random.randint(0, max(1, int(volume * usage) // 200))
        if d == 0:
            pages = int(pages * min(1, now.hour / 17))
        daily.append(pages)
    for d in range(60):
        day = today - timedelta(days=d)
        weekday = day.weekday() < 5
        pages = daily[d]
        jams = 1 if random.random() < (0.06 if key in ("kyo_ta", "hp_e", "ricoh") else 0.02) else 0
        cover = 1 if random.random() < 0.03 else 0
        if d == 0 and state == "jam":
            jams = max(jams, 1)
        if d == 0 and state == "cover":
            cover = max(cover, 1)
        down = 0 if state != "down" or d > 0 else 180
        PrinterDailyStat.objects.create(
            printer=p, date=day, total_pages_printed=sum(daily[d:d + 30]), pages_printed_today=pages,
            jam_count=jams, jams_today=jams, cover_opens_today=cover, error_count=jams + cover,
            avg_latency_ms=random.randint(10, 120), uptime_minutes=1440 - down - (600 if not weekday else 300),
            idle_minutes=random.randint(200, 600), downtime_minutes=down, sleep_time_minutes=random.randint(300, 700),
            energy_usage_kwh=Decimal(str(round(random.uniform(0.6, 4.5), 2))),
        )

    # Event history: a status check every 6 hours, plus incidents.
    def log(at, **kw):
        lg = PrinterLog.objects.create(printer=p, total_pages=p.total_page_count, **kw)
        PrinterLog.objects.filter(pk=lg.pk).update(timestamp=at)
        return lg

    for h in range(30 * 4, 0, -1):
        at = now - timedelta(hours=h * 6, minutes=random.randint(0, 50))
        log(at, status="Online", event_type="STATUS_CHECK", console_display="Ready", system_uptime_seconds=random.randint(3600, 2_000_000))
    for _ in range(random.randint(0, 4)):
        at = now - timedelta(days=random.uniform(1, 29))
        log(at, status="Paper Jam", event_type="PAPER_JAM", console_display="Paper jam", active_alerts=["Paper jam in tray 1"], error_code=f"{random.choice(['J0511', '13.A2.D2', '0101', 'J-12'])}")
    for _ in range(random.randint(0, 3)):
        at = now - timedelta(days=random.uniform(1, 29))
        log(at, status="Cover Open", event_type="COVER_OPEN", console_display="Close front cover", active_alerts=["Front cover open"])
    if random.random() < 0.35:
        at = now - timedelta(days=random.uniform(2, 28))
        log(at, status="Offline", event_type="OFFLINE", console_display="Device not responding to SNMP")
    if random.random() < 0.3:
        at = now - timedelta(days=random.uniform(2, 28))
        log(at, status="Maintenance", event_type="MAINTENANCE", console_display="Maintenance kit due", active_alerts=["Replace maintenance kit soon"])

    # The latest poll, with supplies, trays and whatever is wrong right now.
    alerts = STATE.get(name, ("ok", []))[1]
    event = {"jam": "PAPER_JAM", "low": "LOW_TONER", "empty": "LOW_TONER", "down": "OFFLINE"}.get(state, "STATUS_CHECK")
    status = {"jam": "Paper Jam", "cover": "Cover Open", "down": "Offline", "low": "Warning", "empty": "Warning", "paper": "Warning"}.get(state, "Online")
    latest = log(now - timedelta(minutes=random.randint(1, 4)) if state != "down" else now - timedelta(hours=3),
                 status=status, event_type=event, active_alerts=alerts,
                 console_display=alerts[0] if alerts else "Ready",
                 tray_status=[{"name": "Tray 1", "capacity": 500, "current": 0 if state == "paper" else random.choice([150, 300, 450]), "jams": 0},
                              {"name": "Tray 2", "capacity": 500, "current": random.choice([100, 250, 500]), "jams": 1 if state == "jam" else 0},
                              {"name": "Bypass tray", "capacity": 100, "current": 0, "jams": 0}],
                 system_uptime_seconds=random.randint(3600, 2_000_000))
    for ch, name_ in zip(channels, toners):
        SupplyLevel.objects.create(log=latest, name=name_, category="Toner", level_percent=levels[ch], max_capacity=100, current_level=levels[ch])
    if drum:
        SupplyLevel.objects.create(log=latest, name=drum, category="Drum Unit", level_percent=drum_pct, max_capacity=100, current_level=drum_pct)
    if waste:
        w = random.randint(10, 85)
        SupplyLevel.objects.create(log=latest, name="Waste Toner Box", category="Waste Bin", level_percent=w, max_capacity=100, current_level=w)
    if state == "down":
        # Offline now: the last poll with supplies was before it went down.
        PrinterLog.objects.filter(pk=latest.pk).update(timestamp=now - timedelta(hours=3))

    # Consumables, with the analytics fields the detail page shows.
    for ch, name_ in zip(channels, toners):
        lvl = levels[ch]
        st = "EMPTY" if lvl <= 2 else "CRITICAL" if lvl < 10 else "LOW" if lvl < 20 else "OK"
        rate = round(random.uniform(0.6, 3.5), 2)
        Consumable.objects.create(
            printer=p, name=name_, category="TONER", color={"K": "Black", "C": "Cyan", "M": "Magenta", "Y": "Yellow"}[ch],
            type="OEM", part_number=name_.split()[-1], level_percent=lvl, current_level=lvl, max_capacity=100,
            estimated_pages_remaining=int(lvl * random.uniform(60, 150)), estimated_days_remaining=round(lvl / rate, 1),
            pages_printed_with_this=random.randint(800, 9000), consumption_rate_per_day=rate,
            cost_per_unit=Decimal(random.choice(["8500", "12400", "15800", "21900"])), supplier="Office Supplies Ltd",
            purchase_date=today - timedelta(days=random.randint(20, 120)), status=st, is_low=lvl < 20, is_empty=lvl <= 2,
            installed_at=now - timedelta(days=random.randint(10, 90)), expected_lifetime_pages=random.choice([6000, 12000, 25000]),
            remaining_life_percent=lvl,
        )
    if drum:
        Consumable.objects.create(
            printer=p, name=drum, category="DRUM", type="OEM", part_number=drum.split()[1] if len(drum.split()) > 1 else drum,
            level_percent=drum_pct, current_level=drum_pct, max_capacity=100, status="LOW" if drum_pct < 20 else "OK",
            is_low=drum_pct < 20, expected_lifetime_pages=100_000, remaining_life_percent=drum_pct,
            estimated_days_remaining=round(drum_pct * 1.8, 1), consumption_rate_per_day=0.5,
            cost_per_unit=Decimal("18500"), supplier="Office Supplies Ltd",
        )

# Print jobs captured by the Windows agent.
for d in range(30):
    day = now - timedelta(days=d)
    if day.weekday() >= 5:
        continue
    for _ in range(random.randint(25, 60)):
        user, display, dept = random.choice(USERS)
        p, key, state = random.choice(printers)
        doc = random.choice(DOCS).format(n=random.randint(1000, 9999), m=random.choice(["Jan", "Feb", "Mar", "Q3", "Q4", "Oct"]), v=random.randint(1, 9), w=random.randint(1, 52))
        at = day.replace(hour=random.randint(7, 17), minute=random.randint(0, 59))
        if at > now:
            at = now - timedelta(minutes=random.randint(5, 120))
        job = PrintJob.objects.create(printer=p, printer_ip=p.ip_address, printer_name=p.name, username=user,
                                      computer=f"WS-{dept[:3].upper()}-{random.randint(10, 60):02d}", document_name=doc,
                                      pages=random.choice([1, 1, 2, 3, 4, 6, 8, 12, 20, 35]), printed_at=at)
        PrintJob.objects.filter(pk=job.pk).update(received_at=at + timedelta(seconds=random.randint(2, 40)))

# Staff accounts and alert settings.
admin = User.objects.create_superuser("demo.admin", "admin@fleettracker.demo", "demo-only-password", first_name="Demo", last_name="Admin")
UserProfile.objects.filter(user=admin).update(role="admin")
for username, role in [("jane.doe", "operator"), ("david.kiprop", "admin"), ("grace.achieng", "viewer"), ("peter.otieno", "operator")]:
    first, last = username.split(".")
    u = User.objects.create_user(username, f"{username}@example.com", None, first_name=first.title(), last_name=last.title())
    UserProfile.objects.filter(user=u).update(role=role)
token, _ = Token.objects.get_or_create(user=admin)
cfg = AlertConfig.get()
cfg.recipients = "it-support@example.com, facilities@example.com"
cfg.low_toner_threshold = 15
cfg.from_email = "alerts@fleettracker.demo"
cfg.smtp_user = ""
cfg.smtp_password = ""
cfg.save()
print("seeded", Printer.objects.count(), "printers,", PrinterLog.objects.count(), "logs,", PrintJob.objects.count(), "jobs; token", token.key)
