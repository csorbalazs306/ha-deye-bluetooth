"""The Deye Wi-Fi/BLE logger's Bluetooth console: framing only, no I/O.

The logger (DYDA_WiBLE_1.6.2) passes Modbus RTU frames to the inverter through
an AT command on its GATT console (protocol after PetePeter/deye-bluetooth,
confirmed on a real logger):

    AT+DTYPE\\n                        -> +ok=21521,21521   (handshake)
    AT+INVDATA=8,<func 03 frame>\\n     -> +ok=<response>    (read)
    AT+INVDATA=11,<func 10 frame>\\n    -> +ok=<ack>         (write one register)

Frames are hex, slave 1, CRC-16/Modbus low byte first.  Kept free of Home
Assistant imports so the tests run without it.
"""
from __future__ import annotations

import re

SLAVE = 1
WRITE_CHAR = "0000fec7-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR = "0000fed8-0000-1000-8000-00805f9b34fb"
MODBUS_MAX_READ = 125
READ, WRITE = 0x03, 0x10
MAX_READ = 16

_HANDSHAKE = re.compile(r"\+ok=\d+,\d+")


class LinkError(Exception):
    """No link, no reply, or a reply that makes no sense."""


class RegisterRejected(Exception):
    """The inverter answered with a Modbus exception: the link is fine, the register refused the request.

    Not a LinkError: a refusal is never a reason to reconnect or to retry the write.
    """


def crc16(data: bytes) -> bytes:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return bytes((crc & 0xFF, crc >> 8))


def _frame(body: bytes) -> bytes:
    return body + crc16(body)


def _address_word(address: int) -> bytes:
    if not 0 <= address <= 0xFFFF:
        raise ValueError(f"register address {address} out of 0..65535")
    return address.to_bytes(2, "big")


def read_frame(address: int, count: int, slave: int = SLAVE, max_read: int = MAX_READ) -> bytes:
    if not 1 <= count <= max_read:
        raise ValueError(f"read of {count} registers (1..{max_read})")
    return _frame(bytes((slave, READ)) + _address_word(address) + count.to_bytes(2, "big"))


def write_frame(address: int, value: int, slave: int = SLAVE) -> bytes:
    """Function 0x10 for one register (what the Deye app sends)."""
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"register value {value} out of 0..65535")
    return _frame(bytes((slave, WRITE)) + _address_word(address) + b"\x00\x01\x02" + value.to_bytes(2, "big"))


def at_command(frame: bytes) -> bytes:
    return b"AT+INVDATA=%d,%s\n" % (len(frame), frame.hex().upper().encode())


def is_handshake(reply: str) -> bool:
    return _HANDSHAKE.fullmatch(reply.strip()) is not None


def _body(reply: str) -> bytes:
    reply = reply.strip()
    if not reply.startswith("+ok="):
        raise LinkError(f"no +ok= in {reply!r}")
    try:
        raw = bytes.fromhex(reply[4:])
    except ValueError as exc:
        raise LinkError(f"not hex: {reply!r}") from exc
    if len(raw) < 5:
        raise LinkError(f"too short: {reply!r}")
    body, crc = raw[:-2], raw[-2:]
    if crc16(body) != crc:
        raise LinkError(f"CRC mismatch: {reply!r}")
    if body[1] & 0x80:
        raise RegisterRejected(f"Modbus exception 0x{body[2]:02X} (function 0x{body[1] & 0x7F:02X})")
    return body


def parse_read(reply: str, count: int) -> list[int]:
    body = _body(reply)
    if body[1] != READ or body[2] != 2 * count or len(body) != 3 + 2 * count:
        raise LinkError(f"not a read of {count} registers: {reply!r}")
    return [int.from_bytes(body[i:i + 2], "big") for i in range(3, len(body), 2)]


def check_write_ack(reply: str, frame: bytes) -> None:
    body = _body(reply)
    if body[1] != WRITE or body[2:6] != frame[2:6]:
        raise LinkError(f"write not acknowledged: {reply!r}")
