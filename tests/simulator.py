"""A Deye logger on the air, for the tests that run the real link and coordinator over Home Assistant's Bluetooth stack.

The logger speaks the console of docs/protocol.md: AT commands written to the write characteristic, each carrying a
Modbus RTU frame (slave 1, CRC-16/Modbus, low byte first), answered on the notify characteristic.  Its inverter is a
register file.  A proxy hears the logger's advertisement and offers the connection the way an ESPHome Bluetooth proxy
does: a remote scanner whose connector names LoggerClient, so Home Assistant's own Bluetooth stack makes the connection.
"""
import asyncio
import struct
from collections.abc import Callable
from typing import Any

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.client import BaseBleakClient
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError
from bluetooth_data_tools import monotonic_time_coarse
from habluetooth import BaseHaRemoteScanner, HaBluetoothConnector

from custom_components.deye_bluetooth import protocol as p

ADDRESS = "5A:5A:00:00:00:01"
SERVICE_UUID = "00000922-0000-1000-8000-00805f9b34fb"
LOGGER_NAME = "DYDA_WiBLE_1.6.2"
PROXY_SOURCE = "simulated-proxy"
SLAVE = 1
READ, WRITE = 0x03, 0x10
ILLEGAL_ADDRESS = 0x02
HANDSHAKE = "+ok=21521,21521"
DROP, GARBLED = "drop", "garbled"


def crc16(data: bytes) -> bytes:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, "little")


def _ok(body: bytes) -> str:
    return "+ok=" + (body + crc16(body)).hex().upper()


def _exception(function: int, code: int) -> str:
    return _ok(bytes((SLAVE, function | 0x80, code)))


class Logger:
    """One logger: its inverter's registers, and the faults a test sets up for it.

    fail_next(kind, fault) makes the next command of that kind (handshake, read or write) misbehave once.
    """

    def __init__(self, registers: dict[int, int] | None = None) -> None:
        self.registers: dict[int, int] = dict(registers or {})
        self.refused: set[int] = set()
        self.ignored_writes: set[int] = set()
        self.characteristics: dict[str, tuple[str, ...]] = {p.WRITE_CHAR: ("write",), p.NOTIFY_CHAR: ("notify",)}
        self.refuse_connections = False
        self.fail_notify = False
        self.disconnect_hangs = False
        self.hold_disconnect = asyncio.Event()
        self.disconnects = 0
        self.sent: list[str] = []
        self.link: LoggerClient | None = None
        self._faults: list[tuple[str, str]] = []

    @property
    def connected(self) -> bool:
        return self.link is not None

    def fail_next(self, kind: str, fault: str) -> None:
        self._faults.append((kind, fault))

    def notify(self, text: str) -> None:
        """An unsolicited notification on the console."""
        assert self.link is not None, "no central is connected"
        self.link.deliver(text)

    def services(self) -> BleakGATTServiceCollection:
        collection = BleakGATTServiceCollection()
        service = BleakGATTService(None, 1, SERVICE_UUID)
        collection.add_service(service)
        for handle, (uuid, properties) in enumerate(self.characteristics.items(), start=2):
            collection.add_characteristic(
                BleakGATTCharacteristic(None, handle, uuid, list(properties), lambda: 20, service)
            )
        return collection

    def _characteristic(self, role: str, default: str) -> str:
        return next((uuid for uuid, props in self.characteristics.items() if role in props), default)

    def receive(self, link: LoggerClient, uuid: str, payload: bytes) -> None:
        if uuid != self._characteristic("write", p.WRITE_CHAR):
            return
        command = payload.decode("ascii").strip()
        self.sent.append(command)
        kind, reply = self._answer(command)
        fault = self._take_fault(kind)
        if fault == DROP:
            link.drop()
        elif fault == GARBLED:
            link.deliver("+ERR")
        else:
            link.deliver(reply)

    def _take_fault(self, kind: str) -> str | None:
        for index, (wanted, fault) in enumerate(self._faults):
            if wanted == kind:
                del self._faults[index]
                return fault
        return None

    def _answer(self, command: str) -> tuple[str, str]:
        if command == "AT+DTYPE":
            return "handshake", HANDSHAKE
        _, _, args = command.partition("=")
        body = bytes.fromhex(args.split(",", 1)[1])[:-2]
        if body[1] == READ:
            return "read", self._read(body)
        return "write", self._write(body)

    def _read(self, body: bytes) -> str:
        start, count = struct.unpack(">HH", body[2:6])
        if any(register in self.refused for register in range(start, start + count)):
            return _exception(READ, ILLEGAL_ADDRESS)
        data = b"".join(self.registers.get(register, 0).to_bytes(2, "big") for register in range(start, start + count))
        return _ok(bytes((SLAVE, READ, 2 * count)) + data)

    def _write(self, body: bytes) -> str:
        start = struct.unpack(">H", body[2:4])[0]
        if start in self.refused:
            return _exception(WRITE, ILLEGAL_ADDRESS)
        if start not in self.ignored_writes:
            self.registers[start] = int.from_bytes(body[7:9], "big")
        return _ok(body[:6])


