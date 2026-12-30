"""Ebyte NA111-A: RS485 to Ethernet Modbus gateway, monitored.

The controller only watches the gateway: it reports whether the Modbus TCP port and the web
interface answer, and the model, firmware and MAC address the web interface tells. It has no
readings (no shared data keys), sends no Modbus request and never logs in. A check is one TCP
connection to the Modbus port, closed at once, and one GET of ``/3.json`` from the web interface,
at most once a minute, also after a failure. Of ``/3.json`` only the fields ``__02`` (model),
``__04`` (firmware) and ``__05`` (MAC) are kept: the page also holds the web password (DC9).

Device discovery ``modbus:tcp`` recognises the gateway by the same page (``HTTP_PROBES``), lists
it as a Modbus gateway and scans its RS485 bus for devices.
"""

import re
import socket
from dataclasses import dataclass
from typing import Any, ClassVar, Literal, Optional, cast

from aeoz.adapter.controllers.controlabc import (
    ControlDiagnosticLog,
    ControllerBase,
    ControllerBaseSettings,
    ControlSharedDataStore,
    DeviceDescription,
    HttpAnswer,
    HttpProbe,
    MonitorThreadBase,
    ProbeIdentity,
)
from aeoz.adapter.controllers.controlhttp import http_get
from aeoz.core.pydantic import Field

#: Page of the web interface with the device information.
INFO_PATH = "/3.json"
#: Fields of ``INFO_PATH`` that are kept, by name; every other field is dropped (DC9).
MODEL_FIELD = "__02"
FIRMWARE_FIELD = "__04"
MAC_FIELD = "__05"
#: Model the web interface tells for the NA111-A.
MODEL = "NA111"
#: Shortest time between two checks: the web interface may disturb the gateway when asked often.
MIN_POLL_INTERVAL_S = 60.0
#: Timeout of the TCP connection to the Modbus port and of the GET: a check that hangs must end
#: well within the 10 s a stop of the thread waits.
CONNECT_TIMEOUT_S = 3.0


@dataclass(frozen=True)
class Na111Info:
    """What the web interface of an NA111-A tells: only the allowlisted fields.

    Attributes:
        model: Model, e.g. "NA111".
        firmware: Firmware version, e.g. "9013-2-12".
        mac: MAC address, e.g. "02-00-00-00-00-01".
    """

    model: str
    firmware: str
    mac: str


def decode_info(text: str) -> Na111Info:
    """The device information of ``/3.json``, only the allowlisted fields.

    ``/3.json`` is JavaScript, not JSON: it sets ``dat0``, a string with the first fields of the
    device settings in JSON notation, which the web page joins with the strings of the next
    files. Only the three named fields are taken from it; nothing else is parsed or kept.

    Args:
        text: Body of ``/3.json``.

    Returns:
        Model, firmware and MAC address.

    Raises:
        ValueError: A field is missing or empty, or the page names another model.
    """
    values = []
    for name in (MODEL_FIELD, FIRMWARE_FIELD, MAC_FIELD):
        found = re.search(rf'"{name}"\s*:\s*"([^"\\]*)"', text)
        if found is None or not found.group(1).strip():
            raise ValueError(f"Field {name} missing.")
        values.append(found.group(1).strip())
    model, firmware, mac = values
    if model != MODEL:
        raise ValueError(f"Model {model!r}, not {MODEL}.")
    return Na111Info(model, firmware, mac)


def identify(answer: HttpAnswer) -> Optional[ProbeIdentity]:
    """The web probe of device discovery: the NA111-A by its ``/3.json``; None: another device."""
    if answer.status != 200:
        return None
    info = decode_info(answer.text)  # a ValueError: not this device
    return ProbeIdentity("Ebyte", "NA111-A", version=info.firmware, unique=info.mac)


class EbyteNa111aSettings(ControllerBaseSettings):
    """Settings of the Ebyte NA111-A monitor."""

    controller_type: Literal["ebyte:na111-a"] = Field(
        json_schema_extra={
            "description": "Controller type: selects the device and the settings of the controller.",
            "examples": ["ebyte:na111-a"],
        },
    )
    host: str = Field(
        json_schema_extra={
            "diagnostics": "omit",
            "description": "Host name or IPv4 address of the gateway.",
            "examples": ["192.168.1.5"],
        },
    )
    port: int = Field(
        default=8887,
        ge=1,
        le=65535,
        json_schema_extra={
            "diagnostics": "omit",
            "description": "Modbus TCP port of the gateway, as set in its web interface.",
            "examples": [8887],
        },
    )
    web_port: int = Field(
        default=80,
        ge=1,
        le=65535,
        json_schema_extra={
            "diagnostics": "omit",
            "description": "TCP port of the web interface of the gateway.",
            "examples": [80],
        },
    )
    poll_interval: float = Field(
        default=MIN_POLL_INTERVAL_S,
        ge=MIN_POLL_INTERVAL_S,
        json_schema_extra={
            "description": "Seconds between two checks of the gateway, at least 60.",
            "examples": [60.0],
        },
    )


