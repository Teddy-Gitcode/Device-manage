"""
Celery tasks for device discovery and SNMP polling.

This module implements enterprise-grade network printer monitoring with:
- Asynchronous SNMP polling using asyncio for high concurrency
- Robust error handling with timeouts and retries
- SRE best practices: latency measurement, saturation monitoring, actionable alerting
- Comprehensive logging for troubleshooting
- Database updates with atomic transactions

Author: Network Operations Team
Last Updated: 2026-02-27
"""
import asyncio
import logging
import os
import time
from decimal import Decimal
from typing import Optional, Dict, List, Tuple

from celery import shared_task
from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer
from django.utils import timezone
from django.db import transaction
from pysnmp.hlapi.v3arch.asyncio import (
    SnmpEngine,
    CommunityData,
    UdpTransportTarget,
    ContextData,
    ObjectType,
    ObjectIdentity,
    get_cmd,
    walk_cmd,
)

from .models import Printer, PrinterLog, PrinterDailyStat, SupplyLevel, Consumable
from .alerts import send_printer_down_alert, send_low_toner_alert, clear_printer_down_alert

logger = logging.getLogger(__name__)

# ============================================================================
# SNMP OID DEFINITIONS (Standard Printer MIB)
# ============================================================================

class PrinterOIDs:
    """
    Standard SNMP OIDs for printer monitoring.
    Reference: RFC 3805 (Printer MIB v2), RFC 2790 (Host Resources MIB)
    """
    
    # Device Status & Health
    PRINTER_STATUS = "1.3.6.1.2.1.25.3.5.1.1.1.1"      # hrPrinterStatus
    DEVICE_STATUS = "1.3.6.1.2.1.25.3.2.1.5.1"         # hrDeviceStatus
    CONSOLE_DISPLAY = "1.3.6.1.2.1.43.16.5.1.2.1.1"    # prtConsoleDisplayBufferText
    
    # Page Counters
    PAGE_COUNT = "1.3.6.1.2.1.43.10.2.1.4.1.1"         # prtMarkerLifeCount
    
    # Supply Levels (Toner, Drum, etc.)
    SUPPLY_DESCRIPTION = "1.3.6.1.2.1.43.11.1.1.6"     # prtMarkerSuppliesDescription
    SUPPLY_MAX_CAPACITY = "1.3.6.1.2.1.43.11.1.1.8"    # prtMarkerSuppliesMaxCapacity
    SUPPLY_CURRENT_LEVEL = "1.3.6.1.2.1.43.11.1.1.9"   # prtMarkerSuppliesLevel
    SUPPLY_TYPE = "1.3.6.1.2.1.43.11.1.1.4"            # prtMarkerSuppliesType
    SUPPLY_CLASS = "1.3.6.1.2.1.43.11.1.1.3"           # prtMarkerSuppliesClass
    
    # System Information
    SYS_UPTIME = "1.3.6.1.2.1.1.3.0"                   # sysUpTime (hundredths of seconds)
    SYS_DESCR = "1.3.6.1.2.1.1.1.0"                    # sysDescr (model description)
    SYS_NAME = "1.3.6.1.2.1.1.5.0"                     # sysName (hostname)
    SYS_LOCATION = "1.3.6.1.2.1.1.6.0"                 # sysLocation
    
    # Paper Jams & Errors
    INPUT_JAMS = "1.3.6.1.2.1.43.8.2.1.12.1.1"         # prtInputHrJams
    OUTPUT_JAMS = "1.3.6.1.2.1.43.9.2.1.8.1.1"         # prtOutputHrJams
    
    # Alert Table (for error messages)
    ALERT_DESCRIPTION = "1.3.6.1.2.1.43.18.1.1.8"      # prtAlertDescription
    ALERT_CODE = "1.3.6.1.2.1.43.18.1.1.5"             # prtAlertCode
    
    # Paper Trays
    INPUT_NAME = "1.3.6.1.2.1.43.8.2.1.13"             # prtInputName
    INPUT_CAPACITY = "1.3.6.1.2.1.43.8.2.1.9"          # prtInputMaxCapacity
    INPUT_CURRENT = "1.3.6.1.2.1.43.8.2.1.10"          # prtInputCurrentLevel
    INPUT_STATUS = "1.3.6.1.2.1.43.8.2.1.11"

    # hrPrinterDetectedErrorState: bit string, bit 0 = most significant bit of the first byte
    ERROR_STATE = "1.3.6.1.2.1.25.3.5.1.2.1"
    ERROR_STATE_BITS = (
        "low_paper", "no_paper", "low_toner", "no_toner", "door_open", "jammed", "offline",
        "service_requested", "input_tray_missing", "output_tray_missing", "marker_supply_missing",
        "output_near_full", "output_full", "input_tray_empty", "overdue_preventive_maintenance",
    )

    # KYOCERA private MIB counters. Function index: 1 print, 2 copy, 3 fax, 4 other.
    # FUNCTION_PAGES.<fn> = pages output; FUNCTION_COLOR_PAGES.<fn>.<mode> splits them,
    # mode 1 = black & white, 2 = full colour (absent on mono models); SCANS.<n> = scan counts.
    KYOCERA_COUNTERS = "1.3.6.1.4.1.1347.42.3.1"
    KYOCERA_FUNCTION_PAGES = "1.3.6.1.4.1.1347.42.3.1.1.1.1."
    KYOCERA_FUNCTION_COLOR_PAGES = "1.3.6.1.4.1.1347.42.3.1.2.1.1."
    KYOCERA_SCANS = "1.3.6.1.4.1.1347.42.3.1.3.1.1."           # prtInputStatus

    # Status Code Mappings
    PRINTER_STATUS_MAP = {
        1: "Other",
        2: "Sleeping",  # hrPrinterStatus=2 (unknown) used by HP/Kyocera/Lexmark during power-save
        3: "Idle",
        4: "Printing",
        5: "Warming Up",
    }
    
    DEVICE_HEALTH_MAP = {
        1: "Unknown",
        2: "Running",
        3: "Warning",
        4: "Testing",
        5: "Down",
    }


# ============================================================================
# CONFIGURATION
# ============================================================================

