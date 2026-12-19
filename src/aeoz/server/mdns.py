"""Announcement of the EOS server and the AEOZ application via mDNS/DNS-SD (Zeroconf).

The application registers the service type ``_aeoz._tcp.local.`` so that clients find it on the
local network without a configured address. The announcement is a convenience: any failure is
logged as a warning and never stops the application.

It is off by default (``server.mdns_enabled``, ``server.aeoz.mdns_enabled``). Switched on, it
opens as little as possible to the network:

- It announces only an address the server listens on (``host``), or the configured
  ``mdns_host``; for a server bound to ``0.0.0.0`` or ``::`` only the address of the default
  route, never every interface. A server that listens on a loopback address only is not
  announced unless ``mdns_host`` is set.
- Zeroconf joins the multicast group and multicasts only on the interface of the announced
  address, never on all interfaces. Its receive socket is bound to UDP port 5353 on all
  addresses, though (zeroconf has no option to avoid that), so a unicast query that reaches
  the port on another interface is answered as well.
  If ``mdns_host`` is no address of this host, e.g. of a reverse proxy, it uses the
  interface the server listens on; without one, nothing is announced and a warning is logged.

The TXT record carries:

- ``version``: the AEOZ version.
- ``path``: the base path of the REST API.
- ``eosdash_port`` (EOS server) or ``aeozdash_port`` (AEOZ application): the port of the
  dashboard, if the application starts it.
- ``id``: a random instance id that stays the same across restarts and address changes, so
  that clients recognize an instance they already know. It contains no personal data.

The application checks the addresses every ``REFRESH_INTERVAL_SEC`` and updates the announcement
when they change, e.g. with a new DHCP lease. Until there is an address to announce, or after a
failure, it tries again every ``RETRY_INTERVAL_SEC``. Settings are read at startup; changes take
effect after a restart.

IPv6 temporary (privacy) and deprecated addresses can not be told apart from other addresses
with the interface data available here and may be announced; they are replaced at the next
refresh after the system drops them.
"""

import asyncio
import ipaddress
import os
import socket
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Union

import psutil
from loguru import logger
from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo, AsyncZeroconf

from aeoz.core.version import __version__
from aeoz.server.server import get_host_ip

if TYPE_CHECKING:
    from psutil._ntuples import snicaddr

SERVICE_TYPE = "_aeoz._tcp.local."
"""DNS-SD service type of the EOS REST API of the EOS server and the AEOZ application."""

API_BASE_PATH = "/v1"
"""Base path of the REST API, announced in the TXT record ``path``."""

INSTANCE_ID_FILENAME = "instance_id"
"""Name of the file in ``general.data_folder_path`` that keeps the instance id."""

STOP_TIMEOUT_SEC = 1.0
"""Longest time the shutdown waits for the goodbye packets, and again for closing the sockets.

Keeps the withdrawal well within the stop grace period of e.g. Docker (10 s), so the state
save that follows it is not at risk.
"""

REFRESH_INTERVAL_SEC = 300.0
"""Interval to check the announced addresses for changes."""

RETRY_INTERVAL_SEC = 30.0
"""Interval to try again while there is no address to announce or the announcement failed."""

INSTANCE_ID_PREFIX_LENGTH = 4
"""Characters of the instance id in the instance name, to tell installations on equally named
hosts apart: zeroconf can not resolve a name conflict of instances that start at once."""

# A DNS label has at most 63 bytes. Keep room for the "-N" zeroconf appends on a conflict.
_MAX_INSTANCE_NAME_BYTES = 63 - len("-99")

VIRTUAL_INTERFACE_PREFIXES = (
    "docker",
    "br-",
    "veth",
    "virbr",
    "bridge",
    "vEthernet",
    "utun",
    "tailscale",
    "wg",
    "podman",
    "cni",
    "flannel",
    "zt",
)
"""Name prefixes of container, VM, VPN and overlay interfaces: their addresses are not the ones
clients on the local network use."""

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


