"""Dropdowns on the device page: the settings of the register map's selects."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DeyeCoordinator
from . import registers as r
from .entity import ControlEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(SettingSelect(coordinator, key, options) for key, options in coordinator.map.selects.items())


class SettingSelect(ControlEntity, SelectEntity):
    def __init__(self, coordinator: DeyeCoordinator, key: str, options: dict[int, str]) -> None:
        super().__init__(coordinator, key, "select")
        self._by_raw = options
        self._by_text = {text: raw for raw, text in options.items()}
        self._attr_options = list(options.values())
        self._mask = r.SELECT_MASKS.get(key, 0xFFFF)  # the bits this select owns
        self._enable = r.SELECT_ENABLE.get(key, 0)

    @property
    def current_option(self) -> str | None:
        raw = self.regs.get(self._value.reg)
        if raw is None:
            return None
        if self._enable and not raw & self._enable:
            return self._by_raw[0]  # disabled, whatever the other bits say
        return self._by_raw.get(raw & self._mask)

    async def async_select_option(self, option: str) -> None:
        raw, value = self.regs[self._value.reg], self._by_text[option]
        if self._enable and value == 0:
            await self._write(raw & ~self._enable)  # disable only: the other bits (the days) stay
            return
        await self._write((raw & ~self._mask) | value)