SUBNET_PREFIX = os.environ.get("SUBNET_PREFIX", "192.168")
SNMP_COMMUNITY = os.environ.get("SNMP_COMMUNITY", "public")
SNMP_TIMEOUT = float(os.environ.get("SNMP_TIMEOUT", "3.0"))  # 3 seconds
SNMP_RETRIES = int(os.environ.get("SNMP_RETRIES", "1"))
SCAN_TIMEOUT = 0.5  # Fast timeout for discovery
CONCURRENT_LIMIT = 50  # Max concurrent SNMP requests (polling uses POLL_CONCURRENT_LIMIT)
COOL_OFF_SECONDS = 60  # SRE actionable alerting: suppress Down alerts for 60s

# Keywords for classifying active alert messages from the printer's SNMP alert table
JAM_KEYWORDS   = ("jam", "paper feed", "media jam", "paper path", "paper misfeed")
COVER_KEYWORDS = ("cover open", "door open", "cover is open", "door is open", "front cover", "rear cover", "side cover")

# Discovery: limit scope and concurrency to reduce resource use
# DISCOVERY_RANGES: comma-separated /24 prefixes, e.g. "192.168.10,192.168.11" (only those subnets)
# If unset, scans full SUBNET_PREFIX.0.0/16 (e.g. 192.168.x.x)
DISCOVERY_RANGES_RAW = os.environ.get("DISCOVERY_RANGES", "").strip()
DISCOVERY_CONCURRENT_LIMIT = int(os.environ.get("DISCOVERY_CONCURRENT_LIMIT", "20"))

# Polling: reduce DB and SNMP load
POLL_CONCURRENT_LIMIT = int(os.environ.get("POLL_CONCURRENT_LIMIT", "10"))
LOG_MIN_INTERVAL_SECONDS = int(os.environ.get("LOG_MIN_INTERVAL_SECONDS", "900"))  # 15 min min between logs when no change
SUPPLY_POLL_INTERVAL_SECONDS = int(os.environ.get("SUPPLY_POLL_INTERVAL_SECONDS", "1800"))  # 30 min between full supply walks


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def _supply_category(name: str) -> str:
    """
    Map supply description to category for better organization.

    Args:
        name: Supply description from SNMP (e.g., "Black Toner Cartridge")

    Returns:
        Category string: "Toner", "Drum Unit", "Maintenance", "Waste Bin"
    """
    description = (name or "").lower()

    if any(keyword in description for keyword in ["waste", "collection", "bin"]):
        return "Waste Bin"

    if any(keyword in description for keyword in ["fuser", "belt", "transfer", "roller", "kit"]):
        return "Maintenance"

    if "drum" in description:
        return "Drum Unit"

    return "Toner"


_SUPPLY_CATEGORY_TO_CONSUMABLE = {
    "Waste Bin": Consumable.Category.WASTE_TONER,
    "Maintenance": Consumable.Category.MAINTENANCE_KIT,
    "Drum Unit": Consumable.Category.DRUM,
    "Toner": Consumable.Category.TONER,
}


def _supply_color(name: str) -> Optional[str]:
    """Infer toner color from supply name."""
    n = (name or "").lower()
    if any(k in n for k in ("black", " bk", "-bk")):
        return "Black"
    if "cyan" in n:
        return "Cyan"
    if "magenta" in n:
        return "Magenta"
    if "yellow" in n:
        return "Yellow"
    return None


async def _get_snmp_value(
    snmp_engine: SnmpEngine,
    ip: str,
    oid: str,
    timeout: Optional[float] = None,
    retries: Optional[int] = None,
    raw: bool = False,
):
    """
    Fetch a single SNMP value asynchronously.
    
    Args:
        snmp_engine: PySNMP engine instance
        ip: Target IP address
        oid: SNMP OID to query
        timeout: Request timeout in seconds (default: SNMP_TIMEOUT)
        retries: Number of retries (default: SNMP_RETRIES)
        raw: Return the value's bytes (for binary OCTET STRINGs such as bit masks)
    
    Returns:
        String (or bytes when raw) value from SNMP response, or None if failed
    """
    timeout = timeout if timeout is not None else SNMP_TIMEOUT
    retries = retries if retries is not None else SNMP_RETRIES
    
    try:
        target = await UdpTransportTarget.create((ip, 161), timeout=timeout, retries=retries)
        error_indication, error_status, _, var_binds = await get_cmd(
            snmp_engine,
            CommunityData(SNMP_COMMUNITY, mpModel=0),
            target,
            ContextData(),
            ObjectType(ObjectIdentity(oid)),
        )
        
        if error_indication:
            logger.debug(f"SNMP error for {ip} OID {oid}: {error_indication}")
            return None
        
        if error_status:
            logger.debug(f"SNMP error status for {ip} OID {oid}: {error_status}")
            return None
        
        if var_binds:
            value = var_binds[0][1]
            if raw:
                return bytes(value.asOctets()) if hasattr(value, "asOctets") else None
            return str(value).replace("\x00", "")  # Postgres rejects NUL
        
    except asyncio.TimeoutError:
        logger.warning(f"SNMP timeout for {ip} OID {oid} after {timeout}s")
    except Exception as e:
        logger.debug(f"SNMP exception for {ip} OID {oid}: {e}")
    
    return None


def _decode_error_state(octets: Optional[bytes]) -> List[str]:
    """Names of the bits set in an hrPrinterDetectedErrorState value."""
    flags = []
    for i, name in enumerate(PrinterOIDs.ERROR_STATE_BITS):
        byte = i // 8
        if octets and byte < len(octets) and octets[byte] & (0x80 >> (i % 8)):
            flags.append(name)
    return flags


async def _fetch_kyocera_counters(snmp_engine: SnmpEngine, ip: str) -> Dict[str, Optional[int]]:
    """Lifetime print/copy/fax/scan and mono/colour counters from a Kyocera; {} if not reported."""
    rows = await _walk_snmp_table(snmp_engine, ip, PrinterOIDs.KYOCERA_COUNTERS)
    values: Dict[str, int] = {}
    for oid, val in rows:
        try:
            values[oid] = int(val)
        except (TypeError, ValueError):
            pass
    if not values:
        return {}

    def pages(fn: int) -> Optional[int]:
        return values.get(f"{PrinterOIDs.KYOCERA_FUNCTION_PAGES}{fn}")

    def split(mode: int) -> Optional[int]:
        found = [values.get(f"{PrinterOIDs.KYOCERA_FUNCTION_COLOR_PAGES}{fn}.{mode}") for fn in (1, 2, 3, 4)]
        found = [v for v in found if v is not None]
        return sum(found) if found else None

    scans = [v for k, v in values.items() if k.startswith(PrinterOIDs.KYOCERA_SCANS)]
    output = [pages(fn) for fn in (1, 2, 3, 4) if pages(fn) is not None]
    mono, color = split(1), split(2)
    if mono is None and output:
        # Mono models have no colour split: everything they output is black & white.
        mono, color = sum(output), 0
    return {
        "pages_printed": pages(1),
        "pages_copied": pages(2),
        "pages_faxed": pages(3),
        "pages_mono": mono,
        "pages_color": color,
        "scans_total": sum(scans) if scans else None,
    }


