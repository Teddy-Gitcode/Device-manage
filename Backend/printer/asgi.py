"""
ASGI config for printer project.

It exposes the ASGI callable as a module-level variable named ``application``.
The Docker backend runs the WSGI app under gunicorn; this is kept for ASGI servers.
"""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "printer.settings")

application = get_asgi_application()