def load_instance_id(data_folder: Path) -> str:
    """Return the persistent instance id of this EOS installation.

    The id is a random UUID, created on the first call and kept in the file
    ``<data_folder>/instance_id``. It does not depend on host name, addresses or hardware.

    Args:
        data_folder: The EOS data folder (``general.data_folder_path``).

    Returns:
        The instance id. If the file can not be read or written, a new random id that is
        only valid for this run; a warning is logged.
    """
    path = data_folder / INSTANCE_ID_FILENAME
    try:
        return str(uuid.UUID(path.read_text(encoding="utf-8").strip()))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        logger.warning(f"Instance id in '{path}' is not usable, creating a new one: {error}")

    instance_id = str(uuid.uuid4())
    temporary_path: Optional[Path] = None
    try:
        data_folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=data_folder, delete=False
        ) as output:
            temporary_path = Path(output.name)
            output.write(instance_id)
            output.flush()
            os.fsync(output.fileno())
        temporary_path.replace(path)
        temporary_path = None
    except OSError as error:
        logger.warning(
            f"Instance id can not be stored in '{path}', it changes with the next start: {error}"
        )
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return instance_id


def _parse_address(value: str) -> Optional[IPAddress]:
    """Parse an IP address, also with an IPv6 zone index (``fe80::1%eth0``)."""
    try:
        return ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None


def _is_announceable(address: IPAddress) -> bool:
    """Tell whether clients on the network can reach an address."""
    return not (address.is_loopback or address.is_link_local or address.is_unspecified)


def _is_loopback_host(host: str) -> bool:
    """Tell whether a bind address is a loopback address, so no other host can connect."""
    if host.lower() == "localhost":
        return True
    address = _parse_address(host)
    return address is not None and address.is_loopback


def _default_route_address(version: int) -> Optional[IPAddress]:
    """Return the local address of the default route for an IP version, None without one.

    Connecting a UDP socket sends no packet; it only selects the route.
    """
    if version == 4:
        address = _parse_address(get_host_ip())
        return None if address is None or address.is_loopback else address
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
            probe.connect(("2001:4860:4860::8888", 80))
            return _parse_address(str(probe.getsockname()[0]))
    except OSError:
        return None


def _interfaces() -> dict[str, list["snicaddr"]]:
    """Return the addresses of the network interfaces, empty if they are unavailable."""
    try:
        return psutil.net_if_addrs()
    except (psutil.Error, OSError) as error:
        logger.debug(f"Network interfaces unavailable for mDNS: {error}")
        return {}


def _local_addresses() -> set[IPAddress]:
    """Return the addresses of the network interfaces of this host."""
    return {
        address
        for interface in _interfaces().values()
        for interface_address in interface
        if (address := _parse_address(interface_address.address)) is not None
    }


def _listen_addresses(host: str) -> list[IPAddress]:
    """Return the reachable addresses the server listens on.

    For ``0.0.0.0`` (IPv4) and ``::`` (IPv6, asyncio binds it IPv6 only) only the address of
    the default route: the server listens on every interface, but only the one clients on the
    local network use is announced. If the default route leaves through a container, VM, VPN
    or overlay interface (``VIRTUAL_INTERFACE_PREFIXES``), e.g. a VPN that takes all traffic,
    nothing is announced: its peers are no clients on the local network.
    """
    bind_address = _parse_address(host)
    if bind_address is not None and bind_address.is_unspecified:
        default_route_address = _default_route_address(bind_address.version)
        if default_route_address is None or not _is_announceable(default_route_address):
            return []
        if any(
            name.startswith(VIRTUAL_INTERFACE_PREFIXES)
            for name, interface in _interfaces().items()
            if any(_parse_address(entry.address) == default_route_address for entry in interface)
        ):
            logger.debug(
                f"Default route address {default_route_address} belongs to a virtual interface, "
                "it is not announced via mDNS."
            )
            return []
        return [default_route_address]
    if bind_address is not None:
        return [bind_address] if _is_announceable(bind_address) else []
    try:
        resolved = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError as error:
        logger.debug(f"Host '{host}' can not be resolved for mDNS: {error}")
        return []
    parsed = (_parse_address(str(entry[4][0])) for entry in resolved)
    return [
        address
        for address in dict.fromkeys(parsed)
        if address is not None and _is_announceable(address)
    ]


