"""Data update coordinator for Gecko."""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import timedelta
from typing import Any, Dict, List

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

# Import from geckoIotClient
from gecko_iot_client.models.zone_types import ZoneType, AbstractZone

from .const import DOMAIN
from .connection_manager import async_get_connection_manager

_LOGGER = logging.getLogger(__name__)

# Constants
UPDATE_INTERVAL_SECONDS = 30  # seconds between coordinator updates
MAX_CONSECUTIVE_FAILURES = 3  # max failures before attempting reconnect
RECONNECT_DELAY = 1  # seconds to wait before reconnecting
INITIAL_ZONE_TIMEOUT = 60.0  # seconds to wait for initial zone data
MAX_RECONNECT_BACKOFF = 300  # max seconds between reconnect attempts (5 min)
# The spa does not publish every change it makes itself, and the client only
# requests the shadow on connect, so request it on a timer as a backstop.
STATE_REFRESH_INTERVAL = 60  # seconds between shadow state requests
STATE_REQUEST_TIMEOUT = 30  # seconds before an unanswered request is dropped


class GeckoVesselCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for a single Gecko vessel/spa following Home Assistant best practices."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        vessel_id: str,
        monitor_id: str,
        vessel_name: str,
    ) -> None:
        """Initialize the vessel coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{vessel_id}",
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.entry_id = entry_id
        self.vessel_id = vessel_id
        self.monitor_id = monitor_id
        self.vessel_name = vessel_name
        
        # Store zones for this vessel only (no monitor_id dictionary needed)
        self._zones: Dict[ZoneType, List[AbstractZone]] = {}
        
        # Store real-time state data for this vessel
        self._spa_state: Dict[str, Any] = {}
        
        # Track if this vessel has received initial zone data
        self._has_initial_zones = False
        
        # Event to signal when initial zone data is loaded
        self._initial_zones_loaded_event = asyncio.Event()
        
        # Callbacks for zone updates (for dynamic entity creation)
        self._zone_update_callbacks: list = []
        
        # Simple connection tracking
        self._consecutive_failures = 0
        self._reconnect_attempts = 0
        self._next_reconnect_time = 0.0
        self._next_state_request = 0.0
        self._state_request_sent_at = 0.0

    def register_zone_update_callback(self, callback):
        """Register a callback to be called when zone data updates."""
        self._zone_update_callbacks.append(callback)

    async def _async_handle_zone_update(self, data: dict[str, Any]) -> None:
        """Handle zone update in the event loop."""
        # Trigger entity discovery when zones are updated
        self.async_set_updated_data(data)
        
        _LOGGER.debug("Zone data updated for vessel %s", self.vessel_name)

        # Call registered callbacks for dynamic entity creation
        for callback in self._zone_update_callbacks:
            try:
                if callable(callback) and callback is not None:
                    result = callback()
                    # If callback returns a coroutine, await it
                    if inspect.iscoroutine(result):
                        await result
            except Exception as ex:
                _LOGGER.error("Error in zone update callback for vessel %s: %s", self.vessel_name, ex, exc_info=True)

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from Gecko API."""
        try:
            # Check if connection exists and is active
            connection_manager = await async_get_connection_manager(self.hass)
            connection = connection_manager.get_connection(self.monitor_id)
            
            if not connection or not connection.is_connected:
                self._consecutive_failures += 1
                
                # After MAX_CONSECUTIVE_FAILURES, try to reconnect with progressive backoff
                if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    _LOGGER.warning(
                        "Connection lost for %s (%d consecutive failures), attempting reconnect",
                        self.vessel_name,
                        self._consecutive_failures,
                    )
                    await self._simple_reconnect()
                    # Don't reset failures here — only reset on success
            else:
                # Connection is healthy, reset all failure counters
                self._consecutive_failures = 0
                self._reconnect_attempts = 0
                await self._async_request_state(connection)
            
            # Data will be updated by geckoIotClient callbacks
            return {"status": "active", "vessel_id": self.vessel_id}
        except Exception as exception:
            raise UpdateFailed(f"Error communicating with Gecko API for vessel {self.vessel_name}: {exception}") from exception

    async def _async_request_state(self, connection: Any) -> None:
        """Ask the spa for its full shadow state every STATE_REFRESH_INTERVAL.

        The answer arrives on the same path as the state loaded on connect, so
        zones and entities update from it with no further work here.
        """
        now = self.hass.loop.time()
        # Half a coordinator tick of slack, so a 60 s interval with 30 s ticks
        # fires every second tick rather than every third.
        if now < self._next_state_request - UPDATE_INTERVAL_SECONDS / 2:
            return
        self._next_state_request = now + STATE_REFRESH_INTERVAL
        transporter = getattr(connection.gecko_client, "transporter", None)
        if transporter is None:
            return
        # load_state() ignores a request while an earlier one is unanswered, so
        # a lost answer would otherwise block every later request.
        pending = getattr(transporter, "_state_future", None)
        if (
            pending is not None
            and not pending.done()
            and now - self._state_request_sent_at > STATE_REQUEST_TIMEOUT
        ):
            _LOGGER.debug("Dropping unanswered state request for %s", self.vessel_name)
            transporter._state_future = None
        try:
            await self.hass.async_add_executor_job(transporter.load_state)
        except Exception as err:  # noqa: BLE001 - a missed refresh is retried next interval
            _LOGGER.debug("State request for %s failed: %s", self.vessel_name, err)
            return
        self._state_request_sent_at = now

    def get_zones_by_type(self, zone_type: ZoneType) -> List[AbstractZone]:
        """Get zones of a specific type for this vessel (no monitor_id needed)."""
        return self._zones.get(zone_type, [])

    def get_all_zones(self) -> Dict[ZoneType, List[AbstractZone]]:
        """Get all zones for this vessel."""
        return self._zones

    async def _simple_reconnect(self) -> None:
        """Simple reconnection with progressive backoff.
        
        Uses exponential backoff to avoid hammering the API when it's down.
        The geckoIotClient handles its own token refresh internally, but if
        the connection manager level reconnect is needed (e.g., after the
        transporter gave up), this provides a higher-level retry.
        """
        now = self.hass.loop.time()
        next_allowed = self._next_reconnect_time
        if now < next_allowed:
            _LOGGER.debug(
                "Skipping reconnect for %s; next attempt in %.0fs",
                self.vessel_name,
                next_allowed - now,
            )
            return

        self._reconnect_attempts += 1

        # Progressive backoff: don't retry too aggressively at coordinator level
        # The transporter already has its own backoff, so this is a last-resort retry
        backoff_delay = min(
            30 * (2 ** (self._reconnect_attempts - 1)), MAX_RECONNECT_BACKOFF
        )
        self._next_reconnect_time = now + backoff_delay

        _LOGGER.info(
            "Reconnect attempt %d for %s (next allowed in %.0fs)",
            self._reconnect_attempts,
            self.vessel_name,
            backoff_delay,
        )

        # Don't block the coordinator update with a long sleep — just attempt once
        # The next coordinator update cycle will retry if still disconnected
        try:
            connection_manager = await async_get_connection_manager(self.hass)
            
            # Reconnect - the geckoIotClient will automatically call the token
            # refresh callback to get a fresh URL with new tokens
            success = await connection_manager.async_reconnect_monitor(self.monitor_id)
            
            if success:
                _LOGGER.info("Reconnected %s after %d attempts", self.vessel_name, self._reconnect_attempts)
                self._consecutive_failures = 0
                self._reconnect_attempts = 0
            else:
                _LOGGER.warning(
                    "Failed to reconnect %s (attempt %d) - will retry no sooner than %ds",
                    self.vessel_name,
                    self._reconnect_attempts,
                    backoff_delay,
                )
                
        except Exception as e:
            _LOGGER.error(
                "Failed to reconnect %s (attempt %d): %s",
                self.vessel_name,
                self._reconnect_attempts,
                e,
            )

    async def get_gecko_client(self):
        """Get the gecko client for this vessel's monitor."""
        try:
            connection_manager = await async_get_connection_manager(self.hass)
            connection = connection_manager.get_connection(self.monitor_id)

            if connection and connection.is_connected:
                return connection.gecko_client
            else:
                _LOGGER.warning("No active connection found for vessel %s (monitor %s)", self.vessel_name, self.monitor_id)
                return None

        except Exception as e:
            _LOGGER.error("Failed to get gecko client for vessel %s: %s", self.vessel_name, e)
            return None

    def _create_refresh_token_callback(self, websocket_url: str):
        """Create a refresh token callback for this vessel's monitor.
        
        This callback is invoked by the geckoIotClient when websocket tokens expire
        or are about to expire. It fetches a fresh websocket URL with new JWT tokens
        from the Gecko API using the OAuth2-managed access token.
        """
        def refresh_token_callback(monitor_id: str | None = None) -> str | None:
            """Handle token refresh by getting a new websocket URL.
            
            This is a synchronous callback invoked from background threads by the
            geckoIotClient library. We use run_coroutine_threadsafe to safely
            execute the async API call on Home Assistant's event loop.
            
            Args:
                monitor_id: The monitor ID that needs token refresh (optional, uses self.monitor_id if not provided)
                
            Returns:
                New websocket URL with fresh JWT token, or None on failure.
                Returning None signals to the transporter that the refresh failed
                and it should back off and retry later rather than reconnecting
                with a stale token.
            """
            # Use provided monitor_id or fall back to coordinator's monitor_id
            target_monitor_id = monitor_id or self.monitor_id
            
            try:
                # Get the config entry
                entry = self.hass.config_entries.async_get_entry(self.entry_id)
                if not entry:
                    _LOGGER.error("Config entry %s not found for vessel %s - cannot refresh token", self.entry_id, self.vessel_name)
                    return None
                
                # Get API client from runtime data
                api_client = entry.runtime_data.api_client
                if not api_client:
                    _LOGGER.error("No API client found for vessel %s - cannot refresh token", self.vessel_name)
                    return None
                
                # Fetch new livestream URL with fresh JWT token
                # This is a sync callback from background thread, so use run_coroutine_threadsafe
                future = asyncio.run_coroutine_threadsafe(
                    api_client.async_get_monitor_livestream(target_monitor_id),
                    self.hass.loop
                )
                
                # Wait for the API call to complete (with timeout)
                livestream_data = future.result(timeout=30.0)
                
                # Extract the new websocket URL
                new_url = livestream_data.get("brokerUrl")
                if new_url:
                    _LOGGER.debug("Successfully refreshed token for vessel %s", self.vessel_name)
                    return new_url
                else:
                    _LOGGER.error("No brokerUrl in livestream response for vessel %s", self.vessel_name)
                    return None
                    
            except TimeoutError:
                _LOGGER.error("Timeout fetching new websocket URL for vessel %s - API may be down", self.vessel_name)
                return None
            except Exception as e:
                _LOGGER.error("Failed to refresh token for vessel %s: %s", self.vessel_name, e)
                return None
        
        return refresh_token_callback

    async def async_setup_monitor_connection(self, websocket_url: str) -> bool:
        """Set up a connection to this vessel's monitor using the singleton connection manager."""
        try:
            # Get the singleton connection manager
            connection_manager = await async_get_connection_manager(self.hass)
            
            # Create update callback for this vessel's coordinator
            def on_zone_update(updated_zones):
                # Store the updated zones from GeckoIotClient (these have state managers!)
                self._zones = updated_zones
                
                # Mark this vessel as having received zones
                if not self._has_initial_zones:
                    self._has_initial_zones = True
                    if not self._initial_zones_loaded_event.is_set():
                        self._initial_zones_loaded_event.set()
                
                # Schedule the async call to run on the event loop from background thread
                asyncio.run_coroutine_threadsafe(
                    self._async_handle_zone_update({"last_update": "zone_update"}),
                    self.hass.loop
                )
            
            # Create refresh token callback
            refresh_token_callback = self._create_refresh_token_callback(websocket_url)
                
            # Get or create connection with refresh token callback
            await connection_manager.async_get_or_create_connection(
                monitor_id=self.monitor_id,
                websocket_url=websocket_url,
                vessel_name=self.vessel_name,
                update_callback=on_zone_update,
                refresh_token_callback=refresh_token_callback,
            )
            
            return True
            
        except Exception as e:
            _LOGGER.error("Failed to set up connection for vessel %s: %s", self.vessel_name, e, exc_info=True)
            return False

    async def async_get_operation_mode_status(self):
        """Get operation mode status for this vessel's monitor."""
        gecko_client = await self.get_gecko_client()
        if gecko_client:
            return gecko_client.operation_mode_status
        return None

    def update_spa_state(self, state_data: Dict[str, Any]) -> None:
        """Update spa state data and trigger coordinator update."""
        self._spa_state = state_data
        
        # Schedule the async call to run on the event loop from background thread
        asyncio.run_coroutine_threadsafe(
            self._async_handle_zone_update({"last_update": state_data}),
            self.hass.loop
        )

    async def async_wait_for_initial_zone_data(self, timeout: float = INITIAL_ZONE_TIMEOUT) -> bool:
        """Wait for this vessel to receive its initial zone data."""
        try:
            await asyncio.wait_for(self._initial_zones_loaded_event.wait(), timeout=timeout)
            _LOGGER.debug("Initial zone data loaded for vessel %s within timeout", self.vessel_name)
            return True
        except asyncio.TimeoutError:
            _LOGGER.warning("Timeout waiting for initial zone data for vessel %s", self.vessel_name)
            return False

    def get_spa_state(self) -> Dict[str, Any] | None:
        """Get spa state data for this vessel."""
        return self._spa_state

    async def async_shutdown(self) -> None:
        """Shutdown coordinator and cleanup resources."""
        _LOGGER.debug("Shutting down coordinator for vessel %s (entry %s)", self.vessel_name, self.entry_id)
        
        try:
            # Connection manager will handle cleanup during Home Assistant shutdown
            # We don't disconnect here as the connection may be shared
            _LOGGER.debug("Coordinator releasing vessel %s (monitor %s)", self.vessel_name, self.monitor_id)
            
        except Exception as ex:
            _LOGGER.warning("Error during coordinator shutdown for vessel %s: %s", self.vessel_name, ex)
        
        self._zones.clear()
        self._spa_state.clear()
        self._zone_update_callbacks.clear()