async def _walk_snmp_table(
    snmp_engine: SnmpEngine,
    ip: str,
    oid: str,
    timeout: Optional[float] = None
) -> List[Tuple[str, str]]:
    """
    Walk an SNMP table and return all OID/value pairs.
    
    Args:
        snmp_engine: PySNMP engine instance
        ip: Target IP address
        oid: Base OID to walk
        timeout: Request timeout in seconds
    
    Returns:
        List of (oid, value) tuples
    """
    timeout = timeout if timeout is not None else SNMP_TIMEOUT
    results = []
    
    try:
        target = await UdpTransportTarget.create((ip, 161), timeout=timeout, retries=1)
        iterator = walk_cmd(
            snmp_engine,
            CommunityData(SNMP_COMMUNITY, mpModel=0),
            target,
            ContextData(),
            ObjectType(ObjectIdentity(oid)),
            lexicographicMode=False,
        )
        
        async for error_indication, error_status, _, var_binds in iterator:
            if error_indication or error_status:
                break
            
            for var_bind in var_binds:
                oid_str = str(var_bind[0])
                value = str(var_bind[1]).replace("\x00", "")  # Postgres rejects NUL
                results.append((oid_str, value))
        
    except Exception as e:
        logger.debug(f"SNMP walk failed for {ip} OID {oid}: {e}")
    
    return results


# ============================================================================
# DISCOVERY TASK
# ============================================================================

async def _check_host(semaphore, snmp_engine: SnmpEngine, ip: str) -> None:
    """
    Check if IP is a printer and add to database if new.
    
    Args:
        semaphore: Asyncio semaphore for concurrency control
        snmp_engine: PySNMP engine instance
        ip: IP address to check
    """
    async with semaphore:
        # Quick check: Does device respond to SNMP?
        model_desc = await _get_snmp_value(
            snmp_engine, ip, PrinterOIDs.SYS_DESCR, timeout=SCAN_TIMEOUT, retries=0
        )
        if not model_desc:
            return
        
        # Verify it's a printer (has page count OID)
        page_check = await _get_snmp_value(
            snmp_engine, ip, PrinterOIDs.PAGE_COUNT, timeout=SCAN_TIMEOUT, retries=0
        )
        if not page_check:
            return
        
        # Get additional info
        sys_name = await _get_snmp_value(
            snmp_engine, ip, PrinterOIDs.SYS_NAME, timeout=SCAN_TIMEOUT, retries=0
        ) or f"Printer {ip}"
        
        sys_location = await _get_snmp_value(
            snmp_engine, ip, PrinterOIDs.SYS_LOCATION, timeout=SCAN_TIMEOUT, retries=0
        ) or "Auto-Discovered"
        
        # Clean up model description
        clean_model = model_desc.split(",")[0][:50]
        
        # Create or get printer record
        printer, created = await sync_to_async(Printer.objects.get_or_create)(
            ip_address=ip,
            defaults={
                "name": sys_name[:100],
                "model_name": clean_model,
                "location": sys_location[:255],
                "sys_name": sys_name[:255],
                "active": True,
            },
        )
        
        if created:
            logger.info(f"✓ Discovered new printer: {ip} ({clean_model})")
        else:
            logger.debug(f"Printer already exists: {ip}")


def _discovery_ip_list() -> List[str]:
    """Build list of IPs to scan from DISCOVERY_RANGES or SUBNET_PREFIX."""
    if DISCOVERY_RANGES_RAW:
        # e.g. "192.168.10,192.168.11" -> scan 192.168.10.1-254, 192.168.11.1-254
        ips = []
        for part in DISCOVERY_RANGES_RAW.split(","):
            prefix = part.strip()
            if not prefix:
                continue
            for fourth in range(1, 255):
                ips.append(f"{prefix}.{fourth}")
        return ips
    # Full /16: SUBNET_PREFIX.0.0 - 255.255
    return [
        f"{SUBNET_PREFIX}.{t}.{f}"
        for t in range(0, 256)
        for f in range(1, 255)
    ]


async def _run_discovery() -> int:
    """
    Run subnet discovery to find new printers.
    Uses DISCOVERY_RANGES (optional) and DISCOVERY_CONCURRENT_LIMIT for resource control.
    Returns:
        Number of IPs scanned
    """
    ip_list = _discovery_ip_list()
    logger.info(f"Starting discovery: {len(ip_list)} IPs (concurrency={DISCOVERY_CONCURRENT_LIMIT})")
    snmp_engine = SnmpEngine()
    semaphore = asyncio.Semaphore(DISCOVERY_CONCURRENT_LIMIT)
    tasks = [_check_host(semaphore, snmp_engine, ip) for ip in ip_list]
    await asyncio.gather(*tasks, return_exceptions=True)
    snmp_engine.close_dispatcher()
    logger.info(f"Discovery scan complete. Scanned {len(tasks)} IPs.")
    return len(tasks)


@shared_task(name="devices.discover_printers", bind=True, max_retries=3)
def discover_printers(self) -> str:
    """
    Celery task: Scan the subnet for SNMP-enabled printers.
    
    This task:
    1. Scans the configured SUBNET_PREFIX (e.g., 192.168.x.x)
    2. Checks each IP for SNMP printer responses
    3. Creates new Printer records for discovered devices
    4. Chains poll_all_active_printers to get immediate status
    
    Scheduled: Daily at 2 AM (see CELERY_BEAT_SCHEDULE in settings.py)
    
    Returns:
        Success message with scan statistics
    """
    logger.info("=" * 80)
    logger.info("TASK: discover_printers - Starting printer discovery")
    logger.info("=" * 80)
    
    try:
        start_time = time.time()
        ip_count = asyncio.run(_run_discovery())
        elapsed = time.time() - start_time
        
        # Chain polling task to get status of new printers
        poll_all_active_printers.delay()
        
        message = f"Discovery complete. Scanned {ip_count} IPs in {elapsed:.1f}s."
        logger.info(message)
        return message
        
    except Exception as e:
        logger.exception(f"Discovery task failed: {e}")
        # Retry with exponential backoff
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


