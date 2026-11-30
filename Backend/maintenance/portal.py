"""Technician portal: a phone-friendly front end for service work and stock, at /tech/."""
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from devices.magistrala import supply_metric_name
from devices.models import Consumable, Printer, PrinterLog
from .models import ServiceRecord, StockItem, StockMovement
from .stock import part_candidates

LOGIN_URL = "/tech/login/"
TONER_WARN, TONER_CRITICAL = 10, 5

# Readable names for the conditions printers report about themselves.
CONDITIONS = {
    "low_paper": ("Paper low", 1), "no_paper": ("Out of paper", 2), "low_toner": ("Toner low", 1),
    "no_toner": ("Out of toner", 2), "door_open": ("Door open", 2), "jammed": ("Paper jam", 2),
    "offline": ("Offline", 2), "service_requested": ("Service requested", 2),
    "input_tray_missing": ("Tray missing", 2), "output_tray_missing": ("Output tray missing", 2),
    "marker_supply_missing": ("Cartridge missing", 2), "output_near_full": ("Output bin nearly full", 1),
    "output_full": ("Output bin full", 2), "input_tray_empty": ("Tray empty", 1),
    "overdue_preventive_maintenance": ("Maintenance overdue", 1),
}
INK = {"black": "k", "cyan": "c", "magenta": "m", "yellow": "y"}
COLOUR_ORDER = {"black": 0, "cyan": 1, "magenta": 2, "yellow": 3}


def technician_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect(f"{LOGIN_URL}?next={request.get_full_path()}")
        if not (user.is_superuser or user.is_staff or user.groups.filter(name="Technicians").exists()):
            raise PermissionDenied("This account isn't set up as a technician.")
        return view(request, *args, **kwargs)
    return wrapped


# ── presentation helpers ─────────────────────────────────────────────────────

def label(printer: Printer) -> str:
    return printer.name or printer.ip_address


def cartridge(c: Consumable) -> dict:
    metric = supply_metric_name(c)
    colour = metric.split("_", 1)[1] if metric.startswith("toner_") else None
    measured = c.current_level is not None
    level = max(0, min(100, c.level_percent or 0))
    if c.category == Consumable.Category.TONER:
        state = "critical" if measured and level <= TONER_CRITICAL else "low" if measured and level <= TONER_WARN else ""
    else:
        state = ""
    return {
        "name": c.name.strip(),
        "ink": INK.get(colour, "other") if c.category == Consumable.Category.TONER else
               ("waste" if c.category == Consumable.Category.WASTE_TONER else "kit"),
        "level": level,
        # -3 ("some remaining") is stored as 100 % with no unit reading: say so rather than claim full.
        "reading": f"{level}%" if measured else ("OK" if level == 100 else "Unknown"),
        "measured": measured,
        "state": state,
        "kind": c.get_category_display(),
        "order": (0 if c.category == Consumable.Category.TONER else 1, COLOUR_ORDER.get(colour, 9), c.name),
    }


def issues(printer: Printer, supplies: list) -> list:
    """(severity, text) pairs, most severe first. Severity 2 = act now, 1 = soon."""
    found = []
    if printer.device_health == Printer.DeviceHealth.DOWN:
        found.append((2, "Not responding"))
    for flag in printer.error_flags or []:
        text, sev = CONDITIONS.get(flag, (flag.replace("_", " ").capitalize(), 1))
        if flag == "low_toner" and any(s["state"] for s in supplies):
            continue  # the cartridge itself is listed below, more precisely
        found.append((sev, text))
    for s in supplies:
        if s["state"] == "critical":
            found.append((2, f"{s['name']} at {s['reading']}"))
        elif s["state"] == "low":
            found.append((1, f"{s['name']} at {s['reading']}"))
    return sorted(found, key=lambda x: -x[0])


def fleet():
    printers = list(Printer.objects.filter(active=True).order_by("name", "ip_address"))
    by_printer = {}
    for c in Consumable.objects.filter(printer__in=printers):
        by_printer.setdefault(c.printer_id, []).append(cartridge(c))
    rows = []
    for p in printers:
        supplies = sorted(by_printer.get(p.pk, []), key=lambda s: s["order"])
        problems = issues(p, supplies)
        rows.append({
            "printer": p, "label": label(p), "supplies": supplies, "issues": problems,
            "severity": problems[0][0] if problems else 0,
            "down": p.device_health == Printer.DeviceHealth.DOWN,
        })
    return rows


# ── views ────────────────────────────────────────────────────────────────────

class LoginView(auth_views.LoginView):
    template_name = "maintenance/portal/login.html"
    redirect_authenticated_user = True

    def get_default_redirect_url(self):
        return reverse("tech:home")


@require_POST
def logout_view(request):
    from django.contrib.auth import logout
    logout(request)
    return redirect(LOGIN_URL)


@technician_required
def home(request):
    rows = fleet()
    attention = sorted((r for r in rows if r["severity"]), key=lambda r: (-r["severity"], -len(r["issues"]), r["label"]))
    query = request.GET.get("q", "").strip().lower()
    everything = [r for r in rows if not query or query in " ".join(
        [r["label"], r["printer"].ip_address, r["printer"].location or "", r["printer"].model_name or "",
         *[s["name"] for s in r["supplies"]]]).lower()]
    low_stock = StockItem.objects.filter(quantity__lte=F("reorder_level")).count()
    recent = ServiceRecord.objects.select_related("printer", "technician", "part")[:6]
    return render(request, "maintenance/portal/home.html", {
        "attention": attention, "everything": everything, "query": request.GET.get("q", ""),
        "low_stock": low_stock, "recent": recent, "fleet_size": len(rows), "section": "home",
    })


