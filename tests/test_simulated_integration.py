"""The integration set up over the simulated Bluetooth link: the coordinator, the entities and the services."""
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import async_get_platforms
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.deye_bluetooth import DOMAIN
from custom_components.deye_bluetooth import options as o
from tests.simulator import ADDRESS, DROP, Logger, Proxy

pytestmark = pytest.mark.simulated_logger

FAST_OPTIONS = {o.LIVE_S: 15, o.REPLY_TIMEOUT: 1, o.CONNECT_ATTEMPTS: 1}
SOLAR_SELL = "switch.deye_inverter_solar_sell"


async def _start(hass: HomeAssistant, logger_proxy: Proxy, logger: Logger, *, writes: bool = False) -> MockConfigEntry:
    """The integration's entry, set up as Home Assistant sets it up, with the logger in range."""
    logger_proxy.hear(logger)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS, "entity_prefix": "deye"},
        options={**FAST_OPTIONS, o.WRITES: writes},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def _write(hass: HomeAssistant, address: int, value: int) -> None:
    await hass.services.async_call(DOMAIN, "write_register", {"address": address, "value": value}, blocking=True)


async def test_refused_device_type_leaves_its_block_unread_and_the_model_unknown(
    hass: HomeAssistant, logger_proxy: Proxy
) -> None:
    logger = Logger({607: 32, 3: 12594})
    logger.refused.add(0)
    entry = await _start(hass, logger_proxy, logger)
    assert hass.states.get("sensor.deye_grid_power").state == "32"
    assert hass.states.get("sensor.deye_inverter_serial").state == "unknown"
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device.model is None


async def test_select_whose_register_was_not_read_has_no_option(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({146: 0})
    logger.refused.add(146)
    await _start(hass, logger_proxy, logger)
    assert hass.states.get("select.deye_inverter_time_of_use").state == "unavailable"
    [select] = [platform for platform in async_get_platforms(hass, DOMAIN) if platform.domain == "select"]
    assert select.entities["select.deye_inverter_time_of_use"].current_option is None


async def test_program_time_out_of_range_is_unknown(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({148: 2500, 149: 630})
    await _start(hass, logger_proxy, logger)
    assert hass.states.get("time.deye_inverter_program_1_time").state == "unknown"
    assert hass.states.get("time.deye_inverter_program_2_time").state == "06:30:00"


async def test_setting_a_program_time_writes_the_register(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({148: 0})
    await _start(hass, logger_proxy, logger, writes=True)
    await hass.services.async_call(
        "time", "set_value", {"entity_id": "time.deye_inverter_program_1_time", "time": "06:30:00"}, blocking=True,
    )
    assert logger.registers[148] == 630
    assert hass.states.get("time.deye_inverter_program_1_time").state == "06:30:00"


async def test_settings_switch_turns_on_and_off(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({145: 0})
    entry = await _start(hass, logger_proxy, logger, writes=True)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SOLAR_SELL}, blocking=True)
    assert logger.registers[145] == 1
    assert hass.states.get(SOLAR_SELL).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": SOLAR_SELL}, blocking=True)
    assert logger.registers[145] == 0
    await entry.runtime_data.async_refresh()
    assert hass.states.get(SOLAR_SELL).state == "off"


async def test_write_is_retried_after_the_link_drops(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({6: 0})
    logger.fail_next("write", DROP)
    entry = await _start(hass, logger_proxy, logger, writes=True)
    with patch("custom_components.deye_bluetooth.asyncio.sleep", new=AsyncMock()):
        await _write(hass, 6, 77)
    assert logger.registers[6] == 77
    assert sum(command.startswith("AT+INVDATA=11,") for command in logger.sent) == 2
    assert entry.state is ConfigEntryState.LOADED


async def test_write_that_does_not_read_back_is_an_error(hass: HomeAssistant, logger_proxy: Proxy) -> None:
    logger = Logger({6: 0})
    logger.ignored_writes.add(6)
    await _start(hass, logger_proxy, logger, writes=True)
    with pytest.raises(HomeAssistantError, match="reads 0 after writing 77"):
        await _write(hass, 6, 77)
    assert logger.registers[6] == 0