# ============================================================================
# POLLING TASK
# ============================================================================

async def _poll_single_printer(snmp_engine: SnmpEngine, printer: Printer, force_supply_walk: bool = False) -> Dict:
    """
    Poll a single printer via SNMP and update database.
    
    This function implements comprehensive printer monitoring:
    - Measures SNMP response latency (SRE: Latency signal)
    - Checks device status and health
    - Monitors supply levels (SRE: Saturation signal)
    - Implements 60s cool-off for Down alerts (SRE: Actionable alerting)
    - Updates Printer model, creates PrinterLog, updates DailyStat
    - Broadcasts status changes via WebSocket (optional)
    
    Args:
        snmp_engine: PySNMP engine instance
        printer: Printer model instance
    
    Returns:
        Dictionary with polling results and statistics
    """
    ip = printer.ip_address
    now = timezone.now()
    result = {
        "ip": ip,
        "success": False,
        "latency_ms": 0,
        "status": "unknown",
        "error": None,
    }
    
    logger.debug(f"Polling printer: {ip} ({printer.name})")
    
    # ========================================================================
    # STEP 1: Measure Latency & Fetch Core OIDs
    # ========================================================================
    
    t0 = time.perf_counter()
    
    try:
        # Fetch all core OIDs concurrently
        status_val, page_val, health_val, toner_val, uptime_val, console_val, jam_val, error_val = await asyncio.gather(
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.PRINTER_STATUS),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.PAGE_COUNT),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.DEVICE_STATUS),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.SUPPLY_CURRENT_LEVEL),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.SYS_UPTIME),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.CONSOLE_DISPLAY),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.INPUT_JAMS),
            _get_snmp_value(snmp_engine, ip, PrinterOIDs.ERROR_STATE, raw=True),
            return_exceptions=True
        )
        
        latency_ms = int((time.perf_counter() - t0) * 1000)
        result["latency_ms"] = latency_ms
        
        # Check if printer is offline (no response to any OID)
        if all(v is None or isinstance(v, Exception) for v in [status_val, page_val, health_val]):
            logger.warning(f"Printer {ip} is OFFLINE (no SNMP response)")
            result["status"] = "offline"
            result["error"] = "No SNMP response"

            # Mark printer as Down and clear current_status
            printer.last_polled_at = now
            printer.device_health = Printer.DeviceHealth.DOWN
            printer.current_status = None
            await sync_to_async(printer.save)(
                update_fields=["last_polled_at", "device_health", "current_status"]
            )

            # Create OFFLINE log entry
            await sync_to_async(PrinterLog.objects.create)(
                printer=printer,
                status="Offline",
                event_type=PrinterLog.EventType.OFFLINE,
                console_display="Device not responding to SNMP",
            )

            return result
        
    except asyncio.TimeoutError:
        logger.warning(f"Printer {ip} timed out after {SNMP_TIMEOUT}s")
        result["status"] = "timeout"
        result["error"] = f"Timeout after {SNMP_TIMEOUT}s"

        # Mark printer as Down
        printer.last_polled_at = now
        printer.device_health = Printer.DeviceHealth.DOWN
        printer.current_status = None
        await sync_to_async(printer.save)(
            update_fields=["last_polled_at", "device_health", "current_status"]
        )

        # Create OFFLINE log entry
        await sync_to_async(PrinterLog.objects.create)(
            printer=printer,
            status="Offline",
            event_type=PrinterLog.EventType.OFFLINE,
            console_display=f"SNMP timeout after {SNMP_TIMEOUT}s",
        )

        return result
    
    except Exception as e:
        logger.error(f"Unexpected error polling {ip}: {e}")
        result["status"] = "error"
        result["error"] = str(e)
        return result
    
    # ========================================================================
    # STEP 2: Parse SNMP Values
    # ========================================================================
    
    current_status = None
    if status_val and not isinstance(status_val, Exception):
        try:
            val = int(status_val)
            if val in PrinterOIDs.PRINTER_STATUS_MAP:
                current_status = val
        except (ValueError, TypeError):
            pass
    
    total_page_count = None
    if page_val and not isinstance(page_val, Exception):
        try:
            total_page_count = int(page_val)
        except (ValueError, TypeError):
            pass
    
    device_health = None
    if health_val and not isinstance(health_val, Exception):
        try:
            val = int(health_val)
            if val in PrinterOIDs.DEVICE_HEALTH_MAP:
                device_health = val
        except (ValueError, TypeError):
            pass
    
    min_supply = None
    if toner_val and not isinstance(toner_val, Exception):
        try:
            val = int(toner_val)
            if 0 <= val <= 100:
                min_supply = val
                if val < 10:
                    logger.warning(f"[Saturation] Printer {ip}: toner {val}% (low)")
        except (ValueError, TypeError):
            pass
    
    system_uptime_sec = None
    uptime_minutes = None
    if uptime_val and not isinstance(uptime_val, Exception):
        try:
            centiseconds = int(uptime_val)
            system_uptime_sec = centiseconds // 100
            uptime_minutes = centiseconds // 6000
        except (ValueError, TypeError):
            pass
    
    console_display = None
    if console_val and not isinstance(console_val, Exception):
        console_display = str(console_val)[:255]

    # Parse jam count
    jam_total = None
    if jam_val and not isinstance(jam_val, Exception):
        try:
            jam_total = int(jam_val)
        except (ValueError, TypeError):
            pass

    # Detect sleep/power-save via console display text for printers that don't
    # report hrPrinterStatus=2 but show sleep text on their display panel.
    _SLEEP_KEYWORDS = ("SLEEP", "POWER SAVE", "POWER-SAVE", "ENERGY SAVE", "STANDBY", "HIBERNAT")
    if current_status is None or current_status == 1:  # null or "Other"
        if console_display and any(kw in console_display.upper() for kw in _SLEEP_KEYWORDS):
            current_status = Printer.CurrentStatus.SLEEPING

    # ========================================================================
    # STEP 3: Update Printer Model
    # ========================================================================
    
    update_fields = ["last_polled_at", "last_latency_ms"]
    old_status = printer.current_status
    old_health = printer.device_health
    old_pages = printer.total_page_count
    
    printer.last_polled_at = now
    printer.last_latency_ms = latency_ms

    # Compute jam delta for this poll
    jam_delta = 0
    if jam_total is not None:
        if printer.last_known_jam_total is not None and jam_total >= printer.last_known_jam_total:
            jam_delta = jam_total - printer.last_known_jam_total
        printer.last_known_jam_total = jam_total
        update_fields.append("last_known_jam_total")

    if current_status is not None:
        printer.current_status = current_status
        update_fields.append("current_status")
    
    if total_page_count is not None:
        printer.total_page_count = total_page_count
        update_fields.append("total_page_count")
    
    if device_health is not None:
        printer.device_health = device_health
        update_fields.append("device_health")
    
    if min_supply is not None:
        printer.min_supply_percent = min_supply
        update_fields.append("min_supply_percent")

    # Self-reported error conditions (empty list = none). Skipped if the read failed.
    if isinstance(error_val, bytes):
        error_flags = _decode_error_state(error_val)
        if error_flags != printer.error_flags:
            if error_flags:
                logger.info(f"Printer {ip} reports: {', '.join(error_flags)}")
            printer.error_flags = error_flags
            update_fields.append("error_flags")

    if "kyocera" in (printer.model_name or "").lower():
        try:
            counters = await _fetch_kyocera_counters(snmp_engine, ip)
        except Exception as e:
            logger.debug(f"Kyocera counter walk for {ip} failed: {e}")
            counters = {}
        for field, value in counters.items():
            if value is not None and getattr(printer, field) != value:
                setattr(printer, field, value)
                update_fields.append(field)
    
    # Check if any real-time field changed
    status_changed = (
        (current_status is not None and current_status != old_status)
        or (device_health is not None and device_health != old_health)
        or (total_page_count is not None and total_page_count != old_pages)
    )
    
    # ========================================================================
    # STEP 4: SRE Actionable Alerting (60s Cool-off for Down)
    # ========================================================================
    
    should_send_critical_down = False
    
    if device_health == 5:  # Down
        if printer.alert_triggered_at is None:
            # First time seeing Down status - start cool-off timer
            printer.alert_triggered_at = now
            update_fields.append("alert_triggered_at")
            logger.info(f"Printer {ip} is Down - starting 60s cool-off")
        else:
            # Check if cool-off period has elapsed
            elapsed = (now - printer.alert_triggered_at).total_seconds()
            if elapsed >= COOL_OFF_SECONDS and not printer.is_in_alert_state:
                # Cool-off complete - send critical alert
                printer.is_in_alert_state = True
                update_fields.append("is_in_alert_state")
                should_send_critical_down = True
                logger.critical(f"CRITICAL: Printer {ip} has been Down for {elapsed:.0f}s")
                await sync_to_async(send_printer_down_alert)(
                    printer.name or ip, ip, elapsed
                )
    else:
        # Printer recovered before cool-off - suppress false alarm
        if printer.alert_triggered_at or printer.is_in_alert_state:
            printer.alert_triggered_at = None
            printer.is_in_alert_state = False
            update_fields.extend(["alert_triggered_at", "is_in_alert_state"])
            logger.info(f"Printer {ip} recovered (false alarm suppressed)")
            await sync_to_async(clear_printer_down_alert)(ip)
    
    # Maintenance kit saturation check
    if (
        printer.maintenance_kit_capacity
        and total_page_count is not None
        and printer.maintenance_kit_capacity > 0
    ):
        pct = (total_page_count / printer.maintenance_kit_capacity) * 100
        if pct >= 90:
            logger.warning(f"[Saturation] Printer {ip}: maintenance kit {pct:.0f}% capacity")
    
    await sync_to_async(printer.save)(update_fields=update_fields)
    
    # ========================================================================
    # STEP 5: Update PrinterDailyStat
    # ========================================================================
    
    today = timezone.now().date()
    
    def _update_daily_stat(_jam_delta=jam_delta):
        stat, created = PrinterDailyStat.objects.get_or_create(
            printer=printer,
            date=today,
            defaults={
                "total_pages_printed": 0,
                "pages_printed_today": 0,
                "avg_latency_ms": 0,
                "jam_count": 0,
                "jams_today": 0,
                "cover_opens_today": 0,
            },
        )

        stat_update_fields = ["avg_latency_ms"]

        # Update page count delta
        if total_page_count is not None and old_pages is not None and total_page_count > old_pages:
            delta = total_page_count - old_pages
            stat.total_pages_printed += delta
            stat.pages_printed_today += delta
            stat_update_fields.extend(["total_pages_printed", "pages_printed_today"])

        # Update uptime
        if uptime_minutes is not None:
            stat.uptime_minutes = uptime_minutes
            stat_update_fields.append("uptime_minutes")

        # Accumulate jams (SNMP counter delta)
        if _jam_delta > 0:
            stat.jams_today += _jam_delta
            stat.jam_count  += _jam_delta
            stat_update_fields.extend(["jams_today", "jam_count"])

        # Update average latency (rolling average)
        stat.avg_latency_ms = (stat.avg_latency_ms + latency_ms) // 2

        stat.save(update_fields=list(dict.fromkeys(stat_update_fields)))
    
    await sync_to_async(_update_daily_stat)()
    
    # ========================================================================
    # STEP 6: Create PrinterLog Entry (only when status changed or cadence)
    # ========================================================================
    
    last_log = await sync_to_async(lambda: printer.logs.first())()
    log_interval_ok = (
        last_log is None
        or (now - last_log.timestamp).total_seconds() >= LOG_MIN_INTERVAL_SECONDS
    )
    should_create_log = status_changed or log_interval_ok
    
    log = None
    if should_create_log:
        status_str = "Online"
        event_type = PrinterLog.EventType.STATUS_CHECK
        if device_health == 5:
            status_str = "Offline"
            event_type = PrinterLog.EventType.OFFLINE
        elif device_health == 3:
            status_str = "Warning"
            event_type = PrinterLog.EventType.STATUS_CHECK
        log = await sync_to_async(PrinterLog.objects.create)(
            printer=printer,
            total_pages=total_page_count,
            status=status_str,
            event_type=event_type,
            system_uptime_seconds=system_uptime_sec,
            console_display=console_display,
        )
    
    # ========================================================================
    # STEP 7: Fetch alert table every poll — detect jams / open covers
    # ========================================================================

    channel_layer = get_channel_layer()

    try:
        alert_rows = await _walk_snmp_table(
            snmp_engine, ip, PrinterOIDs.ALERT_DESCRIPTION, timeout=SNMP_TIMEOUT
        )
        current_alerts = [v for _, v in alert_rows if v and v.strip() and v != "No Entry"] if alert_rows else []
    except Exception as e:
        logger.debug(f"Alert table walk for {ip} failed: {e}")
        current_alerts = []

    is_jam        = False
    is_cover_open = False

    if current_alerts:
        is_jam        = any(kw in a.lower() for a in current_alerts for kw in JAM_KEYWORDS)
        is_cover_open = (not is_jam) and any(kw in a.lower() for a in current_alerts for kw in COVER_KEYWORDS)

        if log is not None:
            upd = ["active_alerts"]
            log.active_alerts = current_alerts
            if is_jam:
                log.event_type = PrinterLog.EventType.PAPER_JAM
                log.status = "Paper Jam"
                upd.extend(["event_type", "status"])
            elif is_cover_open:
                log.status = "Cover Open"
                upd.append("status")
            await sync_to_async(log.save)(update_fields=upd)

        if (is_jam or is_cover_open) and channel_layer:
            ws_event = "paper_jam" if is_jam else "cover_open"
            ws_label = "Paper Jam" if is_jam else "Cover Open"
            await channel_layer.group_send(
                "printers_status",
                {
                    "type":            "printer_status_update",
                    "printer_id":      printer.id,
                    "printer_name":    printer.name or ip,
                    "ip_address":      ip,
                    "current_status":  printer.current_status,
                    "device_health":   printer.device_health,
                    "min_supply_percent": printer.min_supply_percent,
                    "total_page_count":   printer.total_page_count,
                    "last_polled_at":  now.isoformat() if now else None,
                    "event":           ws_event,
                    "event_label":     ws_label,
                    "alert_messages":  current_alerts,
                },
            )

    # ── Cover open transition: only count the moment the cover first opens ────
    cover_just_opened = is_cover_open and not printer.last_cover_was_open
    if printer.last_cover_was_open != is_cover_open:
        printer.last_cover_was_open = is_cover_open
        await sync_to_async(printer.save)(update_fields=["last_cover_was_open"])

    if cover_just_opened:
        from django.db.models import F
        await sync_to_async(
            lambda: PrinterDailyStat.objects.filter(printer=printer, date=today).update(
                cover_opens_today=F("cover_opens_today") + 1
            )
        )()

    # ========================================================================
    # STEP 8: Fetch supply levels (every 30 min) + tray walk
    # ========================================================================

    do_supply_walk = False
    if log is not None:
        if force_supply_walk:
            do_supply_walk = True
        else:
            def _should_do_supply_walk():
                recent = timezone.now() - timezone.timedelta(seconds=SUPPLY_POLL_INTERVAL_SECONDS)
                has_recent = PrinterLog.objects.filter(
                    printer=printer
                ).exclude(pk=log.id).filter(
                    supplies__isnull=False
                ).filter(timestamp__gte=recent).exists()
                return not has_recent
            do_supply_walk = await sync_to_async(_should_do_supply_walk)()

    if do_supply_walk and log is not None:
        try:
            supply_rows = await _walk_snmp_table(
                snmp_engine, ip, PrinterOIDs.SUPPLY_DESCRIPTION, timeout=SNMP_TIMEOUT
            )
        
            for desc_oid, name in supply_rows:
                row_index = desc_oid.replace(PrinterOIDs.SUPPLY_DESCRIPTION, "").strip(".")
                if not row_index:
                    continue
                max_val = await _get_snmp_value(
                    snmp_engine, ip, f"{PrinterOIDs.SUPPLY_MAX_CAPACITY}.{row_index}", timeout=SNMP_TIMEOUT
                )
                cur_val = await _get_snmp_value(
                    snmp_engine, ip, f"{PrinterOIDs.SUPPLY_CURRENT_LEVEL}.{row_index}", timeout=SNMP_TIMEOUT
                )
                if max_val is not None and cur_val is not None:
                    try:
                        max_capacity = int(max_val)
                        current_level = int(cur_val)
                        if max_capacity > 0 and current_level >= 0:
                            level_percent = int((current_level / max_capacity) * 100)
                        elif current_level == -3:
                            level_percent = 100
                        else:
                            level_percent = 0
                        level_percent = min(100, max(0, level_percent))
                        category = _supply_category(name)
                        await sync_to_async(SupplyLevel.objects.create)(
                            log=log,
                            name=name[:100],
                            category=category,
                            level_percent=level_percent,
                            max_capacity=max_capacity,
                            current_level=current_level,
                        )
                        # Upsert Consumable so the detail page always has data
                        consumable_category = _SUPPLY_CATEGORY_TO_CONSUMABLE.get(
                            category, Consumable.Category.TONER
                        )
                        def _upsert_consumable(
                            _printer=printer,
                            _name=name[:100],
                            _cat=consumable_category,
                            _color=_supply_color(name),
                            _pct=level_percent,
                            _cur=current_level,
                            _max=max_capacity,
                        ):
                            prev = (Consumable.objects.filter(printer=_printer, name=_name)
                                    .values("level_percent", "current_level").first()) or {}
                            consumable, _ = Consumable.objects.update_or_create(
                                printer=_printer,
                                name=_name,
                                defaults={
                                    "category": _cat,
                                    "color": _color,
                                    "level_percent": _pct,
                                    "current_level": _cur if _cur >= 0 else None,
                                    "max_capacity": _max if _max > 0 else None,
                                },
                            )
                            # Book a cartridge/kit swap against stock when the level jumps to near-full.
                            try:
                                from maintenance.stock import on_supply_reading
                                on_supply_reading(consumable, prev.get("level_percent"), prev.get("current_level"))
                            except Exception as e:
                                logger.error(f"Stock booking failed for {_printer.ip_address} {_name}: {e}")
                        await sync_to_async(_upsert_consumable)()

                        # Calculate consumption rate from previous SupplyLevel
                        def _update_consumption_rate(
                            _printer=printer, _name=name[:100], _pct=level_percent,
                            _now=now,
                        ):
                            prev = (
                                SupplyLevel.objects
                                .filter(log__printer=_printer, name=_name)
                                .exclude(log=log)
                                .select_related("log")
                                .order_by("-log__timestamp")
                                .first()
                            )
                            if not prev or not prev.log:
                                return
                            delta_days = (_now - prev.log.timestamp).total_seconds() / 86400.0
                            if delta_days <= 0:
                                return
                            level_drop = prev.level_percent - _pct
                            if level_drop <= 0:
                                return  # Level didn't drop (refilled or same)
                            new_rate = level_drop / delta_days
                            consumable = Consumable.objects.filter(
                                printer=_printer, name=_name
                            ).first()
                            if not consumable:
                                return
                            # Rolling average with existing rate
                            if consumable.consumption_rate_per_day:
                                rate = (consumable.consumption_rate_per_day + new_rate) / 2
                            else:
                                rate = new_rate
                            # Pages remaining estimate: use daily page count from DailyStat
                            from django.utils import timezone as tz
                            from datetime import timedelta
                            recent_stats = list(
                                PrinterDailyStat.objects.filter(
                                    printer=_printer,
                                    date__gte=tz.now().date() - timedelta(days=7),
                                ).values_list("pages_printed_today", flat=True)
                            )
                            avg_pages_per_day = (
                                sum(recent_stats) / len(recent_stats) if recent_stats else None
                            )
                            days_remaining = _pct / rate if rate > 0 else None
                            pages_remaining = (
                                int(days_remaining * avg_pages_per_day)
                                if days_remaining and avg_pages_per_day
                                else None
                            )
                            Consumable.objects.filter(pk=consumable.pk).update(
                                consumption_rate_per_day=round(rate, 4),
                                estimated_days_remaining=round(days_remaining, 1) if days_remaining else None,
                                estimated_pages_remaining=pages_remaining,
                            )
                        await sync_to_async(_update_consumption_rate)()
                        logger.debug(f"Supply: {name} = {level_percent}%")

                        # Low toner alert
                        from django.conf import settings as _settings
                        _threshold = getattr(_settings, "ALERT_LOW_TONER_THRESHOLD", 10)
                        if level_percent <= _threshold:
                            await sync_to_async(send_low_toner_alert)(
                                printer.name or ip, ip, name, level_percent
                            )
                    except (ValueError, TypeError) as e:
                        logger.debug(f"Failed to parse supply data for {ip}: {e}")
        except Exception as e:
            logger.debug(f"Supply fetch for {ip} failed: {e}")

        # Walk paper trays → tray_status on the log
        try:
            tray_name_rows = await _walk_snmp_table(
                snmp_engine, ip, PrinterOIDs.INPUT_NAME, timeout=SNMP_TIMEOUT
            )
            tray_data = []
            for name_oid, tray_name in tray_name_rows:
                # OID ends with .hrDeviceIndex.inputIndex — last component is inputIndex
                parts = name_oid.rsplit(".", 1)
                if len(parts) < 2:
                    continue
                idx = parts[1]
                capacity = await _get_snmp_value(
                    snmp_engine, ip, f"{PrinterOIDs.INPUT_CAPACITY}.1.{idx}", timeout=SNMP_TIMEOUT
                )
                current = await _get_snmp_value(
                    snmp_engine, ip, f"{PrinterOIDs.INPUT_CURRENT}.1.{idx}", timeout=SNMP_TIMEOUT
                )
                jams = await _get_snmp_value(
                    snmp_engine, ip, f"{PrinterOIDs.INPUT_JAMS}.1.{idx}", timeout=SNMP_TIMEOUT
                ) if idx else None
                tray_data.append({
                    "name": tray_name or f"Tray {idx}",
                    "capacity": int(capacity) if capacity and capacity.lstrip("-").isdigit() else None,
                    "current": int(current) if current and current.lstrip("-").isdigit() else None,
                    "jams": int(jams) if jams and jams.lstrip("-").isdigit() else None,
                })
            if tray_data:
                log.tray_status = tray_data
                await sync_to_async(log.save)(update_fields=["tray_status"])
        except Exception as e:
            logger.debug(f"Tray walk for {ip} failed: {e}")

    # ========================================================================
    # STEP 9: WebSocket Broadcast — status changes and critical down
    # ========================================================================

    if channel_layer:
        if should_send_critical_down:
            # Send critical Down alert after cool-off
            await channel_layer.group_send(
                "printers_status",
                {
                    "type": "printer_status_update",
                    "printer_id": printer.id,
                    "printer_name": printer.name or ip,
                    "ip_address": ip,
                    "current_status": printer.current_status,
                    "device_health": printer.device_health,
                    "min_supply_percent": printer.min_supply_percent,
                    "total_page_count": printer.total_page_count,
                    "last_polled_at": now.isoformat() if now else None,
                    "event": "critical_down",
                    "event_label": "CRITICAL: Printer Down",
                },
            )
        elif status_changed and printer.device_health != 5:
            # Send normal status change (excluding Down - Down uses cool-off)
            event_type_ws, event_label = "status_change", "Status changed"
            
            if printer.device_health == 3:
                event_type_ws, event_label = "paper_jam", "Attention Needed"
            elif printer.current_status == 4:
                event_type_ws, event_label = "printing", "Printing"
            elif printer.current_status == 5:
                event_type_ws, event_label = "warming_up", "Warming Up"
            elif printer.device_health == 2:
                event_type_ws, event_label = "running", "Running"
            
            await channel_layer.group_send(
                "printers_status",
                {
                    "type": "printer_status_update",
                    "printer_id": printer.id,
                    "printer_name": printer.name or ip,
                    "ip_address": ip,
                    "current_status": printer.current_status,
                    "device_health": printer.device_health,
                    "min_supply_percent": printer.min_supply_percent,
                    "total_page_count": printer.total_page_count,
                    "last_polled_at": now.isoformat() if now else None,
                    "event": event_type_ws,
                    "event_label": event_label,
                },
            )
    
    # ========================================================================
    # STEP 10: Return Success
    # ========================================================================
    
    result["success"] = True
    result["status"] = PrinterOIDs.DEVICE_HEALTH_MAP.get(device_health, "Unknown")
    
    logger.debug(f"✓ Polled {ip}: {result['status']} ({latency_ms}ms)")
    
    return result