class EbyteNa111aThread(MonitorThreadBase):
    """Checks the Modbus port and the web interface of the gateway, at most once a minute.

    A check that fails raises: the base class reports the error and checks again after
    ``poll_interval``, not sooner.
    """

    def __init__(
        self,
        device_id: str,
        shared_data: ControlSharedDataStore,
        diagnostic_log: ControlDiagnosticLog,
        *,
        host: str,
        port: int = 8887,
        web_port: int = 80,
        poll_interval: float = MIN_POLL_INTERVAL_S,
    ) -> None:
        super().__init__(
            device_id,
            shared_data,
            diagnostic_log,
            poll_interval=poll_interval,
            reconnect_backoff=(poll_interval,),
        )
        self._host = host
        self._port = port
        self._web_port = web_port

    def _connect(self) -> None:
        """Nothing to open: every check connects anew."""

    def _disconnect(self) -> None:
        """Nothing to close."""

    def _read_status(self) -> dict[str, Any]:
        """Check the gateway; the status values, not published (DC7).

        Raises:
            OSError: The Modbus port refused or did not answer.
            ConnectionError: The web interface gave no answer.
            ValueError: The web interface gave no NA111 device information.
        """
        info = self.check()
        return {
            "modbus_port": "reachable",
            "web_interface": "reachable",
            "model": info.model,
            "firmware": info.firmware,
            "mac": info.mac,
        }

    def check(self) -> Na111Info:
        """One check: a TCP connection to the Modbus port, one GET of ``/3.json``.

        Returns:
            The device information of the web interface.

        Raises:
            OSError: The Modbus port refused or did not answer.
            ConnectionError: The web interface gave no answer.
            ValueError: The web interface gave no NA111 device information.
        """
        with socket.create_connection((self._host, self._port), timeout=CONNECT_TIMEOUT_S):
            pass  # reachable; no Modbus request
        answer = http_get(
            self._host,
            self._web_port,
            INFO_PATH,
            timeout_s=CONNECT_TIMEOUT_S,
            stop=self._stop_event,
        )
        if answer is None:
            raise ConnectionError(f"No answer of the web interface on port {self._web_port}.")
        if answer.status != 200:
            raise ValueError(f"The web interface answered {INFO_PATH} with HTTP {answer.status}.")
        return decode_info(answer.text)


class EbyteNa111a(ControllerBase):
    """Ebyte NA111-A, monitored: reachability, model, firmware and MAC address.

    Monitor only: no readings, no plan, no writes. Device discovery recognises the gateway by its
    web interface and scans its bus.
    """

    Settings: ClassVar[type[EbyteNa111aSettings]] = EbyteNa111aSettings
    DEVICE_DESCRIPTION: ClassVar[Optional[DeviceDescription]] = DeviceDescription(
        vendor="Ebyte",
        product="NA111-A",
        product_url="https://www.cdebyte.com/products/NA111-A",
        image_url="https://www.cdebyte.com/Uploadfiles/Picture/2023-9-14/20239141139579434.jpg",
        doc_page="eos/adapter/control/ebytena111a",
        validated_with="Ebyte NA111-A, firmware 9013-2-12",
    )
    PROVIDED_DATA_KEYS: ClassVar[tuple[str, ...]] = ()
    HTTP_PROBES: ClassVar[tuple[HttpProbe, ...]] = (
        HttpProbe(80, INFO_PATH, identify, gateway=True),
    )

    @property
    def settings(self) -> EbyteNa111aSettings:
        """Settings snapshot, typed for this controller (checked against Settings in __init__)."""
        return cast(EbyteNa111aSettings, self._settings)

    def _create_control_thread(self) -> MonitorThreadBase:
        """Build a fresh, not yet started thread."""
        return EbyteNa111aThread(
            self.device_id,
            self.shared_data,
            self.diagnostic_log,
            host=self.settings.host,
            port=self.settings.port,
            web_port=self.settings.web_port,
            poll_interval=self.settings.poll_interval,
        )
