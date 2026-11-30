"""Automatic stock booking from SNMP supply readings.

The poller calls on_supply_reading() after every supply walk. It makes sure each part the
fleet uses has a StockItem, and when a supply's level jumps from low to near-full it books
the install: one unit out of stock, a service record, and the consumable's install date.
"""
import logging
import re
from typing import Optional

from django.db import transaction
from django.utils import timezone

from devices.models import Consumable
from .models import ServiceRecord, StockItem, StockMovement

logger = logging.getLogger(__name__)

# Readings that count as "a new one was put in": now at least NEW_MIN %, up by at least JUMP points.
NEW_MIN_PERCENT = 80
JUMP_PERCENT = 30

# Kyocera: TK-5270K, TK-1120S, FK-1150, DK-1150, MK-1150. HP: CE390A, CF226A, W2221A, CF065A.
_PART_RE = re.compile(r"\b((?:TK|DK|FK|MK|DV|WT)-\d{3,5}[A-Z]{0,2}|[A-Z]{1,2}\d{3,4}[A-Z]{1,2})\b")


def part_candidates(consumable: Consumable) -> list:
    if consumable.part_number:
        return [consumable.part_number.strip().upper()]
    return _PART_RE.findall(consumable.name.upper())


def stock_item_for(consumable: Consumable) -> Optional[StockItem]:
    """The StockItem for a printer supply, created (at 0 on hand) the first time it's seen."""
    candidates = part_candidates(consumable)
    if not candidates:
        return None
    # A name can list variants ("HP 110V-CF064A, 220V-CF065A"): prefer whichever is stocked.
    existing = StockItem.objects.filter(part_number__in=candidates).first()
    if existing:
        return existing
    item, _ = StockItem.objects.get_or_create(
        part_number=candidates[0],
        defaults={"description": consumable.name[:200], "category": consumable.category,
                  "color": consumable.color or ""},
    )
    return item


def is_replacement(prev_percent: Optional[int], prev_level: Optional[int], consumable: Consumable) -> bool:
    # Both readings must be real measurements: -3 ("some remaining") is mapped to 100 % by the
    # poller and stored with current_level = None, and must not look like a fresh cartridge.
    if prev_percent is None or prev_level is None or consumable.current_level is None:
        return False
    return consumable.level_percent >= NEW_MIN_PERCENT and consumable.level_percent - prev_percent >= JUMP_PERCENT


def on_supply_reading(consumable: Consumable, prev_percent: Optional[int], prev_level: Optional[int]) -> None:
    item = stock_item_for(consumable)
    if item is None or not is_replacement(prev_percent, prev_level, consumable):
        return
    printer = consumable.printer
    now = timezone.now()
    with transaction.atomic():
        movement = StockMovement.objects.create(
            item=item, change=-1, reason=StockMovement.Reason.INSTALLED, printer=printer, automatic=True,
            note=f"{consumable.name}: {prev_percent}% → {consumable.level_percent}%",
        )
        ServiceRecord.objects.create(
            printer=printer, kind=ServiceRecord.Kind.SUPPLY_INSTALL, automatic=True, stock_movement=movement,
            title=f"{item.part_number} installed",
            notes=f"Detected from the printer's supply reading ({prev_percent}% → {consumable.level_percent}%). "
                  f"One unit taken out of stock.",
            performed_at=now,
        )
        Consumable.objects.filter(pk=consumable.pk).update(installed_at=now, last_replaced_at=now, pages_printed_with_this=0)
    item.refresh_from_db(fields=["quantity"])
    logger.info("Stock: %s installed in %s, %d left", item.part_number, printer.ip_address, item.quantity)
    if item.is_low:
        from devices.alerts import send_low_stock_alert
        send_low_stock_alert(item.part_number, item.description, item.quantity, item.reorder_level)