async def _run_poll_active() -> Dict:
    """
    Poll all active printers concurrently.
    
    Returns:
        Dictionary with polling statistics
    """
    # Fetch all active printers
    printers = await sync_to_async(list)(Printer.objects.filter(active=True))
    
    if not printers:
        logger.warning("No active printers to poll")
        return {"total": 0, "success": 0, "failed": 0, "offline": 0}
    
    logger.info(f"Polling {len(printers)} active printers (concurrency={POLL_CONCURRENT_LIMIT})...")
    
    snmp_engine = SnmpEngine()
    semaphore = asyncio.Semaphore(POLL_CONCURRENT_LIMIT)
    
    async def poll_one(printer: Printer):
        async with semaphore:
            try:
                return await _poll_single_printer(snmp_engine, printer)
            except Exception as e:
                logger.error(f"Failed to poll {printer.ip_address}: {e}")
                return {
                    "ip": printer.ip_address,
                    "success": False,
                    "status": "error",
                    "error": str(e),
                }
    
    # Poll all printers concurrently
    results = await asyncio.gather(*[poll_one(p) for p in printers], return_exceptions=True)
    snmp_engine.close_dispatcher()
    
    # Calculate statistics
    stats = {
        "total": len(results),
        "success": sum(1 for r in results if isinstance(r, dict) and r.get("success")),
        "failed": sum(1 for r in results if isinstance(r, dict) and not r.get("success")),
        "offline": sum(1 for r in results if isinstance(r, dict) and r.get("status") == "offline"),
    }
    
    logger.info(
        f"Poll complete: {stats['success']}/{stats['total']} successful, "
        f"{stats['offline']} offline, {stats['failed']} failed"
    )
    
    return stats


