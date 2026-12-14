"""Shared fixtures for the Gecko integration tests."""
from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gecko.connection_manager import (
    GeckoMonitorConnection,
    async_get_connection_manager,
)
from custom_components.gecko.const import DOMAIN

VESSEL = {
    "vesselId": 42,
    "monitorId": "monitor-1",
    "name": "Test Spa",
    "type": "spa",
    "protocolName": "in.touch 3",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Allow Home Assistant to load custom_components in every test."""


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a config entry with one vessel and a non-expired token."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Gecko - Test",
        unique_id="account-1",
        version=1,
        data={
            "auth_implementation": DOMAIN,
            "token": {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_at": 4102444800,
                "expires_in": 3600,
            },
            "vessels": [VESSEL],
            "account_id": "1",
        },
    )


@pytest.fixture
def mock_gecko_client() -> MagicMock:
    """Return a fake GeckoIotClient exposing what the entities read."""
    client = MagicMock()
    client.is_connected = True
    client.operation_mode_controller.mode_name = "Standard"
    client.connectivity_status.gateway_status = "connected"
    client.connectivity_status.vessel_status = "running"
    client.connectivity_status.transport_connected = True
    client.connectivity_status.is_fully_connected = True
    return client


@pytest.fixture
def mock_livestream() -> Generator[AsyncMock]:
    """Patch the livestream call so setup never touches the network."""
    with patch(
        "custom_components.gecko.api.OAuthGeckoApi.async_get_monitor_livestream",
        new_callable=AsyncMock,
        return_value={"brokerUrl": "wss://example.invalid/mqtt"},
    ) as mock:
        yield mock


@pytest.fixture
def mock_monitor_connection() -> Generator[AsyncMock]:
    """Patch the vessel connection setup so no MQTT client is created."""
    with patch(
        "custom_components.gecko.coordinator.GeckoVesselCoordinator.async_setup_monitor_connection",
        new_callable=AsyncMock,
        return_value=True,
    ) as mock:
        yield mock


@pytest.fixture
async def connected_integration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
    mock_gecko_client: MagicMock,
) -> MockConfigEntry:
    """Set up the integration with a fake, connected monitor connection."""

    async def _register_connection(*_args: object, **_kwargs: object) -> bool:
        manager = await async_get_connection_manager(hass)
        manager._connections[VESSEL["monitorId"]] = GeckoMonitorConnection(
            monitor_id=VESSEL["monitorId"],
            gecko_client=mock_gecko_client,
            websocket_url="wss://example.invalid/mqtt",
            vessel_name=VESSEL["name"],
            is_connected=True,
            connectivity_status=mock_gecko_client.connectivity_status,
        )
        return True

    mock_monitor_connection.side_effect = _register_connection
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_livestream: AsyncMock,
    mock_monitor_connection: AsyncMock,
) -> MockConfigEntry:
    """Set up the integration with a fake connection."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry
