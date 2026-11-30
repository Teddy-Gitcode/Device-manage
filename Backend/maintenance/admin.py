from django.contrib import admin
from django.db.models import Q
from django.utils.html import format_html

from devices.models import Consumable
from .models import ServiceRecord, StockItem, StockMovement


class MovementInline(admin.TabularInline):
    """Stock history on the item page; past rows are read-only, a blank row books a new one."""
    model = StockMovement
    extra = 1
    fields = ("created_at", "change", "reason", "printer", "note", "automatic", "created_by")
    readonly_fields = ("automatic", "created_by")
    can_delete = False
    ordering = ("-created_at",)

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(StockItem)
class StockItemAdmin(admin.ModelAdmin):
    list_display = ("part_number", "description", "category", "color", "on_hand", "reorder_level", "used_in", "storage_location")
    list_filter = ("category",)
    search_fields = ("part_number", "description", "storage_location")
    readonly_fields = ("quantity", "used_in", "created_at", "updated_at")
    fields = ("part_number", "description", "category", "color", "quantity", "reorder_level",
              "unit_cost", "storage_location", "notes", "used_in", "created_at", "updated_at")
    inlines = [MovementInline]

    @admin.display(description="On hand", ordering="quantity")
    def on_hand(self, obj):
        if obj.is_low:
            return format_html('<strong style="color:#b42318">{} · reorder</strong>', obj.quantity)
        return obj.quantity

    @admin.display(description="Used in")
    def used_in(self, obj):
        printers = (Consumable.objects
                    .filter(Q(part_number__iexact=obj.part_number) | Q(name__icontains=obj.part_number))
                    .values_list("printer__name", "printer__ip_address").distinct())
        return ", ".join(name or ip for name, ip in printers) or "—"

    def save_formset(self, request, form, formset, change):
        for movement in formset.save(commit=False):
            if movement.pk is None:
                movement.created_by = request.user
            movement.save()


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("created_at", "item", "change", "reason", "printer", "automatic", "created_by", "note")
    list_filter = ("reason", "automatic", "item__category")
    search_fields = ("item__part_number", "note", "printer__name", "printer__ip_address")
    date_hierarchy = "created_at"
    autocomplete_fields = ("item",)
    fields = ("item", "change", "reason", "printer", "note", "created_at")

    def get_readonly_fields(self, request, obj=None):
        # Booked movements are history: fix mistakes with an adjustment, not an edit.
        return self.fields if obj else ()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(ServiceRecord)
class ServiceRecordAdmin(admin.ModelAdmin):
    list_display = ("performed_at", "printer", "kind", "title", "part", "technician", "automatic")
    list_filter = ("kind", "automatic", "printer")
    search_fields = ("title", "notes", "printer__name", "printer__ip_address", "part__part_number")
    date_hierarchy = "performed_at"
    autocomplete_fields = ("part",)
    readonly_fields = ("automatic", "page_count", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("printer", "kind", "title", "notes", "performed_at", "technician")}),
        ("Parts & cost", {"fields": ("part", "quantity", "cost")}),
        ("Recorded", {"fields": ("page_count", "automatic", "created_at", "updated_at")}),
    )

    def get_readonly_fields(self, request, obj=None):
        # The part was deducted when the record was created; changing it later would desync stock.
        if obj:
            return self.readonly_fields + ("part", "quantity")
        return self.readonly_fields

    def get_changeform_initial_data(self, request):
        return {"technician": request.user.pk, **super().get_changeform_initial_data(request)}


class ServiceRecordInline(admin.TabularInline):
    """Recent service history on the printer page."""
    model = ServiceRecord
    extra = 0
    fields = ("performed_at", "kind", "title", "part", "technician", "automatic")
    readonly_fields = fields
    can_delete = False
    show_change_link = True
    ordering = ("-performed_at",)

    def has_add_permission(self, request, obj=None):
        return False
