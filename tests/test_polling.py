"""The polling behaviour inside a real Home Assistant: reconnect backoff, settings, availability and the alert."""
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.deye_bluetooth import DOMAIN
from tests.support import ADDRESS, _add, _age, _refresh, _written

OUT_OF_RANGE = patch("custom_components.deye_bluetooth.bluetooth.async_ble_device_from_address", return_value=None)


async def test_a_dropped_link_is_not_reconnected_during_its_backoff(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = True
    await _refresh(hass, coordinator)
    assert (coordinator.failures, link.connected) == (1, False)
    link.fail_reads = False
    connects = link.connects

    clock[0] = 1001.0
    await _refresh(hass, coordinator)
    assert link.connects == connects
    assert (coordinator.failures, coordinator.last_error) == (1, "no reply (test)")

    clock[0] = 1002.0
    await _refresh(hass, coordinator)
    assert link.connects == connects + 1
    assert (coordinator.failures, coordinator.last_error, link.connected) == (0, "", True)


async def test_failed_connections_wait_longer_each_time_up_to_a_minute(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = True
    await _refresh(hass, coordinator)
    link.fail_reads = False
    link.fail_connect = True
    connects = link.connects
    now = 1002.0
    for failures, wait in ((2, 4), (3, 8), (4, 16), (5, 32), (6, 60), (7, 60)):
        clock[0] = now
        await _refresh(hass, coordinator)
        assert (coordinator.failures, link.connects) == (failures, connects + failures - 1)
        clock[0] = now + wait - 1
        await _refresh(hass, coordinator)
        assert (coordinator.failures, link.connects) == (failures, connects + failures - 1)
        now += wait


async def test_a_logger_out_of_range_is_looked_for_at_every_poll(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    await link.close()
    connects = link.connects
    with patch("custom_components.deye_bluetooth.bluetooth.async_ble_device_from_address", return_value=None):
        await _refresh(hass, coordinator)
        assert coordinator.failures == 1
        assert "not in range" in coordinator.last_error
        await _refresh(hass, coordinator)
        assert coordinator.failures == 2
    assert link.connects == connects

    await _refresh(hass, coordinator)
    assert (link.connects, coordinator.failures) == (connects + 1, 0)


async def test_state_sensor_attributes_update_on_a_failed_live_poll(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    state = hass.states.get("sensor.deye_inverter_state")
    assert state.attributes["poll_failures"] == 0
    assert state.attributes["last_error"] is None
    link.fail_reads = True
    clock[0] += 1
    await _refresh(hass, coordinator)
    state = hass.states.get("sensor.deye_inverter_state")
    assert state.state == "standby"
    assert state.attributes["poll_failures"] == 1
    assert state.attributes["last_error"] == "no reply (test)"


async def test_state_sensor_updates_on_a_slow_only_poll(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass, scan_interval=600, settings_interval=60, stale_after=600, settings_stale_after=900)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.regs[500] = 2
    clock[0] += 60
    await _refresh(hass, coordinator)
    assert not coordinator.full_poll
    assert coordinator.slow_poll
    assert hass.states.get("sensor.deye_inverter_state").state == "normal"


async def test_the_first_failure_after_an_out_of_range_spell_waits_two_seconds(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    await link.close()
    with OUT_OF_RANGE:
        for _ in range(8):
            await _refresh(hass, coordinator)
    assert coordinator.failures == 8

    link.fail_connect = True
    await _refresh(hass, coordinator)
    assert coordinator.failures == 9
    clock[0] += 2
    link.fail_connect = False
    await _refresh(hass, coordinator)
    assert (link.connected, coordinator.failures) == (True, 0)


async def test_the_read_action_connects_during_a_backoff(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = True
    await _refresh(hass, coordinator)
    link.fail_reads = False
    connects = link.connects
    result = await hass.services.async_call(
        DOMAIN, "read_registers", {"address": 607, "count": 1}, blocking=True, return_response=True
    )
    assert result == {"address": 607, "values": [32]}
    assert link.connects == connects + 1


async def test_a_settings_entity_is_written_on_a_settings_poll_only(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator = entry.runtime_data
    with _written() as written:
        clock[0] += 16
        await _refresh(hass, coordinator)
    assert "sensor.deye_grid_power" in written
    assert "sensor.deye_inverter_battery_temperature" in written
    assert "number.deye_inverter_battery_low_soc" not in written

    with _written() as written:
        clock[0] += 300
        await _refresh(hass, coordinator)
    assert "number.deye_inverter_battery_low_soc" in written


async def test_a_setting_goes_unavailable_when_stale_without_a_settings_poll(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator = entry.runtime_data
    assert hass.states.get("number.deye_inverter_battery_low_soc").state == "10"
    _age(coordinator, 114, 1000)
    with _written() as written:
        clock[0] += 16
        await _refresh(hass, coordinator)
    assert hass.states.get("number.deye_inverter_battery_low_soc").state == "unavailable"
    assert "number.deye_inverter_battery_low_soc" in written
    assert "number.deye_inverter_max_sell_power" not in written

    with _written() as written:
        clock[0] += 300
        await _refresh(hass, coordinator)
    assert hass.states.get("number.deye_inverter_battery_low_soc").state == "10"
    assert "number.deye_inverter_battery_low_soc" in written


async def test_a_value_goes_unavailable_within_one_poll_when_its_block_is_stale(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass)
    coordinator = entry.runtime_data
    temperature = "sensor.deye_inverter_battery_temperature"
    assert hass.states.get(temperature).state != "unavailable"
    _age(coordinator, 586, 1000)
    clock[0] += 1
    await _refresh(hass, coordinator)
    assert hass.states.get(temperature).state == "unavailable"

    clock[0] += 15
    await _refresh(hass, coordinator)
    assert hass.states.get(temperature).state != "unavailable"


def _issue(hass: HomeAssistant, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"link_down_{entry.entry_id}")


async def test_a_logger_silent_for_the_alert_delay_raises_a_repairs_issue_until_it_answers(
    hass: HomeAssistant, clock
) -> None:
    entry = await _add(hass)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = True
    await _refresh(hass, coordinator)
    link.fail_reads, link.fail_connect = False, True
    for now in (1002.0, 1150.0, 1299.0):
        clock[0] = now
        await _refresh(hass, coordinator)
        assert _issue(hass, entry) is None

    clock[0] = 1300.0
    await _refresh(hass, coordinator)
    issue = _issue(hass, entry)
    assert issue is not None
    assert (issue.severity, issue.is_fixable, issue.translation_key) == (ir.IssueSeverity.WARNING, False, "link_down")
    assert issue.translation_placeholders == {"name": entry.title, "minutes": "5"}

    link.fail_connect = False
    clock[0] = 1400.0
    await _refresh(hass, coordinator)
    assert _issue(hass, entry) is None

    link.fail_reads = True
    clock[0] = 1401.0
    await _refresh(hass, coordinator)
    clock[0] = 1700.0
    await _refresh(hass, coordinator)
    assert _issue(hass, entry) is None
    clock[0] = 1701.0
    await _refresh(hass, coordinator)
    assert _issue(hass, entry) is not None


async def test_a_logger_that_never_answers_raises_the_issue_across_setup_retries(hass: HomeAssistant, clock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS, "entity_prefix": "deye"})
    entry.add_to_hass(hass)
    with OUT_OF_RANGE:
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        clock[0] = 1300.0
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _issue(hass, entry).translation_placeholders == {"name": entry.title, "minutes": "5"}

    assert await hass.config_entries.async_remove(entry.entry_id)
    assert _issue(hass, entry) is None


async def test_an_alert_delay_of_zero_raises_no_issue(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass, link_alert_after=0)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = link.fail_connect = True
    for now in (1000.0, 2000.0, 90000.0):
        clock[0] = now
        await _refresh(hass, coordinator)
    assert coordinator.failures == 3
    assert _issue(hass, entry) is None


async def test_unloading_the_entry_drops_its_issue(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass, link_alert_after=60)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = link.fail_connect = True
    await _refresh(hass, coordinator)
    clock[0] = 1060.0
    await _refresh(hass, coordinator)
    assert _issue(hass, entry).translation_placeholders["minutes"] == "1"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issue(hass, entry) is None


async def test_an_alert_delay_that_is_not_whole_minutes_is_shown_to_a_tenth(hass: HomeAssistant, clock) -> None:
    entry = await _add(hass, link_alert_after=100)
    coordinator, link = entry.runtime_data, entry.runtime_data.link
    link.fail_reads = link.fail_connect = True
    await _refresh(hass, coordinator)
    clock[0] = 1100.0
    await _refresh(hass, coordinator)
    assert _issue(hass, entry).translation_placeholders["minutes"] == "1.7"
