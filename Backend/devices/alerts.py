"""
Email alert helpers for printer monitoring.

Sends alerts via Gmail SMTP (Django's built-in EmailBackend) when:
- A printer has been unreachable for > 60s (cool-off period)
- A supply level drops below ALERT_LOW_TONER_THRESHOLD (default 10%)

Deduplication: uses Redis keys with 24h TTL to avoid sending repeated
alerts for the same event within a single day.
"""
import logging
import os
from datetime import datetime

import redis as redis_lib
from django.conf import settings
from django.core.mail import send_mail
from django.core.mail.backends.smtp import EmailBackend
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

_redis = None


def _get_redis():
    global _redis
    if _redis is None:
        _redis = redis_lib.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))
    return _redis


def _dedup_key_clear(key: str):
    """Remove a dedup key so a new alert can be sent (e.g. on recovery)."""
    try:
        _get_redis().delete(key)
    except Exception:
        pass


def _should_send(key: str, ttl_seconds: int = 86400) -> bool:
    """
    Returns True (and sets the key) if no alert has been sent for this key
    within ttl_seconds. Returns False if the key already exists.
    """
    try:
        r = _get_redis()
        if r.exists(key):
            return False
        r.setex(key, ttl_seconds, "1")
        return True
    except Exception as e:
        # Redis unavailable — allow sending so we don't silently drop alerts
        logger.warning(f"Redis unavailable for alert dedup: {e}")
        return True


def _recipients():
    try:
        from .models import AlertConfig
        return AlertConfig.get().recipient_list()
    except Exception:
        return getattr(settings, "ALERT_EMAIL_RECIPIENTS", [])


def _from_email():
    try:
        from .models import AlertConfig
        v = AlertConfig.get().from_email
        return v or settings.DEFAULT_FROM_EMAIL
    except Exception:
        return settings.DEFAULT_FROM_EMAIL


def _smtp_connection():
    """Return an explicit SMTP connection built from DB credentials, or None to use default."""
    try:
        from .models import AlertConfig
        cfg = AlertConfig.get()
        if cfg.smtp_user and cfg.smtp_password:
            return EmailBackend(
                host=getattr(settings, 'EMAIL_HOST', 'smtp.gmail.com'),
                port=getattr(settings, 'EMAIL_PORT', 587),
                username=cfg.smtp_user,
                password=cfg.smtp_password,
                use_tls=getattr(settings, 'EMAIL_USE_TLS', True),
                fail_silently=False,
            )
    except Exception as e:
        logger.warning(f"Could not build SMTP connection from DB: {e}")
    return None


# ============================================================
# Public alert functions
# ============================================================

def send_printer_down_alert(printer_name: str, ip: str, elapsed_seconds: float):
    """Send a CRITICAL email when a printer has been down for > cool-off period."""
    recipients = _recipients()
    if not recipients:
        logger.debug("ALERT_EMAIL_RECIPIENTS not set — skipping down alert")
        return

    key = f"alert:down:{ip}"
    if not _should_send(key, ttl_seconds=3600):  # 1h dedup for down alerts
        logger.debug(f"Down alert for {ip} already sent within 1h, skipping")
        return

    try:
        ctx = {
            'printer_name':   printer_name,
            'ip':             ip,
            'elapsed_seconds': elapsed_seconds,
            'detected_at':    datetime.now().strftime('%d %b %Y, %H:%M:%S'),
        }
        html_body  = render_to_string('devices/emails/printer_down.html', ctx)
        plain_body = (
            f"Printer '{printer_name}' ({ip}) has been unreachable "
            f"for {elapsed_seconds:.0f} seconds.\n\n"
            f"Please investigate immediately.\n\n-- Device Monitor"
        )
        send_mail(
            subject=f"[CRITICAL] Printer Down: {printer_name} ({ip})",
            message=plain_body,
            html_message=html_body,
            from_email=_from_email(),
            recipient_list=recipients,
            fail_silently=False,
            connection=_smtp_connection(),
        )
        logger.info(f"Down alert sent for {ip} → {recipients}")
    except Exception as e:
        logger.error(f"Failed to send down alert for {ip}: {e}")


def clear_printer_down_alert(ip: str):
    """Call this when a printer recovers so the next outage sends a fresh alert."""
    _dedup_key_clear(f"alert:down:{ip}")


def send_low_toner_alert(printer_name: str, ip: str, supply_name: str, level_percent: int):
    """Send a WARNING email when a supply level drops below threshold."""
    recipients = _recipients()
    if not recipients:
        logger.debug("ALERT_EMAIL_RECIPIENTS not set — skipping toner alert")
        return

    # Deduplicate per printer+supply per 24 hours
    key = f"alert:toner:{ip}:{supply_name}"
    if not _should_send(key, ttl_seconds=86400):
        logger.debug(f"Toner alert for {ip}/{supply_name} already sent today, skipping")
        return

    try:
        threshold = getattr(settings, "ALERT_LOW_TONER_THRESHOLD", 10)
        ctx = {
            'printer_name': printer_name,
            'ip':           ip,
            'supply_name':  supply_name,
            'level_percent': level_percent,
            'threshold':    threshold,
            'detected_at':  datetime.now().strftime('%d %b %Y, %H:%M:%S'),
        }
        html_body  = render_to_string('devices/emails/low_toner.html', ctx)
        plain_body = (
            f"Printer '{printer_name}' ({ip}) has a low supply level:\n\n"
            f"  Supply    : {supply_name}\n"
            f"  Level     : {level_percent}%\n"
            f"  Threshold : {threshold}%\n\n"
            f"Please arrange a replacement soon.\n\n-- Device Monitor"
        )
        send_mail(
            subject=f"[WARNING] Low Supply: {printer_name} — {supply_name} at {level_percent}%",
            message=plain_body,
            html_message=html_body,
            from_email=_from_email(),
            recipient_list=recipients,
            fail_silently=False,
            connection=_smtp_connection(),
        )
        logger.info(f"Toner alert sent for {ip} ({supply_name} {level_percent}%) → {recipients}")
    except Exception as e:
        logger.error(f"Failed to send toner alert for {ip}/{supply_name}: {e}")


def send_low_stock_alert(part_number: str, description: str, quantity: int, reorder_level: int):
    """Email when an automatic install drops a part to its reorder level (once per day per part)."""
    recipients = _recipients()
    if not recipients:
        logger.debug("No alert recipients — skipping low stock alert")
        return
    if not _should_send(f"alert:stock:{part_number}:{quantity}", ttl_seconds=86400):
        return
    try:
        send_mail(
            subject=f"[STOCK] {part_number}: {quantity} left",
            message=(
                f"{part_number} ({description}) is down to {quantity} on hand "
                f"(reorder level {reorder_level}).\n\nPlease reorder.\n\n-- Device Monitor"
            ),
            from_email=_from_email(),
            recipient_list=recipients,
            fail_silently=False,
            connection=_smtp_connection(),
        )
        logger.info(f"Low stock alert sent for {part_number} → {recipients}")
    except Exception as e:
        logger.error(f"Failed to send low stock alert for {part_number}: {e}")
