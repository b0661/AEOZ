"""The found devices of all discovery reports, grouped by their network address.

The card "Find devices" shows the reports of the discovery methods as one tree: host (IP address)
→ port → unit id, the units behind a Modbus gateway grouped as its bus, and the devices without
an address in a group of their own. The grouping only reads the reports as the AEOZ application
returns them (``GET /v1/control/discovery/{method_id}/report``); it merges nothing: a device two
methods found is listed by each, and each entry names the other ("same device as").

Addresses are those of ``FoundDevice.address``: ``host`` (e.g. ``sma:speedwire``),
``host:port`` (a gateway, or a device recognised by its web page at its web port) or
``host:port/unit`` (a Modbus device); a bracketed IPv6 host (``[::1]:502``) is read as well.
"""

import ipaddress
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(eq=False)
class TreeEntry:
    """One found device of one method's report, at its place in the tree.

    Attributes:
        method_id: The method that found it.
        device: The device as the report holds it.
        index: Position of the device in its report.
        same_as: Entries of the same device (same serial number) in other places or reports.
    """

    method_id: str
    device: Mapping[str, Any]
    index: int = 0
    same_as: list["TreeEntry"] = field(default_factory=list)

    @property
    def name(self) -> str:
        """Vendor and product, e.g. ``"SMA Sunny Tripower 10.0 SE"``."""
        parts = (self.device.get("vendor"), self.device.get("product"))
        return " ".join(str(part) for part in parts if part)

    @property
    def configured(self) -> bool:
        """Whether a proposal of the device is configured."""
        return any(
            isinstance(p, Mapping) and p.get("configured_as")
            for p in self.device.get("proposals") or []
        )


@dataclass
class UnitNode:
    """A Modbus unit id of a port and the devices that answered on it."""

    unit: str
    entries: list[TreeEntry] = field(default_factory=list)


@dataclass
class PortNode:
    """A port of a host: the devices at the port itself, its units and the bus of a gateway.

    Attributes:
        port: The port number as the address gives it.
        entries: Devices at ``host:port``, e.g. a Modbus gateway or a device by its web page.
        units: Units that answered at the port directly.
        bus: Units behind the gateway at the port (their fact ``via``).
    """

    port: str
    entries: list[TreeEntry] = field(default_factory=list)
    units: list[UnitNode] = field(default_factory=list)
    bus: list[UnitNode] = field(default_factory=list)


@dataclass
class HostNode:
    """A host: devices at its bare address, its ports, and devices also seen on it.

    Attributes:
        host: The IP address or name.
        entries: Devices at the bare address, e.g. found by ``sma:speedwire``.
        ports: The ports of the host's devices.
        also: Devices listed at another address that were seen on this one too (their fact
            ``other_addresses``).
    """

    host: str
    entries: list[TreeEntry] = field(default_factory=list)
    ports: list[PortNode] = field(default_factory=list)
    also: list[TreeEntry] = field(default_factory=list)

    def all_entries(self) -> list[TreeEntry]:
        """The devices listed under the host, at the host, its ports and their units."""
        found = list(self.entries)
        for port in self.ports:
            found.extend(port.entries)
            for unit in (*port.units, *port.bus):
                found.extend(unit.entries)
        return found


@dataclass
class NetworkTree:
    """The found devices of all reports by host, and those without an address."""

    hosts: list[HostNode] = field(default_factory=list)
    unaddressed: list[TreeEntry] = field(default_factory=list)


@dataclass(frozen=True)
class _Place:
    host: str
    port: Optional[str] = None
    unit: Optional[str] = None


def _place(address: Any) -> Optional[_Place]:
    """Host, port and unit of an address; None if it is empty."""
    text = str(address or "").strip()
    if not text:
        return None
    unit: Optional[str] = None
    if "/" in text:
        text, _, unit = text.rpartition("/")
    port: Optional[str] = None
    if text.startswith("[") and "]" in text:  # [IPv6]:port
        host, _, rest = text[1:].partition("]")
        port = rest[1:] if rest.startswith(":") and rest[1:] else None
    elif text.count(":") == 1:
        host, _, port = text.partition(":")
    else:  # a bare IPv4 or IPv6 address, or a name
        host = text
    return _Place(host or text, port or None, unit or None)


