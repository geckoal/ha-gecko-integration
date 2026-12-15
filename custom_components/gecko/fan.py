"""Support for Gecko fan entities (pumps with speed control)."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GeckoVesselCoordinator
from .entity import GeckoEntityAvailabilityMixin
from . import GeckoConfigEntry

from gecko_iot_client.models.zone_types import ZoneType, FlowZoneType
from gecko_iot_client.models.flow_zone import FlowZone, FlowZoneCapabilities

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

# The spa ignores a speed change for an inactive flow zone, so a request above
# the lowest speed from off starts the pump at its lowest speed first.
ACTIVATION_TIMEOUT = 8.0
ACTIVATION_POLL_INTERVAL = 0.25
ACTIVATION_MIN_DELAY = 1.5

async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GeckoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Gecko fan entities from a config entry."""
    runtime_data = config_entry.runtime_data
    if not runtime_data or not runtime_data.coordinators:
        _LOGGER.error("No coordinators found in runtime_data for config entry %s", config_entry.entry_id)
        return
    created_entity_ids = set()
    def create_discovery_callback(coordinator: GeckoVesselCoordinator):
        def discover_new_fan_entities():
            new_entities = []
            vessel_coordinator: GeckoVesselCoordinator = coordinator
            pump_zones = vessel_coordinator.get_zones_by_type(ZoneType.FLOW_ZONE)
            flow_zones = [zone for zone in pump_zones if isinstance(zone, FlowZone)]
            for zone in flow_zones:
                entity_id = f"{vessel_coordinator.vessel_name}_pump_{zone.id}".lower()
                if entity_id not in created_entity_ids:
                    entity = GeckoFan(vessel_coordinator, config_entry, zone)
                    new_entities.append(entity)
                    created_entity_ids.add(entity_id)
                    _LOGGER.debug("Created fan entity for vessel %s, zone %s", vessel_coordinator.vessel_name, zone.id)
            if new_entities:
                async_add_entities(new_entities)
        return discover_new_fan_entities
    for coordinator in runtime_data.coordinators:
        discovery_callback = create_discovery_callback(coordinator)
        discovery_callback()
        coordinator.register_zone_update_callback(discovery_callback)

