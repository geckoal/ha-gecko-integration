"""Tests for the climate entity built from a temperature control zone."""
from __future__ import annotations

from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_HVAC_ACTION,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_TEMPERATURE,
    HVACAction,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from gecko_iot_client.models.temperature_control_zone import TemperatureControlZone
from gecko_iot_client.models.zone_types import ZoneType

ENTITY_ID = "climate.test_spa_thermostat_1"


async def _add_zone(hass: HomeAssistant, entry: MockConfigEntry, zone: TemperatureControlZone) -> None:
    coordinator = entry.runtime_data.coordinators[0]
    coordinator._zones = {ZoneType.TEMPERATURE_CONTROL_ZONE: [zone]}
    await coordinator._async_handle_zone_update({"last_update": "zone_update"})
    await hass.async_block_till_done()


def _zone(status: int) -> TemperatureControlZone:
    return TemperatureControlZone(
        "1",
        {
            "minTemperatureSetPointC": 26.0,
            "maxTemperatureSetPointC": 40.0,
            "temperature_": 37.5,
            "set_point": 38.0,
            "status_": status,
        },
    )


async def test_climate_exposes_temperatures_in_celsius(
    hass: HomeAssistant, connected_integration: MockConfigEntry
) -> None:
    await _add_zone(hass, connected_integration, _zone(status=1))

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.attributes[ATTR_CURRENT_TEMPERATURE] == 37.5
    assert state.attributes[ATTR_TEMPERATURE] == 38.0
    assert state.attributes[ATTR_MIN_TEMP] == 26.0
    assert state.attributes[ATTR_MAX_TEMP] == 40.0
    assert state.attributes[ATTR_HVAC_ACTION] == HVACAction.HEATING


async def test_climate_keeps_heat_source_and_eco_attributes(
    hass: HomeAssistant, connected_integration: MockConfigEntry
) -> None:
    await _add_zone(hass, connected_integration, _zone(status=8))

    attributes = hass.states.get(ENTITY_ID).attributes
    assert attributes["heat_source"] == "none"
    assert attributes["heat_pump_error"] is True
    assert "eco_mode" in attributes