def _number_key(text: str) -> tuple[int, int, str]:
    """Sort key: numbers ascending, then other texts."""
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _host_key(host: str) -> tuple[int, int, int, str]:
    """Sort key: IP addresses numerically (IPv4 first), then names."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return (1, 0, 0, host)
    return (0, ip.version, int(ip), "")


def _unit(units: list[UnitNode], unit: str) -> UnitNode:
    node = next((u for u in units if u.unit == unit), None)
    if node is None:
        node = UnitNode(unit)
        units.append(node)
    return node


def _other_addresses(device: Mapping[str, Any]) -> list[str]:
    facts = device.get("facts") or {}
    text = facts.get("other_addresses", "") if isinstance(facts, Mapping) else ""
    return [a.strip() for a in str(text).split(",") if a.strip()]


def network_tree(reports: Iterable[Mapping[str, Any]]) -> NetworkTree:
    """Group the found devices of the reports by host, port and unit id.

    A device is listed once, at its address, by the method that found it; a device two methods
    found is listed by each. Each entry names the entries of other places or reports with the
    same serial number (``same_as``). A device seen on other addresses too (fact
    ``other_addresses``) is referred to under each of those hosts (``also``). The units of a port
    that answered behind a gateway (fact ``via``) are its bus. Hosts are sorted by address, ports
    and units by number; the devices of a place keep the order of the reports.

    Args:
        reports: The reports of the methods, each with ``method_id`` and ``devices``.

    Returns:
        The tree.
    """
    tree = NetworkTree()
    hosts: dict[str, HostNode] = {}
    entries: list[TreeEntry] = []

    def host_node(host: str) -> HostNode:
        if host not in hosts:
            hosts[host] = HostNode(host)
        return hosts[host]

    for report in reports:
        method_id = str(report.get("method_id") or "")
        for index, device in enumerate(report.get("devices") or []):
            if not isinstance(device, Mapping):
                continue
            entry = TreeEntry(str(device.get("method_id") or method_id), device, index)
            entries.append(entry)
            place = _place(device.get("address"))
            if place is None:
                tree.unaddressed.append(entry)
                continue
            host = host_node(place.host)
            if place.port is None:
                host.entries.append(entry)  # a unit without a port is not given by any method
            else:
                port = next((p for p in host.ports if p.port == place.port), None)
                if port is None:
                    port = PortNode(place.port)
                    host.ports.append(port)
                if place.unit is None:
                    port.entries.append(entry)
                else:
                    facts = device.get("facts") or {}
                    behind = isinstance(facts, Mapping) and bool(facts.get("via"))
                    _unit(port.bus if behind else port.units, place.unit).entries.append(entry)
            for other in _other_addresses(device):
                other_place = _place(other)
                if other_place is not None and other_place.host != place.host:
                    other_host = host_node(other_place.host)
                    if entry not in other_host.also:
                        other_host.also.append(entry)

    by_serial: dict[str, list[TreeEntry]] = {}
    for entry in entries:
        serial = entry.device.get("serial")
        if serial:
            by_serial.setdefault(str(serial), []).append(entry)
    for same in by_serial.values():
        for entry in same:
            entry.same_as = [other for other in same if other is not entry]

    for host in hosts.values():
        host.ports.sort(key=lambda p: _number_key(p.port))
        for port in host.ports:
            port.units.sort(key=lambda u: _number_key(u.unit))
            port.bus.sort(key=lambda u: _number_key(u.unit))
    tree.hosts = sorted(hosts.values(), key=lambda h: _host_key(h.host))
    return tree


def entry_names(entries: Sequence[TreeEntry]) -> list[str]:
    """The names of the entries, each once, in order; entries without a name are left out."""
    names: list[str] = []
    for entry in entries:
        if entry.name and entry.name not in names:
            names.append(entry.name)
    return names
