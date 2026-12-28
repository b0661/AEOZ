"""SMA Speedwire: the protocol envelope shared by all SMA devices, and its sockets.

A Speedwire datagram (UDP, port 9522) starts with the SMA signature, followed by tags: Tag0 with
the group, SMA Net 2 data tags whose payload starts with a protocol ID (0x6069 energy meter,
0x6065 inverter), and an end tag. This module reads the envelope and provides the sockets; the
protocols build on it: ``smaspeedwireemeter`` for energy meter telegrams, ``smaspeedwireinverter``
for the inverter protocol. It also holds the
Speedwire device discovery request and the start of its answer.

Protocol references:
    SMA, "SMA Energy Meter Meter Protocol", EMETER-Protocol-TI-en-10 (envelope).
    SMA, "Speedwire Device Discovery", SpeedwireDD-TI-en-10 (discovery request and answer).

This implementation is independently written against the published protocol descriptions and
uses only the Python standard library.
"""

import socket
import struct
from typing import Iterator

MULTICAST_ADDRESS = "239.12.255.254"
SPEEDWIRE_PORT = 9522
# Listen on all interfaces: the SMA Energy Meter multicasts on the LAN, and EOS
# has to search for it without knowing the interface in advance.
ANY_INTERFACE_IP = "0.0.0.0"  # noqa: S104
SMA_SIGNATURE = b"SMA\x00"
TAG_END = 0x0000
TAG0 = 0x02A0
TAG_SMA_NET2 = 0x0010

#: Speedwire discovery request: "SMA\0", tag 0x02A0 group 0xFFFFFFFF, discovery tag.
DISCOVERY_REQUEST = bytes.fromhex("534d4100000402a0ffffffff0000002000000000")
#: Start of a discovery answer: "SMA\0", tag 0x02A0 group 1, then the discovery tag.
DISCOVERY_ANSWER_PREFIX = bytes.fromhex("534d4100000402a000000001000200000001")


class SpeedwireDecodeError(ValueError):
    """Raised when a datagram is malformed or does not carry the expected protocol."""


def read_tags(packet: bytes) -> Iterator[tuple[int, bytes]]:
    """Yield (tag_id, payload) from the outer SMA tag envelope."""
    if len(packet) < 8 or packet[:4] != SMA_SIGNATURE:
        raise SpeedwireDecodeError("Missing SMA signature or truncated header")

    pos = 4
    while pos < len(packet):
        if len(packet) - pos < 4:
            raise SpeedwireDecodeError("Truncated Speedwire tag header")

        payload_length, tag_id = struct.unpack_from(">HH", packet, pos)
        pos += 4

        if payload_length == 0 and tag_id == TAG_END:
            if pos != len(packet):
                # Padding/trailing bytes are not part of the documented
                # envelope. Reject rather than silently parse ambiguous data.
                raise SpeedwireDecodeError("Unexpected bytes after end tag")
            return

        end = pos + payload_length
        if end > len(packet):
            raise SpeedwireDecodeError("Speedwire tag exceeds datagram length")

        yield tag_id, packet[pos:end]
        pos = end

    raise SpeedwireDecodeError("Missing Speedwire end tag")


def data_payloads(packet: bytes) -> list[bytes]:
    """Return the payloads of the SMA Net 2 data tags of a datagram, after checking Tag0.

    Each payload starts with its protocol ID (two bytes). Unknown outer tags are ignored.

    Raises:
        SpeedwireDecodeError: If the envelope cannot be read, Tag0 is missing or malformed, or
            the datagram has no SMA Net 2 data tag.
    """
    payloads: list[bytes] = []
    saw_tag0 = False

    for tag_id, payload in read_tags(packet):
        if tag_id == TAG0:
            if len(payload) != 4:
                raise SpeedwireDecodeError("Unexpected Tag0 payload length")
            saw_tag0 = True
        elif tag_id == TAG_SMA_NET2:
            payloads.append(payload)

    if not saw_tag0:
        raise SpeedwireDecodeError("Missing Speedwire Tag0")
    if not payloads:
        raise SpeedwireDecodeError("Missing SMA Net 2 data tag")
    return payloads


