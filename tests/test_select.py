"""Tests for the watercare mode select."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gecko.select import WATERCARE_MODE_OPTIONS

ENTITY_ID = "select.test_spa_watercare_mode"


async def test_select_entity_registered_as_config_category(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = er.async_get(hass).async_get(ENTITY_ID)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG
    assert entry.translation_key == "watercare_mode"
    assert hass.states.get(ENTITY_ID).attributes["options"] == WATERCARE_MODE_OPTIONS


async def test_select_reports_current_mode(
    hass: HomeAssistant, connected_integration: MockConfigEntry
) -> None:
    assert hass.states.get(ENTITY_ID).state == "Standard"


async def test_select_option_sets_mode_by_name(
    hass: HomeAssistant,
    connected_integration: MockConfigEntry,
    mock_gecko_client: MagicMock,
) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: ENTITY_ID, ATTR_OPTION: "Super Savings"},
        blocking=True,
    )

    mock_gecko_client.operation_mode_controller.set_mode_by_name.assert_called_once_with(
        "Super Savings"
    )


async def test_other_mode_is_not_selectable_and_shows_unknown(
    hass: HomeAssistant,
    mock_gecko_client: MagicMock,
    connected_integration: MockConfigEntry,
) -> None:
    from homeassistant.exceptions import ServiceValidationError

    assert "Other" not in hass.states.get(ENTITY_ID).attributes["options"]

    mock_gecko_client.operation_mode_controller.mode_name = "Other"
    coordinator = connected_integration.runtime_data.coordinators[0]
    await coordinator._async_handle_zone_update({"last_update": "zone_update"})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID).state == STATE_UNKNOWN

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {ATTR_ENTITY_ID: ENTITY_ID, ATTR_OPTION: "Other"},
            blocking=True,
        )
    mock_gecko_client.operation_mode_controller.set_mode_by_name.assert_not_called()


async def test_select_rejects_unknown_option(
    hass: HomeAssistant,
    connected_integration: MockConfigEntry,
    mock_gecko_client: MagicMock,
) -> None:
    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {ATTR_ENTITY_ID: ENTITY_ID, ATTR_OPTION: "Turbo"},
            blocking=True,
        )

    mock_gecko_client.operation_mode_controller.set_mode_by_name.assert_not_called()
