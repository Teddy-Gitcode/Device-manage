from django.test import TestCase

from .models import Consumable, Printer, PrinterLog, SupplyLevel
from .signals import update_consumables_from_log


class UpdateConsumablesFromLogTests(TestCase):
    def setUp(self):
        self.printer = Printer.objects.create(ip_address="10.0.0.5", name="Test printer")

    def _log_with_supply(self, level):
        log = PrinterLog.objects.create(printer=self.printer, status="Idle")
        SupplyLevel.objects.create(log=log, name="Black Toner", category="Toner", level_percent=level)
        return log

    def test_new_consumable_gets_installed_at(self):
        log = self._log_with_supply(80)
        update_consumables_from_log(PrinterLog, log, created=True)

        consumable = Consumable.objects.get(printer=self.printer, name="Black Toner")
        self.assertEqual(consumable.level_percent, 80)
        self.assertIsNotNone(consumable.installed_at)

    def test_existing_consumable_is_updated(self):
        update_consumables_from_log(PrinterLog, self._log_with_supply(80), created=True)
        update_consumables_from_log(PrinterLog, self._log_with_supply(60), created=True)

        consumable = Consumable.objects.get(printer=self.printer, name="Black Toner")
        self.assertEqual(consumable.level_percent, 60)