def announced_addresses(host: str, mdns_host: Optional[str]) -> list[str]:
    """Return the addresses to announce for the server.

    Args:
        host: The address the server binds to (``host`` of its settings).
        mdns_host: The address configured to announce instead (``mdns_host``).

    Returns:
        ``[mdns_host]`` if it is set. Otherwise the reachable addresses the server listens on,
        see ``_listen_addresses``. An empty list if the server only listens on a loopback
        address, as no other host could connect, or if no network is up.
    """
    if mdns_host:
        return [mdns_host]
    return [str(address) for address in _listen_addresses(host)]


def listen_interfaces(addresses: list[str], host: str) -> Optional[list[str]]:
    """Return the interfaces for zeroconf, by one of their addresses; never all interfaces.

    Zeroconf joins the mDNS multicast group and answers only there.

    Args:
        addresses: The announced addresses.
        host: The address the server binds to.

    Returns:
        The announced addresses, if all of them belong to an interface of this host. Otherwise,
        e.g. for a ``mdns_host`` of a reverse proxy, the local addresses the server listens on
        (see ``_listen_addresses``). None if there is none: then nothing is announced.
    """
    local = _local_addresses()
    if all(_parse_address(address) in local for address in addresses):
        return list(addresses)
    own = [str(address) for address in _listen_addresses(host) if address in local]
    return own or None


def instance_name(hostname: str, instance_id: str) -> str:
    """Return the DNS-SD instance name ``AEOZ (<hostname>) <id prefix>``.

    The id prefix tells installations on equally named hosts apart, e.g. containers.

    Args:
        hostname: The host name; only its first label is used.
        instance_id: The persistent instance id.

    Returns:
        The instance name, the host name shortened so that the name leaves room for the
        ``-N`` that zeroconf appends on a conflict within one DNS label.
    """
    short_hostname = hostname.split(".", 1)[0] or "unknown"
    suffix = f") {instance_id[:INSTANCE_ID_PREFIX_LENGTH]}"
    limit = _MAX_INSTANCE_NAME_BYTES - len("AEOZ (") - len(suffix.encode("utf-8"))
    encoded = short_hostname.encode("utf-8")[:limit]
    return f"AEOZ ({encoded.decode('utf-8', errors='ignore')}{suffix}"


def txt_properties(
    instance_id: str, dashboard_key: str, dashboard_port: Optional[int]
) -> dict[str, str]:
    """Return the TXT record of the service.

    Args:
        instance_id: The persistent instance id.
        dashboard_key: TXT key of the dashboard port, ``eosdash_port`` or ``aeozdash_port``.
        dashboard_port: The port of the dashboard, None if the application does not start it.

    Returns:
        The TXT record keys and values; the dashboard port only if there is one.
    """
    properties = {"version": __version__, "path": API_BASE_PATH, "id": instance_id}
    if dashboard_port is not None:
        properties[dashboard_key] = str(dashboard_port)
    return properties


def build_service_info(
    port: int,
    properties: dict[str, str],
    instance_id: str,
    addresses: list[str],
    hostname: str,
) -> AsyncServiceInfo:
    """Build the DNS-SD service record of the server.

    The SRV target is ``aeoz-<id prefix>.local.``, not the host name of the machine: the
    operating system's own responder may announce that one with other addresses.

    Args:
        port: The port of the server.
        properties: The TXT record, see ``txt_properties``.
        instance_id: The persistent instance id.
        addresses: The IP addresses to announce.
        hostname: The host name for the instance name.

    Returns:
        The service record.
    """
    return AsyncServiceInfo(
        SERVICE_TYPE,
        f"{instance_name(hostname, instance_id)}.{SERVICE_TYPE}",
        port=port,
        properties=properties,
        server=f"aeoz-{instance_id.split('-', 1)[0]}.local.",
        parsed_addresses=addresses,
    )


