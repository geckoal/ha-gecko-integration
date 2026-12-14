"""Tests for the connectivity binary sensors."""
from __future__ import annotations

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

KEYS = ["gateway_status", "vessel_status", "transport_connection", "overall_connection"]


@pytest.mark.parametrize("key", KEYS)
async def test_binary_sensors_are_diagnostic_and_off_without_connection(
    hass: HomeAssistant, setup_integration: MockConfigEntry, key: str
) -> None:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "binary_sensor", "gecko", f"{setup_integration.entry_id}_42_{key}"
    )
    assert entity_id is not None

    entry = registry.async_get(entity_id)
    assert entry is not None
    assert entry.entity_category is EntityCategory.DIAGNOSTIC
    assert entry.translation_key == key
    assert hass.states.get(entity_id).state == STATE_OFF


@pytest.mark.parametrize("key", KEYS)
async def test_binary_sensors_on_when_connected(
    hass: HomeAssistant, connected_integration: MockConfigEntry, key: str
) -> None:
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", "gecko", f"{connected_integration.entry_id}_42_{key}"
    )
    assert hass.states.get(entity_id).state == STATE_ON