@shared_task(name="devices.poll_active_printers", bind=True, max_retries=3)
def poll_all_active_printers(self) -> str:
    """
    Celery task: Poll all active printers for status updates.
    
    This task:
    1. Fetches all Printer objects with active=True
    2. Polls each printer via SNMP for:
       - Current status (Idle/Printing/Warming Up)
       - Total page count
       - Device health (Running/Warning/Down)
       - Toner/supply levels
       - System uptime
    3. Updates Printer model with latest data
    4. Creates PrinterLog entry for historical tracking
    5. Updates PrinterDailyStat for analytics
    6. Broadcasts status changes via WebSocket (if Channels enabled)
    
    Scheduled: Every 5 minutes (see CELERY_BEAT_SCHEDULE in settings.py)
    
    Returns:
        Success message with polling statistics
    """
    logger.info("=" * 80)
    logger.info("TASK: poll_all_active_printers - Starting printer poll")
    logger.info("=" * 80)
    
    try:
        start_time = time.time()
        stats = asyncio.run(_run_poll_active())
        elapsed = time.time() - start_time
        
        message = (
            f"Polled {stats['total']} printers in {elapsed:.1f}s: "
            f"{stats['success']} success, {stats['offline']} offline, {stats['failed']} failed"
        )
        logger.info(message)
        return message
        
    except Exception as e:
        logger.exception(f"Polling task failed: {e}")
        # Retry with exponential backoff
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(name="devices.sync_magistrala")
def sync_magistrala() -> str:
    """Provision new printers in Magistrala and publish the fleet's current state."""
    from . import magistrala
    if not magistrala.enabled():
        return "Magistrala bridge disabled"
    try:
        prov = magistrala.provision()
    except Exception as e:
        logger.warning(f"Magistrala provisioning failed: {e}")
        return f"Magistrala unreachable: {e}"
    pub = magistrala.publish_fleet()
    return f"Magistrala: {prov['devices_total']} devices ({prov['devices_created']} new), {pub['published']} published, {pub['failed']} failed"