def _ip_version(addresses: list[str]) -> IPVersion:
    """Return the IP versions zeroconf needs sockets for to announce the addresses."""
    versions = {ipaddress.ip_address(address).version for address in addresses}
    if versions == {6}:
        return IPVersion.V6Only
    return IPVersion.All if 6 in versions else IPVersion.V4Only


def _detect(host: str, mdns_host: Optional[str]) -> tuple[list[str], Optional[list[str]]]:
    """Return the addresses to announce and the interfaces for zeroconf (blocking)."""
    addresses = announced_addresses(host, mdns_host)
    return addresses, listen_interfaces(addresses, host) if addresses else None


class MdnsAnnouncement:
    """mDNS/DNS-SD announcement of a server for the lifetime of its app.

    ``start()`` returns at once and runs the announcement in the background, so the probing
    of the name does not delay the startup. The background task registers the service, then
    keeps its addresses up to date and retries after failures. ``stop()`` withdraws it again.
    Nothing raises: the announcement must never stop the application.

    Args:
        name: Name of the application in the log, e.g. ``EOS``.
        host: The address the server binds to.
        port: The port of the server.
        enabled: Whether the announcement is switched on (``mdns_enabled``).
        mdns_host: The address to announce instead of the detected one (``mdns_host``).
        dashboard_key: TXT key of the dashboard port, ``eosdash_port`` or ``aeozdash_port``.
        dashboard_port: The port of the dashboard, None if the application does not start it.
        data_folder: The data folder that keeps the instance id.
    """

    def __init__(
        self,
        *,
        name: str,
        host: str,
        port: int,
        enabled: bool,
        mdns_host: Optional[str],
        dashboard_key: str,
        dashboard_port: Optional[int],
        data_folder: Path,
    ) -> None:
        self._name = name
        self._host = host
        self._port = port
        self._enabled = enabled
        self._mdns_host = mdns_host
        self._dashboard_key = dashboard_key
        self._dashboard_port = dashboard_port
        self._data_folder = data_folder
        self._zeroconf: Optional[AsyncZeroconf] = None
        self._service_info: Optional[AsyncServiceInfo] = None
        self._interfaces: Optional[list[str]] = None
        self._instance_id: Optional[str] = None
        self._problem: Optional[str] = None
        self._task: Optional[asyncio.Task[None]] = None

    def start(self) -> None:
        """Start the announcement in the background, if it is enabled and useful."""
        if not self._enabled:
            logger.debug(f"mDNS announcement of {self._name} is disabled.")
            return
        if self._mdns_host is None and _is_loopback_host(self._host):
            logger.info(
                f"No mDNS announcement: {self._name} listens on the loopback address "
                f"'{self._host}' only, which other hosts can not reach. Set mdns_host to "
                "announce an address."
            )
            return
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        """Refresh the announcement until the task is cancelled."""
        while True:
            await self._refresh()
            registered = self._service_info is not None and self._problem is None
            await asyncio.sleep(REFRESH_INTERVAL_SEC if registered else RETRY_INTERVAL_SEC)

    def _report(self, message: str) -> None:
        """Log a problem as warning once, repeats of it only for debugging."""
        if message == self._problem:
            logger.debug(message)
        else:
            logger.warning(message)
        self._problem = message

    async def _refresh(self) -> None:
        """Register the service or update its addresses; log a warning instead of raising."""
        try:
            addresses, interfaces = await asyncio.to_thread(_detect, self._host, self._mdns_host)
            if not addresses:
                if self._service_info is None:
                    self._report(
                        f"{self._name} has no network address to announce yet via mDNS, it "
                        f"tries again every {RETRY_INTERVAL_SEC:.0f} s."
                    )
                else:
                    self._report(
                        f"{self._name} has no network address anymore, it keeps the last mDNS "
                        f"announcement and checks again every {RETRY_INTERVAL_SEC:.0f} s."
                    )
                return
            if interfaces is None:
                self._report(
                    f"{self._name} is not announced via mDNS: mdns_host '{self._mdns_host}' is "
                    f"no address of this host, and {self._name} listens on no address of a "
                    f"network interface ('{self._host}') to announce it on. It checks again "
                    f"every {RETRY_INTERVAL_SEC:.0f} s."
                )
                return
            if self._service_info is None:
                await self._register(addresses, interfaces)
            elif set(addresses) != set(self._service_info.parsed_addresses()):
                await self._update(addresses, interfaces)
            self._problem = None
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self._report(
                f"{self._name} could not be announced via mDNS, it runs without it and tries "
                f"again every {RETRY_INTERVAL_SEC:.0f} s: {error}"
            )

    async def _register(self, addresses: list[str], interfaces: list[str]) -> None:
        """Open the sockets and register the service; close them again on a failure."""
        if self._instance_id is None:
            self._instance_id = await asyncio.to_thread(load_instance_id, self._data_folder)
        info = build_service_info(
            self._port,
            txt_properties(self._instance_id, self._dashboard_key, self._dashboard_port),
            self._instance_id,
            addresses,
            socket.gethostname(),
        )
        # Zeroconf binds to the running event loop, so it is created here and not in a worker
        # thread. Creating it only opens and configures sockets, which does not block.
        self._zeroconf = AsyncZeroconf(interfaces=interfaces, ip_version=_ip_version(addresses))
        self._interfaces = interfaces
        try:
            # The first await probes the name, the second waits for the announcements.
            await (await self._zeroconf.async_register_service(info, allow_name_change=True))
        except BaseException:
            await self._close()
            raise
        self._service_info = info
        logger.info(
            f"{self._name} announced via mDNS as '{info.name}' on {', '.join(addresses)} "
            f"port {self._port}, listening on {', '.join(interfaces)}."
        )

    async def _update(self, addresses: list[str], interfaces: list[str]) -> None:
        """Announce changed addresses of the registered service."""
        if self._zeroconf is None or self._service_info is None:
            return
        if interfaces != self._interfaces:
            await self._zeroconf.async_update_interfaces(
                interfaces=interfaces, ip_version=_ip_version(addresses)
            )
            self._interfaces = interfaces
        announced = self._service_info.addresses
        self._service_info.addresses = [ipaddress.ip_address(a).packed for a in addresses]
        try:
            await (await self._zeroconf.async_update_service(self._service_info))
        except BaseException:
            # Keep the announced addresses, so the next refresh tries the update again.
            self._service_info.addresses = announced
            raise
        logger.info(f"mDNS announcement of {self._name} updated to {', '.join(addresses)}.")

    async def _close(self) -> None:
        """Release the sockets within ``STOP_TIMEOUT_SEC``; log a warning instead of raising."""
        zeroconf, self._zeroconf = self._zeroconf, None
        self._interfaces = None
        if zeroconf is None:
            return
        try:
            async with asyncio.timeout(STOP_TIMEOUT_SEC):
                await zeroconf.async_close()
        except Exception as error:
            logger.warning(f"mDNS sockets of {self._name} could not be closed cleanly: {error!r}")

    async def stop(self) -> None:
        """Withdraw the announcement and release the sockets; log a warning instead of raising.

        Takes at most ``2 * STOP_TIMEOUT_SEC``.
        """
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        info, self._service_info = self._service_info, None
        try:
            if info is not None and self._zeroconf is not None:
                async with asyncio.timeout(STOP_TIMEOUT_SEC):
                    await (await self._zeroconf.async_unregister_service(info))
                logger.info(f"mDNS announcement of {self._name} withdrawn.")
        except Exception as error:
            logger.warning(
                f"mDNS announcement of {self._name} could not be withdrawn cleanly: {error!r}"
            )
        finally:
            # Release the sockets also if the goodbye packets failed or took too long.
            await self._close()