class LoggerClient(BaseBleakClient):
    """The GATT link to one logger, as a bleak backend: its console characteristics and their notifications."""

    proxy: Proxy

    def __init__(self, address_or_ble_device: Any, **kwargs: Any) -> None:
        super().__init__(address_or_ble_device, **kwargs)
        self._on_drop: Callable[[], None] | None = kwargs.get("disconnected_callback")
        self._logger: Logger | None = None
        self._callbacks: dict[str, Callable[[bytearray], Any]] = {}

    @property
    def is_connected(self) -> bool:
        return self._logger is not None

    @property
    def mtu_size(self) -> int:
        return 23

    async def pair(self, *args: Any, **kwargs: Any) -> None:
        raise BleakError("the logger has no pairing")

    async def unpair(self) -> None:
        raise BleakError("the logger has no pairing")

    async def read_gatt_char(self, characteristic: BleakGATTCharacteristic, **kwargs: Any) -> bytearray:
        raise BleakError("the console is written and notified, never read")

    async def read_gatt_descriptor(self, handle: int, **kwargs: Any) -> bytearray:
        raise BleakError("the console has no descriptors in use")

    async def write_gatt_descriptor(self, handle: int, data: bytes | bytearray) -> None:
        raise BleakError("the console has no descriptors in use")

    async def connect(self, pair: bool, **kwargs: Any) -> None:
        logger = self.proxy.loggers[self.address]
        if logger.refuse_connections:
            raise BleakError("the logger refused the connection")
        self._logger = logger
        logger.link = self
        self.services = logger.services()

    async def disconnect(self) -> None:
        logger = self._logger
        if logger is None:
            return
        logger.disconnects += 1
        if logger.disconnect_hangs:
            await logger.hold_disconnect.wait()
        self._forget()

    def _forget(self) -> None:
        if self._logger is not None and self._logger.link is self:
            self._logger.link = None
        self._logger = None
        self._callbacks.clear()

    async def start_notify(self, characteristic: BleakGATTCharacteristic, callback: Callable[..., Any], **kwargs: Any) -> None:
        if self._logger is None:
            raise BleakError("not connected")
        if self._logger.fail_notify:
            raise BleakError("the logger refused notifications")
        self._callbacks[characteristic.uuid] = callback

    async def stop_notify(self, characteristic: BleakGATTCharacteristic, **kwargs: Any) -> None:
        self._callbacks.pop(characteristic.uuid, None)

    async def write_gatt_char(
        self, characteristic: BleakGATTCharacteristic, data: bytes | bytearray, response: bool, **kwargs: Any
    ) -> None:
        if self._logger is None:
            raise BleakError("not connected")
        self._logger.receive(self, characteristic.uuid, bytes(data))

    def deliver(self, text: str) -> None:
        logger = self._logger
        if logger is None:
            return
        callback = self._callbacks.get(logger._characteristic("notify", p.NOTIFY_CHAR))
        if callback is not None:
            callback(bytearray(text.encode("ascii")))

    def drop(self) -> None:
        """The logger went out of range: the link is gone without a disconnect."""
        self._forget()
        if self._on_drop is not None:
            self._on_drop()


class Proxy(BaseHaRemoteScanner):
    """A Bluetooth proxy in range of the loggers it has heard."""

    def __init__(self) -> None:
        self.loggers: dict[str, Logger] = {}
        client = type("ProxyClient", (LoggerClient,), {"proxy": self})
        super().__init__(
            source=PROXY_SOURCE,
            adapter=PROXY_SOURCE,
            connectable=True,
            connector=HaBluetoothConnector(client=client, source=PROXY_SOURCE, can_connect=lambda: True),
        )

    def hear(self, logger: Logger, address: str = ADDRESS) -> None:
        self.loggers[address] = logger
        self._async_on_advertisement(
            address=address,
            rssi=-60,
            local_name=LOGGER_NAME,
            service_uuids=[SERVICE_UUID],
            service_data={},
            manufacturer_data={},
            tx_power=None,
            details={},
            advertisement_monotonic_time=monotonic_time_coarse(),
        )