# ============================================================================
# ADDITIONAL UTILITY TASKS
# ============================================================================

@shared_task(name="devices.poll_single_printer_by_ip")
def poll_single_printer_by_ip(ip_address: str) -> str:
    """
    Celery task: Poll a single printer by IP address (on-demand).
    """
    logger.info(f"On-demand poll requested for {ip_address}")

    try:
        printer = Printer.objects.get(ip_address=ip_address)
    except Printer.DoesNotExist:
        message = f"Printer with IP {ip_address} not found in database"
        logger.error(message)
        return message

    try:
        snmp_engine = SnmpEngine()
        result = asyncio.run(_poll_single_printer(snmp_engine, printer))
        snmp_engine.close_dispatcher()

        if result["success"]:
            message = f"Successfully polled {ip_address}: {result['status']} ({result['latency_ms']}ms)"
        else:
            message = f"Failed to poll {ip_address}: {result.get('error', 'Unknown error')}"

        logger.info(message)
        return message

    except Exception as e:
        message = f"Error polling {ip_address}: {e}"
        logger.exception(message)
        return message


@shared_task(name="devices.force_refresh_printer")
def force_refresh_printer(printer_id: int) -> str:
    """
    Celery task: Immediately poll a single printer and force a fresh supply/toner walk,
    bypassing the 30-minute cooldown. Use when a toner/consumable is replaced.
    """
    logger.info(f"Force refresh requested for printer id={printer_id}")

    try:
        printer = Printer.objects.get(pk=printer_id)
    except Printer.DoesNotExist:
        return f"Printer id={printer_id} not found"

    try:
        snmp_engine = SnmpEngine()
        result = asyncio.run(_poll_single_printer(snmp_engine, printer, force_supply_walk=True))
        snmp_engine.close_dispatcher()

        if result["success"]:
            message = f"Force refresh done for {printer.ip_address}: {result['status']} ({result['latency_ms']}ms)"
        else:
            message = f"Force refresh failed for {printer.ip_address}: {result.get('error', 'Unknown error')}"

        logger.info(message)
        return message

    except Exception as e:
        message = f"Error during force refresh for printer id={printer_id}: {e}"
        logger.exception(message)
        return message


@shared_task(name="devices.cleanup_old_logs")
def cleanup_old_logs(days: int = 90) -> str:
    """
    Celery task: Delete old PrinterLog entries to manage database size.
    
    Args:
        days: Delete logs older than this many days (default: 90)
    
    Returns:
        Success message with deletion count
    """
    logger.info(f"Cleaning up logs older than {days} days...")
    
    cutoff_date = timezone.now() - timezone.timedelta(days=days)
    deleted_count, _ = PrinterLog.objects.filter(timestamp__lt=cutoff_date).delete()
    
    message = f"Deleted {deleted_count} log entries older than {days} days"
    logger.info(message)
    return message
