"""
Serves the single-page dashboard (frontend/printer-dashboard.html).

The file is returned byte for byte and never goes through Django's template
engine: its JavaScript contains "${{", which the template parser would choke on.
"""
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_safe

DASHBOARD_FILE = Path(settings.BASE_DIR) / "frontend" / "printer-dashboard.html"


@require_safe
@ensure_csrf_cookie
def dashboard(request):
    """Return the dashboard HTML and set the csrftoken cookie its fetch() calls send back."""
    return HttpResponse(DASHBOARD_FILE.read_bytes(), content_type="text/html; charset=utf-8")
