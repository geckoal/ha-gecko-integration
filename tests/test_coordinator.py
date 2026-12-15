"""Tests for the vessel coordinator's token refresh callback."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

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


async def test_state_is_requested_on_a_timer(
    hass: HomeAssistant, connected_integration: MockConfigEntry, mock_gecko_client
) -> None:
    """The spa does not publish every change, so poll the shadow as a backstop."""
    coordinator = connected_integration.runtime_data.coordinators[0]
    load_state = mock_gecko_client.transporter.load_state
    load_state.reset_mock()
    coordinator._next_state_request = 0.0

    await coordinator._async_update_data()
    assert load_state.call_count == 1

    # Within the interval: no new request.
    await coordinator._async_update_data()
    assert load_state.call_count == 1

    # Two 30 s ticks later (interval minus slack): request again.
    coordinator._next_state_request = hass.loop.time() + 10
    await coordinator._async_update_data()
    assert load_state.call_count == 2


async def test_unanswered_state_request_is_dropped(
    hass: HomeAssistant, connected_integration: MockConfigEntry, mock_gecko_client
) -> None:
    """A lost answer must not block later requests forever."""
    coordinator = connected_integration.runtime_data.coordinators[0]
    transporter = mock_gecko_client.transporter
    stuck = MagicMock()
    stuck.done.return_value = False
    transporter._state_future = stuck
    coordinator._next_state_request = 0.0
    coordinator._state_request_sent_at = hass.loop.time() - 120

    await coordinator._async_update_data()

    assert transporter._state_future is None
    transporter.load_state.assert_called()


async def test_state_request_failure_does_not_fail_the_update(
    hass: HomeAssistant, connected_integration: MockConfigEntry, mock_gecko_client
) -> None:
    coordinator = connected_integration.runtime_data.coordinators[0]
    mock_gecko_client.transporter.load_state.side_effect = ConnectionError("down")
    coordinator._next_state_request = 0.0

    assert await coordinator._async_update_data() == {
        "status": "active",
        "vessel_id": coordinator.vessel_id,
    }
