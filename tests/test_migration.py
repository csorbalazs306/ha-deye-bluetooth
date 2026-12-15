"""The entry migration: an entry already at the current version is left as it is."""
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.deye_bluetooth import DOMAIN, async_migrate_entry


async def test_entry_at_the_current_version_keeps_its_options(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, data={"address": "AA:BB:CC:DD:EE:01", "entity_prefix": "deye"},
        options={"allow_writes": True, "stale_limit": 5},
    )
    assert await async_migrate_entry(hass, entry)
    assert entry.version == 2
    assert dict(entry.options) == {"allow_writes": True, "stale_limit": 5}


async def test_v1_entry_drops_removed_options_and_keeps_valid_ones(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=1, data={"address": "AA:BB:CC:DD:EE:01", "entity_prefix": "deye"},
        options={"allow_writes": True, "scan_interval": 30, "grid_min_voltage": 180, "stale_limit": 5},
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry)
    assert entry.version == 2
    assert dict(entry.options) == {"allow_writes": True, "scan_interval": 30}