class ServiceForm(forms.ModelForm):
    class Meta:
        model = ServiceRecord
        fields = ["kind", "title", "notes", "part", "quantity", "cost", "performed_at"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "e.g. Replaced pickup roller in tray 2"}),
            "notes": forms.Textarea(attrs={"rows": 4, "placeholder": "Fault found, what you did, anything to follow up"}),
            "performed_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }
        labels = {"kind": "Type of work", "title": "Summary", "part": "Part used from stock",
                  "cost": "Cost (optional)", "performed_at": "When"}
        help_texts = {"part": "Toner, drums and kits are booked automatically when the printer "
                              "reports the new one. Only pick spare parts here."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Supply installs are recorded by the poller.
        self.fields["kind"].choices = [c for c in self.fields["kind"].choices if c[0] != ServiceRecord.Kind.SUPPLY_INSTALL]
        self.fields["part"].queryset = StockItem.objects.order_by("category", "part_number")
        self.fields["part"].label_from_instance = lambda i: f"{i.part_number} ({i.quantity} on hand)"
        self.fields["part"].empty_label = "No part used"
        self.fields["performed_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        self.fields["notes"].help_text = ""


@technician_required
def printer_detail(request, pk):
    printer = get_object_or_404(Printer, pk=pk)
    if request.method == "POST":
        if not request.user.has_perm("maintenance.add_servicerecord"):
            raise PermissionDenied
        form = ServiceForm(request.POST)
        if form.is_valid():
            record = form.save(commit=False)
            record.printer, record.technician = printer, request.user
            record.save()
            messages.success(request, f"Logged: {record.title}")
            return redirect("tech:printer", pk=pk)
    else:
        form = ServiceForm(initial={"performed_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M")})

    supplies = sorted((cartridge(c) for c in printer.consumables.all()), key=lambda s: s["order"])
    last_log = PrinterLog.objects.filter(printer=printer).only("console_display", "timestamp").first()
    history = printer.service_records.select_related("technician", "part")[:30]
    return render(request, "maintenance/portal/printer.html", {
        "printer": printer, "label": label(printer), "supplies": supplies,
        "issues": issues(printer, supplies), "panel": (last_log.console_display or "").strip() if last_log else "",
        "form": form, "history": history, "section": "home",
        "counters": [(n, v) for n, v in (
            ("Total pages", printer.total_page_count), ("Black & white", printer.pages_mono),
            ("Colour", printer.pages_color), ("Copies", printer.pages_copied), ("Scans", printer.scans_total),
        ) if v is not None],
    })


@technician_required
def stock(request):
    query = request.GET.get("q", "").strip()
    items = StockItem.objects.all()
    if query:
        items = items.filter(Q(part_number__icontains=query) | Q(description__icontains=query))
    items = sorted(items, key=lambda i: (not i.is_low, i.category, i.part_number))
    used_in = {}
    by_part = {i.part_number.upper(): i.pk for i in items}
    for c in Consumable.objects.select_related("printer"):
        for part in part_candidates(c):
            if part in by_part:
                used_in.setdefault(by_part[part], set()).add(label(c.printer))
    for i in items:
        i.used_in = sorted(used_in.get(i.pk, []))
    return render(request, "maintenance/portal/stock.html", {
        "items": items, "query": query, "section": "stock",
        "low": sum(1 for i in items if i.is_low),
        "movements": StockMovement.objects.select_related("item", "printer", "created_by")[:12],
    })


@require_POST
@technician_required
def stock_move(request, pk):
    if not request.user.has_perm("maintenance.add_stockmovement"):
        raise PermissionDenied
    item = get_object_or_404(StockItem, pk=pk)
    action = request.POST.get("action")
    try:
        number = int(request.POST.get("number", ""))
    except ValueError:
        messages.error(request, f"{item.part_number}: enter a whole number.")
        return redirect("tech:stock")
    with transaction.atomic():
        item = StockItem.objects.select_for_update().get(pk=pk)
        if action == "receive":
            if number < 1:
                messages.error(request, f"{item.part_number}: enter how many arrived (1 or more).")
                return redirect("tech:stock")
            StockMovement.objects.create(item=item, change=number, reason=StockMovement.Reason.RECEIVED,
                                         created_by=request.user, note=request.POST.get("note", "")[:255])
            messages.success(request, f"Received {number} × {item.part_number}. {item.quantity + number} on hand.")
        elif action == "count":
            if number < 0:
                messages.error(request, f"{item.part_number}: a shelf count can't be below 0.")
                return redirect("tech:stock")
            delta = number - item.quantity
            if delta:
                StockMovement.objects.create(item=item, change=delta, reason=StockMovement.Reason.ADJUSTMENT,
                                             created_by=request.user, note=f"Shelf count: {number}")
            messages.success(request, f"{item.part_number} set to {number} on hand.")
    return redirect(f"{reverse('tech:stock')}#part-{item.pk}")