class GeckoFan(GeckoEntityAvailabilityMixin, CoordinatorEntity, FanEntity):
    """Representation of a Gecko pump fan (multi-speed or variable speed)."""

    _attr_has_entity_name = True
    coordinator: GeckoVesselCoordinator

    def __init__(
        self,
        coordinator: GeckoVesselCoordinator,
        config_entry: GeckoConfigEntry,
        zone: FlowZone,  # FlowZone from coordinator
    ) -> None:
        """Initialize the Pump Fan."""
        FanEntity.__init__(self)
        CoordinatorEntity.__init__(self, coordinator)
        self._coordinator: GeckoVesselCoordinator = coordinator
        self._zone = zone
        self._attr_name = zone.name
        self._attr_unique_id = (
            f"{config_entry.entry_id}_{coordinator.vessel_id}_pump_{zone.id}"
        )

        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, str(coordinator.vessel_id))},
        )
        self._attr_supported_features = (
            FanEntityFeature.TURN_OFF | FanEntityFeature.TURN_ON
        )

        # HA percentage is the pump's real speed; the step sets the number of UI steps.
        self._step = 0
        speed_config = zone.speed_config
        if (
            FlowZoneCapabilities.SUPPORTS_SPEED_PRESETS in zone.capabilities
            and speed_config
        ):
            self._step = speed_config["stepIncrement"]
            self._attr_supported_features |= FanEntityFeature.SET_SPEED
            self._attr_speed_count = int(100 // self._step)

        self._attr_icon = self._get_icon_for_zone_type()

        # Availability is set by async_added_to_hass event registration
        self._attr_available = False
        self._update_from_zone()

    def _get_icon_for_zone_type(self) -> str:
        """Return icon based on flow zone type."""
        zone_type = self._zone.type
        if zone_type == FlowZoneType.WATERFALL_ZONE:
            return "mdi:waterfall"
        elif zone_type == FlowZoneType.BLOWER_ZONE:
            return "mdi:wind-power"
        else:  # FLOW_ZONE (pump)
            return "mdi:pump"

    async def async_added_to_hass(self) -> None:
        """Register update callback when entity is added to hass."""
        await super().async_added_to_hass()
        self.coordinator.async_add_listener(self._handle_coordinator_update)

    def _update_from_zone(self) -> None:
        """Update state attributes from zone data."""
        self._attr_is_on = self._zone.active
        self._attr_percentage = (
            int(self._zone.speed) if self._zone.speed is not None else 0
        )
        if not self._zone.active:
            self._attr_is_on = False

    @callback
    def _handle_coordinator_update(self) -> None:
        _LOGGER.debug(
            "Updating fan %s: is_on=%s, percentage=%s",
            self._attr_name,
            self._attr_is_on,
            self._attr_percentage,
        )
        self._update_from_zone()
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the entity is on."""
        return self._attr_is_on

    def _get_zone(self) -> FlowZone:
        """Return the live zone for this entity from the coordinator."""
        zones = self._coordinator.get_zones_by_type(ZoneType.FLOW_ZONE)
        zone = next((z for z in zones if z.id == self._zone.id), None)
        if not isinstance(zone, FlowZone):
            raise HomeAssistantError(f"Pump zone {self._zone.id} is not available")
        return zone

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs,
    ) -> None:
        """Turn the pump on, at the given speed percentage if provided."""
        _LOGGER.debug("Turning on pump %s", self._attr_name)
        if percentage is not None and self._step:
            await self.async_set_percentage(percentage)
            return
        self._get_zone().activate()

    async def async_turn_off(self, **kwargs) -> None:
        """Turn the pump off."""
        try:
            self._get_zone().deactivate()
        except RuntimeError as err:
            raise HomeAssistantError(f"Cannot turn off {self._attr_name}: {err}") from err

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the pump to the configured speed nearest to the percentage."""
        if percentage == 0:
            await self.async_turn_off()
            return
        zone = self._get_zone()
        # Zero is reserved for turning off; pick the nearest configured speed.
        speeds = [p.speed for p in zone.presets if p.speed > 0]
        if not speeds:
            raise HomeAssistantError(f"No speed available for {self._attr_name}")
        speed = min(speeds, key=lambda s: abs(s - percentage))
        try:
            await self._async_start_at_lowest_speed(zone, min(speeds), speed)
            # Publishing waits up to 5 s for the broker's PUBACK.
            await self.hass.async_add_executor_job(zone.set_speed, speed)
        except ValueError as err:
            raise HomeAssistantError(
                f"Invalid speed for {self._attr_name}: {err}"
            ) from err

    async def _async_start_at_lowest_speed(
        self, zone: FlowZone, lowest: int, speed: int
    ) -> None:
        """Start an inactive zone at its lowest speed before a higher one.

        An in.touch 3 ignores {"speed": high, "active": true} for an inactive
        zone, but obeys a lowest-speed request, and then the higher speed.
        set_speed() marks the zone active locally before it publishes, so wait
        for a zone update from the spa that arrived after the publish.
        """
        if zone.active or speed == lowest:
            return
        seq_before = self._coordinator.zone_update_seq
        await self.hass.async_add_executor_job(zone.set_speed, lowest)
        loop = asyncio.get_running_loop()
        started = loop.time()
        while loop.time() - started < ACTIVATION_TIMEOUT:
            await asyncio.sleep(ACTIVATION_POLL_INTERVAL)
            zone = self._get_zone()
            if (
                self._coordinator.zone_update_seq > seq_before
                and zone.active
                and loop.time() - started >= ACTIVATION_MIN_DELAY
            ):
                return
        _LOGGER.warning(
            "%s did not report active within %.0f s; sending speed %s anyway",
            self._attr_name,
            ACTIVATION_TIMEOUT,
            speed,
        )
