"""Exercise the Home Assistant number service through the real EyBond executor."""

from types import SimpleNamespace

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components import svitgrid
from custom_components.svitgrid.const import DOMAIN
from custom_components.svitgrid.executors.smg_settings_executor import EybondSmgSettingsExecutor
from custom_components.svitgrid.eybond_at.identity import REG_PROTOCOL
from custom_components.svitgrid.eybond_at.smg_settings import (
    MAX_MAINS_CHARGE_CURRENT,
    smg_ii_protocol_number,
)
from custom_components.svitgrid.lifecycle import LifecycleState
from tests.test_smg_settings_executor import FakeLink, bench_registers


@pytest.mark.asyncio
async def test_number_service_writes_and_verifies_mains_charge_current(
    hass, enable_custom_integrations, monkeypatch
):
    inverter_id = "eybond"
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={
            "inverters": [
                {"inverter_id": inverter_id, "brand": "Anenji"},
                {"inverter_id": "relay", "brand": "Other"},
            ]
        },
    )
    entry.add_to_hass(hass)
    link = FakeLink({**bench_registers(), REG_PROTOCOL: smg_ii_protocol_number})
    hub = SimpleNamespace(session=link, session_for=lambda serial: hub.session)
    executor = EybondSmgSettingsExecutor(hub=hub, inverter_serial="serial")
    lifecycle = LifecycleState()

    async def setup(hass, entry):
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
            "executors_by_inverter": {inverter_id: executor, "relay": object()},
            "lifecycle": lifecycle,
        }
        await hass.config_entries.async_forward_entry_setups(entry, ["number"])
        return True

    async def unload(hass, entry):
        return await hass.config_entries.async_unload_platforms(entry, ["number"])

    monkeypatch.setattr(svitgrid, "async_setup_entry", setup)
    monkeypatch.setattr(svitgrid, "async_unload_entry", unload)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    (state,) = hass.states.async_all("number")
    entity_id = state.entity_id
    assert float(state.state) == 30

    async def set_value(value):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
        )

    for target in (20, 45):
        await set_value(target)
        assert float(hass.states.get(entity_id).state) == target

    address = MAX_MAINS_CHARGE_CURRENT.address
    assert link.writes == [(address, 200), (address, 450)]

    link.read_only.add(address)
    with pytest.raises(HomeAssistantError, match="but it holds 450"):
        await set_value(20)
    assert float(hass.states.get(entity_id).state) == 45

    assert await async_setup_component(hass, "homeassistant", {})
    hub.session = None
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.get(entity_id).attributes["restored"] is True
