"""Technician service records and parts/consumables stock.

Stock quantities only change through StockMovement rows, so every change has a reason,
a time and (for manual entries) a person. Toner/drum/kit installs are detected from SNMP
readings and booked automatically; see maintenance/stock.py.
"""
from django.conf import settings
from django.db import models, transaction
from django.db.models import F
from django.utils import timezone

from devices.models import Consumable, Printer


class StockItem(models.Model):
    class Category(models.TextChoices):
        TONER = Consumable.Category.TONER.value, "Toner"
        DRUM = Consumable.Category.DRUM.value, "Drum"
        MAINTENANCE_KIT = Consumable.Category.MAINTENANCE_KIT.value, "Maintenance kit"
        WASTE_TONER = Consumable.Category.WASTE_TONER.value, "Waste toner box"
        PART = "PART", "Spare part"

    part_number = models.CharField(max_length=60, unique=True, help_text="e.g. TK-5270K, CE390A, FK-1150")
    description = models.CharField(max_length=200, blank=True)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.TONER)
    color = models.CharField(max_length=20, blank=True)
    quantity = models.IntegerField(
        default=0, editable=False,
        help_text="Units on hand. Changes only through stock movements; negative means installs "
                  "were detected that were never received into stock.",
    )
    reorder_level = models.PositiveIntegerField(default=2, help_text="Flag as low at or below this many units")
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    storage_location = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["part_number"]

    def __str__(self):
        return f"{self.part_number} ({self.quantity} on hand)"

    @property
    def is_low(self) -> bool:
        return self.quantity <= self.reorder_level


class StockMovement(models.Model):
    class Reason(models.TextChoices):
        RECEIVED = "RECEIVED", "Received"
        INSTALLED = "INSTALLED", "Installed in printer"
        USED_IN_SERVICE = "USED_IN_SERVICE", "Used in a service job"
        RETURNED = "RETURNED", "Returned to supplier"
        ADJUSTMENT = "ADJUSTMENT", "Stock count adjustment"

    item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="movements")
    change = models.IntegerField(help_text="Positive adds stock, negative removes it")
    reason = models.CharField(max_length=20, choices=Reason.choices)
    printer = models.ForeignKey(Printer, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_movements")
    note = models.CharField(max_length=255, blank=True)
    automatic = models.BooleanField(default=False, help_text="Booked by the poller, not a person")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.change:+d} {self.item.part_number} ({self.get_reason_display()})"

    def save(self, *args, **kwargs):
        # Movements are append-only: only the first save touches the on-hand quantity.
        if self.pk:
            return super().save(*args, **kwargs)
        with transaction.atomic():
            super().save(*args, **kwargs)
            StockItem.objects.filter(pk=self.item_id).update(quantity=F("quantity") + self.change)


class ServiceRecord(models.Model):
    class Kind(models.TextChoices):
        REPAIR = "REPAIR", "Repair"
        PART_REPLACEMENT = "PART_REPLACEMENT", "Part replacement"
        SUPPLY_INSTALL = "SUPPLY_INSTALL", "Toner / supply installed"
        MAINTENANCE = "MAINTENANCE", "Preventive maintenance"
        INSPECTION = "INSPECTION", "Inspection"
        NOTE = "NOTE", "Note"

    printer = models.ForeignKey(Printer, on_delete=models.CASCADE, related_name="service_records")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.NOTE)
    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True, help_text="Fault found, work done, follow-up needed")
    part = models.ForeignKey(
        StockItem, on_delete=models.PROTECT, null=True, blank=True, related_name="service_records",
        help_text="Part taken from stock (deducted when the record is saved). Toner, drums and "
                  "kits that the printer reports are deducted automatically; don't add them here.",
    )
    quantity = models.PositiveIntegerField(default=1)
    cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Labour / external cost")
    performed_at = models.DateTimeField(default=timezone.now)
    page_count = models.PositiveBigIntegerField(null=True, blank=True, help_text="Printer page count at the time (filled in automatically)")
    technician = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="service_records")
    automatic = models.BooleanField(default=False, editable=False, help_text="Created by the poller")
    stock_movement = models.OneToOneField(StockMovement, on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="service_record")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-performed_at"]

    def __str__(self):
        return f"{self.performed_at:%Y-%m-%d} {self.printer} — {self.title}"

    def save(self, *args, **kwargs):
        creating = self.pk is None
        if creating and self.page_count is None:
            self.page_count = self.printer.total_page_count
        with transaction.atomic():
            if creating and self.part_id and not self.stock_movement_id:
                self.stock_movement = StockMovement.objects.create(
                    item_id=self.part_id, change=-self.quantity, reason=StockMovement.Reason.USED_IN_SERVICE,
                    printer=self.printer, note=self.title[:255], created_by=self.technician,
                )
            super().save(*args, **kwargs)
