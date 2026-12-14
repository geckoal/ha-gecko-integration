"""Tests for the vessel coordinator's token refresh callback."""
from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def test_refresh_callback_returns_new_broker_url(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_livestream: AsyncMock
) -> None:
    coordinator = setup_integration.runtime_data.coordinators[0]
    mock_livestream.return_value = {"brokerUrl": "wss://example.invalid/fresh"}
    refresh = coordinator._create_refresh_token_callback("wss://example.invalid/stale")

    # The library calls it from its own thread, so it must not run on the loop.
    new_url = await hass.async_add_executor_job(refresh, None)

    assert new_url == "wss://example.invalid/fresh"
    mock_livestream.assert_awaited_with("monitor-1")


async def test_refresh_callback_returns_none_on_api_error(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_livestream: AsyncMock
) -> None:
    """Returning None (not the stale URL) lets the library back off, see #46."""
    coordinator = setup_integration.runtime_data.coordinators[0]
    mock_livestream.side_effect = ConnectionError("429")
    refresh = coordinator._create_refresh_token_callback("wss://example.invalid/stale")

    assert await hass.async_add_executor_job(refresh, None) is None


async def test_refresh_callback_returns_none_without_broker_url(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_livestream: AsyncMock
) -> None:
    coordinator = setup_integration.runtime_data.coordinators[0]
    mock_livestream.return_value = {}
    refresh = coordinator._create_refresh_token_callback("wss://example.invalid/stale")

    assert await hass.async_add_executor_job(refresh, None) is None
