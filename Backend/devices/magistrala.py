"""
Magistrala bridge.

Mirrors the SNMP printer fleet into a Magistrala (https://github.com/absmach/magistrala)
workspace so its UI, rules engine, alarms and reports work on printer data.

Layout in Magistrala:
  workspace  "Print Fleet"          (Atom tenant)
  channel    "printer-telemetry"    (Atom resource, kind=channel)
  device     one per printer        (Atom entity, kind=device) with a shared key,
                                    allowed to publish on the channel
  rule       "store-printer-telemetry"  saves every SenML message to TimescaleDB

Every 30 s each printer publishes one SenML pack over Magistrala's HTTP adapter,
authenticated as its own device.
All calls go through Magistrala's nginx gateway (MG_URL).
"""
import logging
import re
import time
from typing import Dict, List, Optional

import requests
from django.conf import settings
from django.db import transaction

from .models import Consumable, MagistralaDevice, MagistralaWorkspace, Printer

logger = logging.getLogger(__name__)

WORKSPACE_NAME = "Print Fleet"
WORKSPACE_ALIAS = "print-fleet"
CHANNEL_NAME = "printer-telemetry"
RULE_NAME = "store-printer-telemetry"
TIMEOUT = 10


class MagistralaError(RuntimeError):
    pass


class Atom:
    """Minimal client for Magistrala's identity/control plane (Atom GraphQL behind nginx)."""

    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        resp = self.session.post(
            f"{self.base_url}/auth/login",
            json={"identifier": username, "secret": password, "kind": "password"},
            timeout=TIMEOUT,
        )
        if resp.status_code != 200:
            raise MagistralaError(f"Atom login failed: HTTP {resp.status_code} {resp.text[:200]}")
        self.token = resp.json()["token"]
        self.session.headers["Authorization"] = f"Bearer {self.token}"
        self._action_ids: Dict[str, str] = {}

    def gql(self, query: str, variables: Optional[dict] = None) -> dict:
        resp = self.session.post(
            f"{self.base_url}/graphql", json={"query": query, "variables": variables or {}}, timeout=TIMEOUT
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("errors"):
            raise MagistralaError(f"GraphQL error: {body['errors']}")
        return body["data"]

    def action_id(self, name: str) -> str:
        if not self._action_ids:
            items = self.gql("{ actions(limit: 500) { items { id name } } }")["actions"]["items"]
            self._action_ids = {a["name"]: a["id"] for a in items}
        try:
            return self._action_ids[name]
        except KeyError:
            raise MagistralaError(f"Atom has no '{name}' action")

    def create_tenant(self, name: str, alias: str) -> str:
        return self.gql(
            "mutation($i: CreateTenantInput!) { createTenant(input: $i) { id } }",
            {"i": {"name": name, "alias": alias}},
        )["createTenant"]["id"]

    def find_tenant(self, alias: str) -> Optional[str]:
        items = self.gql(
            "query($a: String) { tenants(alias: $a, limit: 100) { items { id alias } } }", {"a": alias}
        )["tenants"]["items"]
        return next((t["id"] for t in items if t["alias"] == alias), None)

    def find_channel(self, tenant_id: str, name: str) -> Optional[str]:
        items = self.gql(
            "query($t: ID, $q: String) { resources(tenantId: $t, kind: \"channel\", q: $q, limit: 100) { items { id name } } }",
            {"t": tenant_id, "q": name},
        )["resources"]["items"]
        return next((r["id"] for r in items if r["name"] == name), None)

    def find_device(self, tenant_id: str, alias: str) -> Optional[str]:
        items = self.gql(
            "query($t: ID, $q: String) { entities(tenantId: $t, kind: device, q: $q, limit: 100) { items { id alias } } }",
            {"t": tenant_id, "q": alias},
        )["entities"]["items"]
        return next((e["id"] for e in items if e["alias"] == alias), None)

    def create_channel(self, tenant_id: str, name: str) -> str:
        return self.gql(
            "mutation($i: CreateResourceInput!) { createResource(input: $i) { id } }",
            {"i": {"kind": "channel", "name": name, "alias": name, "tenantId": tenant_id}},
        )["createResource"]["id"]

    def create_device(self, tenant_id: str, name: str, alias: str, attributes: dict) -> str:
        return self.gql(
            "mutation($i: CreateEntityInput!) { createEntity(input: $i) { id } }",
            {"i": {"kind": "device", "name": name, "alias": alias, "tenantId": tenant_id, "attributes": attributes}},
        )["createEntity"]["id"]

    def create_shared_key(self, entity_id: str) -> str:
        return self.gql(
            "mutation($e: ID!, $i: CreateSharedKeyInput!) { createSharedKey(entityId: $e, input: $i) { key } }",
            {"e": entity_id, "i": {"description": "device-manage SNMP bridge"}},
        )["createSharedKey"]["key"]

    def allow(self, tenant_id: str, entity_id: str, resource_id: str, actions: List[str]) -> None:
        """Grant an entity actions on one resource (Magistrala's device-channel 'connection')."""
        block = self.gql(
            "mutation($i: CreatePermissionBlockInput!) { createPermissionBlock(input: $i) { id } }",
            {"i": {
                "tenantId": tenant_id, "scopeMode": "object", "objectKind": "resource",
                "objectId": resource_id, "effect": "allow", "conditions": {},
                "actionIds": [self.action_id(a) for a in actions],
            }},
        )["createPermissionBlock"]["id"]
        self.gql(
            "mutation($i: CreateDirectPolicyInput!) { createDirectPolicy(input: $i) { id } }",
            {"i": {"tenantId": tenant_id, "subjectKind": "entity", "subjectId": entity_id, "permissionBlockId": block}},
        )

    def create_save_rule(self, tenant_id: str, channel_id: str) -> str:
        resp = self.session.post(
            f"{self.base_url}/{tenant_id}/rules",
            json={
                "name": RULE_NAME,
                "input_channel": channel_id,
                "input_topic": "",
                "logic": {"type": 0, "value": "return message.payload", "mode": "sandboxed"},
                "outputs": [{"type": "save_senml"}],
            },
            timeout=TIMEOUT,
        )
        if resp.status_code not in (200, 201):
            raise MagistralaError(f"Rule create failed: HTTP {resp.status_code} {resp.text[:300]}")
        return resp.json().get("id", "")


def enabled() -> bool:
    return bool(getattr(settings, "MG_ENABLED", False))


def _atom() -> Atom:
    return Atom(settings.MG_URL, settings.MG_USERNAME, settings.MG_PASSWORD)


def _device_alias(printer: Printer) -> str:
    return "printer-" + printer.ip_address.replace(".", "-")


def provision() -> Dict[str, int]:
    """Idempotently create the workspace, channel, storage rule and one device per printer."""
    atom = _atom()
    ws = MagistralaWorkspace.objects.first()
    if ws is None:
        tenant_id = atom.find_tenant(WORKSPACE_ALIAS) or atom.create_tenant(WORKSPACE_NAME, WORKSPACE_ALIAS)
        channel_id = atom.find_channel(tenant_id, CHANNEL_NAME) or atom.create_channel(tenant_id, CHANNEL_NAME)
        ws = MagistralaWorkspace.objects.create(tenant_id=tenant_id, channel_id=channel_id)
        logger.info("Magistrala: created workspace %s, channel %s", tenant_id, channel_id)
    if not ws.rule_id:
        try:
            ws.rule_id = atom.create_save_rule(ws.tenant_id, ws.channel_id)
            ws.save(update_fields=["rule_id"])
            logger.info("Magistrala: created storage rule %s", ws.rule_id)
        except (MagistralaError, requests.RequestException) as e:
            # Rules engine may still be starting; telemetry still flows, storage retried next sync.
            logger.warning("Magistrala: storage rule not created yet: %s", e)

    created = failed = 0
    for printer in Printer.objects.filter(active=True, magistrala__isnull=True):
        # One bad printer must not stop the rest from being provisioned (or the fleet from publishing).
        try:
            device_id = _provision_device(atom, ws, printer)
            key = atom.create_shared_key(device_id)
            atom.allow(ws.tenant_id, device_id, ws.channel_id, ["publish"])
            with transaction.atomic():
                MagistralaDevice.objects.create(printer=printer, device_id=device_id, device_key=key)
        except (MagistralaError, requests.RequestException) as e:
            failed += 1
            logger.warning("Magistrala: could not provision %s: %s", printer.ip_address, e)
            continue
        created += 1
        logger.info("Magistrala: provisioned device %s for %s", device_id, printer.ip_address)
    return {"devices_created": created, "devices_failed": failed, "devices_total": MagistralaDevice.objects.count()}


def _provision_device(atom: Atom, ws: MagistralaWorkspace, printer: Printer) -> str:
    """Find or create the Atom device for a printer and return its id."""
    alias = _device_alias(printer)
    # Reuse a device left behind by an earlier run; its old key is unrecoverable, so a new one is issued.
    device_id = atom.find_device(ws.tenant_id, alias)
    if device_id:
        return device_id
    attrs = {
        "ip_address": printer.ip_address,
        "model": printer.model_name or "",
        "serial_number": printer.serial_number or "",
        "location": printer.location or "",
        "source": "snmp",
    }
    name = printer.name or printer.ip_address
    try:
        return atom.create_device(ws.tenant_id, name, alias, attrs)
    except MagistralaError as e:
        # Atom device names are unique: two printers can share an SNMP hostname
        # (e.g. one that DHCP moved to a new IP). Disambiguate with the IP.
        if "CONFLICT" not in str(e) or name == printer.ip_address:
            raise
        return atom.create_device(ws.tenant_id, f"{name} ({printer.ip_address})", alias, attrs)


_KYOCERA_COLOUR = {"K": "black", "C": "cyan", "M": "magenta", "Y": "yellow"}


def supply_metric_name(c: Consumable) -> str:
    """toner_black, toner_cyan, drum_black, waste_toner, maintenance_kit ..."""
    category = c.category.lower()
    if c.category in (Consumable.Category.WASTE_TONER, Consumable.Category.MAINTENANCE_KIT):
        return category
    colour = (c.color or "").strip().lower()
    if not colour:
        # Kyocera part numbers end in the colour letter (TK-5270Y); plain TK-1170 is a mono cartridge.
        m = re.fullmatch(r"TK-\d+([KCMY])", c.name.strip().upper())
        colour = _KYOCERA_COLOUR[m.group(1)] if m else "black"
    return f"{category}_{re.sub(r'[^a-z0-9]+', '_', colour).strip('_')}"


def senml_pack(printer: Printer, now: float) -> List[dict]:
    """One SenML pack describing a printer's current state."""
    # No base name: the publisher already identifies the printer, so names stay plain
    # ("toner_black") and dashboards can filter by device + name.
    records: List[dict] = [{"bt": now, "n": "online",
                            "vb": printer.device_health != Printer.DeviceHealth.DOWN and printer.last_polled_at is not None}]

    def add(name: str, unit: Optional[str] = None, v=None, vs: Optional[str] = None):
        if v is None and vs is None:
            return
        rec = {"n": name}
        if unit:
            rec["u"] = unit
        if vs is not None:
            rec["vs"] = vs
        else:
            rec["v"] = float(v)
        records.append(rec)

    # get_*_display() returns the raw int for codes outside the choices (e.g. HP reports 1 = other).
    add("status", vs=str(printer.get_current_status_display()) if printer.current_status else None)
    add("health", vs=str(printer.get_device_health_display()) if printer.device_health else None)
    add("page_count", "pages", printer.total_page_count)
    add("latency", "ms", printer.last_latency_ms)
    add("min_supply", "%", printer.min_supply_percent)
    add("jam_total", "count", printer.last_known_jam_total)
    # Self-reported conditions, e.g. "low_paper,service_requested" ("none" when clear).
    add("errors", vs=",".join(printer.error_flags or []) or "none")
    add("error_count", "count", len(printer.error_flags or []))
    for field in ("pages_printed", "pages_copied", "pages_faxed", "pages_mono", "pages_color", "scans_total"):
        add(field, "pages" if field.startswith("pages") else "count", getattr(printer, field))
    # Constant 100 so supply bar charts can pin their y-axis to 0-100 % (the UI auto-scales to the
    # tallest bar otherwise, which makes 11 % look full). Dashboards draw it as an invisible bar.
    add("axis_max", "%", 100)
    # Short, stable names so dashboards can target e.g. "toner_black" on every printer.
    # Record names must be unique within a pack: Timescale's key is (time, publisher, name).
    seen: Dict[str, int] = {}
    for c in Consumable.objects.filter(printer=printer).only("name", "category", "color", "level_percent"):
        name = supply_metric_name(c)
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            name = f"{name}_{seen[name]}"
        add(name, "%", c.level_percent)
    return records


def publish_fleet() -> Dict[str, int]:
    """Publish the current state of every provisioned printer. Returns counts."""
    ws = MagistralaWorkspace.objects.first()
    if ws is None:
        return {"published": 0, "failed": 0}
    url = f"{settings.MG_URL.rstrip('/')}/http/m/{ws.tenant_id}/c/{ws.channel_id}"
    now = time.time()
    ok = failed = 0
    session = requests.Session()
    for link in MagistralaDevice.objects.select_related("printer").filter(printer__active=True):
        try:
            resp = session.post(
                url,
                json=senml_pack(link.printer, now),
                # FluxMQ authenticates HTTP publishes with Basic <device id>:<shared key>.
                auth=(link.device_id, link.device_key),
                headers={"Content-Type": "application/senml+json"},
                timeout=TIMEOUT,
            )
            if resp.status_code in (200, 202):
                ok += 1
            else:
                failed += 1
                logger.warning("Magistrala publish %s: HTTP %s %s", link.printer.ip_address, resp.status_code, resp.text[:200])
        except requests.RequestException as e:
            failed += 1
            logger.warning("Magistrala publish %s failed: %s", link.printer.ip_address, e)
    return {"published": ok, "failed": failed}
