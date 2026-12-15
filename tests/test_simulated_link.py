"""The real link against the simulated logger: every way the console fails, and the ways it recovers."""
import asyncio

import pytest
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from custom_components.deye_bluetooth import protocol as p
from custom_components.deye_bluetooth.transport import Link, LinkError
from tests.simulator import ADDRESS, DROP, GARBLED, Logger, Proxy

pytestmark = pytest.mark.simulated_logger

OTHER_WRITE = "11111111-2222-3333-4444-555555555555"
OTHER_NOTIFY = "66666666-7777-8888-9999-aaaaaaaaaaaa"


def _device(hass: HomeAssistant):
    device = bluetooth.async_ble_device_from_address(hass, ADDRESS, connectable=True)
    assert device is not None
    return device


def _link(**changes) -> Link:
    options = {
        "slave": 1, "max_read": 16, "write_char": p.WRITE_CHAR, "notify_char": p.NOTIFY_CHAR,
        "reply_timeout": 1, "connect_attempts": 1,
    }
    return Link(**{**options, **changes})


async def test_reads_and_writes_registers_through_the_console(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({5: 1234, 6: 1})
    logger_proxy.hear(logger)
    link = _link()
    await link.connect(_device(hass))
    assert link.connected
    assert await link.read(5, 2) == [1234, 1]
    await link.write(6, 77)
    assert await link.read(6, 1) == [77]
    assert logger.registers[6] == 77
    await link.close()
    assert not link.connected
    assert not logger.connected


async def test_logger_refusing_the_connection_is_a_link_error(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger()
    logger.refuse_connections = True
    logger_proxy.hear(logger)
    link = _link()
    with pytest.raises(LinkError, match="connect failed"):
        await link.connect(_device(hass))
    assert not link.connected
    assert not logger.connected


async def test_notifications_refused_after_connecting_close_the_link(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger()
    logger.fail_notify = True
    logger_proxy.hear(logger)
    link = _link()
    with pytest.raises(LinkError, match="setup failed"):
        await link.connect(_device(hass))
    assert not link.connected
    assert not logger.connected


async def test_garbled_handshake_reply_on_the_configured_console(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger()
    logger.fail_next("handshake", GARBLED)
    logger_proxy.hear(logger)
    link = _link()
    with pytest.raises(LinkError, match="unexpected handshake reply"):
        await link.connect(_device(hass))
    assert not link.connected
    assert not logger.connected


async def test_scan_finds_the_console_when_the_configured_characteristics_are_missing(
    hass: HomeAssistant, logger_proxy: Proxy
) -> None:
    logger = Logger({5: 1234})
    logger_proxy.hear(logger)
    link = _link(write_char=OTHER_WRITE, notify_char=OTHER_NOTIFY)
    await link.connect(_device(hass))
    assert link.found_console == (p.WRITE_CHAR, p.NOTIFY_CHAR)
    assert await link.read(5, 1) == [1234]


async def test_custom_console_characteristics_on_the_logger(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({5: 1234})
    logger.characteristics = {OTHER_WRITE: ("write",), OTHER_NOTIFY: ("notify",)}
    logger_proxy.hear(logger)
    link = _link(write_char=OTHER_WRITE, notify_char=OTHER_NOTIFY)
    await link.connect(_device(hass))
    assert await link.read(5, 1) == [1234]


async def test_link_dropped_while_the_scan_probes_the_console(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger()
    logger.fail_next("handshake", DROP)
    logger_proxy.hear(logger)
    link = _link(write_char=OTHER_WRITE, notify_char=OTHER_NOTIFY)
    with pytest.raises(LinkError, match="link dropped"):
        await link.connect(_device(hass))
    assert not link.connected
    assert not logger.connected


async def test_disconnect_that_never_finishes_is_abandoned(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger()
    logger.disconnect_hangs = True
    logger_proxy.hear(logger)
    link = _link(reply_timeout=0.01)
    await link.connect(_device(hass))
    try:
        await link.close()
        assert not link.connected
        assert logger.disconnects == 1
    finally:
        logger.hold_disconnect.set()
        await asyncio.sleep(0)


async def test_command_after_the_link_dropped_is_a_link_error(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({5: 1234})
    logger_proxy.hear(logger)
    link = _link()
    await link.connect(_device(hass))
    logger.fail_next("read", DROP)
    with pytest.raises(LinkError, match="link dropped"):
        await link.read(5, 1)
    assert not link.connected
    with pytest.raises(LinkError, match="not connected"):
        await link.read(5, 1)


async def test_notification_with_no_command_waiting_is_ignored(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({5: 1234})
    logger_proxy.hear(logger)
    link = _link()
    await link.connect(_device(hass))
    logger.notify("+ok=0102")
    assert await link.read(5, 1) == [1234]