class SpeedwireSocket:
    """UDP socket on the Speedwire port that joins the multicast group and receives datagrams."""

    def __init__(
        self,
        interface_ip: str = ANY_INTERFACE_IP,
        *,
        multicast_address: str = MULTICAST_ADDRESS,
        port: int = SPEEDWIRE_PORT,
        timeout: float = 3.0,
        bind_address: str = "",
    ) -> None:
        """Configure the socket.

        Args:
            interface_ip: Local IPv4 address to join multicast on. Use
                ``0.0.0.0`` for the OS-selected default interface.
            multicast_address: Speedwire multicast group.
            port: UDP port (normally 9522).
            timeout: Socket timeout in seconds.
            bind_address: Local address the socket binds to; empty: all, which also receives
                telegrams a meter sends by unicast. The multicast address receives only the
                group's datagrams (not possible on Windows).
        """
        self.interface_ip = interface_ip
        self.multicast_address = multicast_address
        self.port = port
        self.timeout = timeout
        self.bind_address = bind_address
        self._socket: socket.socket | None = None

    def open(self) -> None:
        """Open the UDP socket and join the multicast group."""
        if self._socket is not None:
            return

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.bind_address, self.port))
            membership = struct.pack(
                "=4s4s",
                socket.inet_aton(self.multicast_address),
                socket.inet_aton(self.interface_ip),
            )
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
            sock.settimeout(self.timeout)
        except Exception:
            sock.close()
            raise
        self._socket = sock

    def close(self) -> None:
        """Leave multicast and close the socket."""
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def fileno(self) -> int:
        """File descriptor of the open socket, e.g. to wait for telegrams with ``selectors``."""
        if self._socket is None:
            raise RuntimeError("Listener socket is not open")
        return self._socket.fileno()

    def __enter__(self) -> "SpeedwireSocket":
        self.open()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def receive_datagram(self) -> tuple[bytes, str] | None:
        """Receive one raw datagram and its sender address; return None on timeout."""
        if self._socket is None:
            self.open()
        sock = self._socket
        if sock is None:
            raise RuntimeError("Listener socket failed to initialize")
        try:
            packet, address = sock.recvfrom(65535)
        except TimeoutError:
            return None
        return packet, str(address[0])


class SpeedwireRequestSocket:
    """UDP socket for requests, bound to the interface on an ephemeral port; non-blocking."""

    def __init__(self, interface_ip: str) -> None:
        """Open the socket, bound to ``(interface_ip, 0)``, multicast TTL 1 and no loopback.

        Args:
            interface_ip: Local IPv4 address to send from; ``0.0.0.0`` for the default interface.

        Raises:
            OSError: If the socket cannot be opened or bound.
        """
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            # The meter controllers of this host need not see the request.
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
            self._socket.bind((interface_ip, 0))
            if interface_ip != ANY_INTERFACE_IP:
                self._socket.setsockopt(
                    socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface_ip)
                )
            self._socket.setblocking(False)
        except OSError:
            self._socket.close()
            raise

    def fileno(self) -> int:
        """File descriptor of the socket, e.g. to wait for answers with ``selectors``."""
        return self._socket.fileno()

    def sendto(self, data: bytes, target: tuple[str, int]) -> None:
        """Send one datagram to ``(address, port)``.

        Raises:
            OSError: If it cannot be sent, e.g. without a route for multicast.
        """
        self._socket.sendto(data, target)

    def receive_datagram(self) -> tuple[bytes, str] | None:
        """One datagram and its sender address; None if none is waiting."""
        try:
            packet, address = self._socket.recvfrom(1500)
        except OSError:
            return None
        return packet, str(address[0])

    def __enter__(self) -> "SpeedwireRequestSocket":
        return self

    def __exit__(self, *exc: object) -> None:
        self._socket.close()
