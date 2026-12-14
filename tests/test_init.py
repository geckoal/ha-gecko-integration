"""Tests for config entry setup, unload and unique_id migration."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientResponseError, RequestInfo
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from yarl import URL

from custom_components.gecko.const import DOMAIN


def _response_error(status: int) -> ClientResponseError:
    info = RequestInfo(URL("https://example.invalid"), "POST", {}, URL("https://example.invalid"))
    return ClientResponseError(info, (), status=status)


async def test_setup_and_unload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    assert len(entry.runtime_data.coordinators) == 1
    assert entry.runtime_data.coordinators[0].monitor_id == "monitor-1"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_registers_vessel_device(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from homeassistant.helpers import device_registry as dr

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), setup_integration.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert device.identifiers == {(DOMAIN, "42")}
    assert device.name == "Test Spa"
    assert device.manufacturer == "Gecko"
    assert device.serial_number == "monitor-1"


async def test_setup_without_monitor_connection_retries(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
) -> None:
    mock_monitor_connection.return_value = False
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize("status", [401, 403])
async def test_setup_auth_failure_starts_reauth(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
    status: int,
) -> None:
    mock_livestream.side_effect = _response_error(status)
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_setup_network_error_retries(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
) -> None:
    mock_livestream.side_effect = ConnectionError("down")
    mock_config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unique_ids_migrate_from_vessel_name_to_vessel_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
) -> None:
    mock_config_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "light",
        DOMAIN,
        f"{mock_config_entry.entry_id}_Test Spa_light_1",
        config_entry=mock_config_entry,
    )

    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    migrated = registry.async_get(old.entity_id)
    assert migrated is not None
    assert migrated.unique_id == f"{mock_config_entry.entry_id}_42_light_1"
