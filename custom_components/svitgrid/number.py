"""Writable Home Assistant settings for Svitgrid inverters."""

from __future__ import annotations

from datetime import timedelta
from math import isfinite

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfElectricCurrent
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .executors.smg_settings_executor import EybondSmgSettingsExecutor, NoCollectorConnected
from .eybond_at.session import TransactionFailed
from .eybond_at.smg_settings import MAX_MAINS_CHARGE_CURRENT
from .lifecycle import LifecycleState

SCAN_INTERVAL = timedelta(seconds=60)
_READ_ERRORS = (NoCollectorConnected, TransactionFailed, TimeoutError)


class SvitgridMainsChargeCurrent(NumberEntity):
    """Maximum battery charging current supplied by the utility charger."""

    _attr_has_entity_name = True
    _attr_name = "Grid charging current limit"
    _attr_translation_key = "max_mains_charge_current"
    _attr_device_class = NumberDeviceClass.CURRENT
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_native_min_value = MAX_MAINS_CHARGE_CURRENT.to_display(MAX_MAINS_CHARGE_CURRENT.raw_min)
    _attr_native_max_value = MAX_MAINS_CHARGE_CURRENT.to_display(MAX_MAINS_CHARGE_CURRENT.raw_max)
    _attr_native_step = MAX_MAINS_CHARGE_CURRENT.scale

    def __init__(
        self,
        executor: EybondSmgSettingsExecutor,
        lifecycle: LifecycleState | None,
        entry_id: str,
        inverter_id: str,
        label: str,
    ) -> None:
        self._executor = executor
        self._lifecycle = lifecycle
        self._attr_native_value = None
        self._attr_unique_id = f"{entry_id}_{inverter_id}_max_mains_charge_current"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, inverter_id)},
            name=label,
            manufacturer="Svitgrid",
            model="HA Add-on",
        )

    @property
    def available(self) -> bool:
        return self.native_value is not None and (self._lifecycle is None or self._lifecycle.active)

    async def async_update(self) -> None:
        if self._lifecycle is not None and not self._lifecycle.active:
            self._attr_native_value = None
            return
        try:
            self._attr_native_value = await self._executor.read_mains_charge_current()
        except _READ_ERRORS:
            self._attr_native_value = None

    async def async_set_native_value(self, value: float) -> None:
        if self._lifecycle is not None and not self._lifecycle.active:
            raise HomeAssistantError("Svitgrid inverter control is inactive")
        if not isfinite(value) or not self.native_min_value <= value <= self.native_max_value:
            raise HomeAssistantError("Grid charging current is outside the supported range")
        try:
            result = await self._executor.dispatch(
                "set_inverter_setting",
                {"setting": MAX_MAINS_CHARGE_CURRENT.key, "value": value},
            )
        except _READ_ERRORS as err:
            self._attr_native_value = None
            self.async_write_ha_state()
            raise HomeAssistantError(f"Could not set grid charging current: {err}") from err
        self._attr_native_value = result["readBack"]
        self.async_write_ha_state()
        if not result["ok"]:
            raise HomeAssistantError(result["message"] or "Could not verify grid charging current")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the setting on inverters with a local EyBond settings executor."""
    from . import _inverters_from_entry

    state = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    executors = state.get("executors_by_inverter", {})
    entities = []
    for inv in _inverters_from_entry(entry):
        inverter_id = inv["inverter_id"]
        executor = executors.get(inverter_id)
        if isinstance(executor, EybondSmgSettingsExecutor):
            label = f"{inv.get('brand') or 'Svitgrid'} {inv.get('model') or ''}".strip()
            entities.append(
                SvitgridMainsChargeCurrent(
                    executor, state.get("lifecycle"), entry.entry_id, inverter_id, label
                )
            )
    async_add_entities(entities, update_before_add=True)
