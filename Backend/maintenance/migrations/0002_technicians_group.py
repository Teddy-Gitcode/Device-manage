from django.contrib.auth.management import create_permissions
from django.db import migrations

# What a technician can do in the admin: log service work, manage stock, look up printers.
PERMS = {
    ("maintenance", "servicerecord"): ("add", "change", "view"),
    ("maintenance", "stockitem"): ("add", "change", "view"),
    ("maintenance", "stockmovement"): ("add", "view"),
    ("devices", "printer"): ("view",),
    ("devices", "consumable"): ("view", "change"),  # change: set a part number the poller can't read
}


def create_group(apps, schema_editor):
    for app_config in apps.get_app_configs():
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    group, _ = Group.objects.get_or_create(name="Technicians")
    for (app, model), actions in PERMS.items():
        for action in actions:
            group.permissions.add(Permission.objects.get(content_type__app_label=app, codename=f"{action}_{model}"))


def remove_group(apps, schema_editor):
    apps.get_model("auth", "Group").objects.filter(name="Technicians").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("maintenance", "0001_initial"),
        ("devices", "0021_printer_errors_and_counters"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    operations = [migrations.RunPython(create_group, remove_group)]
