"""
URL routing for the devices API.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    PrinterViewSet,
    PrinterLogViewSet,
    PrinterDailyStatViewSet,
    ConsumableViewSet,
    PrintJobViewSet,
    AlertConfigView,
)

router = DefaultRouter()
router.register(r"printers",    PrinterViewSet,        basename="printer")
router.register(r"logs",        PrinterLogViewSet,     basename="printerlog")
router.register(r"daily-stats", PrinterDailyStatViewSet, basename="printerdailystat")
router.register(r"consumables", ConsumableViewSet,     basename="consumable")
router.register(r"print-jobs",  PrintJobViewSet,       basename="printjob")

urlpatterns = [
    path("", include(router.urls)),
    path("settings/alert/", AlertConfigView.as_view(), name="alert-config"),
]
