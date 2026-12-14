"""Support for Gecko climate entities (temperature control)."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GeckoVesselCoordinator
from .entity import GeckoEntityAvailabilityMixin
from . import GeckoConfigEntry
from gecko_iot_client.models.zone_types import ZoneType
from gecko_iot_client.models.temperature_control_zone import (
    TemperatureControlZone,
    TemperatureControlZoneStatus,
)

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

# Maps the device's granular status to Home Assistant's HVACAction.
# TemperatureControlZoneStatus.HEAT_PUMP_ERROR has no HVACAction
# equivalent (HVACAction has no "error" value), so it's mapped to IDLE
# here and surfaced separately instead - see the heat_pump_error extra
# state attribute below.
_HVAC_ACTION_BY_STATUS = {
    TemperatureControlZoneStatus.IDLE: HVACAction.IDLE,
    TemperatureControlZoneStatus.HEATING: HVACAction.HEATING,
    TemperatureControlZoneStatus.COOLING: HVACAction.COOLING,
    TemperatureControlZoneStatus.INVALID: HVACAction.IDLE,
    TemperatureControlZoneStatus.HEAT_PUMP_HEATING: HVACAction.HEATING,
    TemperatureControlZoneStatus.HEAT_PUMP_AND_HEATER_HEATING: HVACAction.HEATING,
    TemperatureControlZoneStatus.HEAT_PUMP_COOLING: HVACAction.COOLING,
    TemperatureControlZoneStatus.HEAT_PUMP_DEFROSTING: HVACAction.DEFROSTING,
    TemperatureControlZoneStatus.HEAT_PUMP_ERROR: HVACAction.IDLE,
}

# Maps the device's granular status to a plain-language heat source,
# for the heat_source extra state attribute below - lets automations
# and dashboards distinguish pure electric heating from heat-pump
# (potentially combined with electric) heating, which HVACAction alone
# can't express.
_HEAT_SOURCE_BY_STATUS = {
    TemperatureControlZoneStatus.IDLE: "none",
    TemperatureControlZoneStatus.HEATING: "electric",
    TemperatureControlZoneStatus.COOLING: "none",
    TemperatureControlZoneStatus.INVALID: "none",
    TemperatureControlZoneStatus.HEAT_PUMP_HEATING: "heat_pump",
    TemperatureControlZoneStatus.HEAT_PUMP_AND_HEATER_HEATING: "heat_pump_and_electric",
    TemperatureControlZoneStatus.HEAT_PUMP_COOLING: "heat_pump",
    TemperatureControlZoneStatus.HEAT_PUMP_DEFROSTING: "heat_pump",
    TemperatureControlZoneStatus.HEAT_PUMP_ERROR: "none",
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GeckoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Gecko climate entities from a config entry."""
    coordinators = config_entry.runtime_data.coordinators
    
    # Track which zones have already been added for each coordinator
    added_zones: dict[str, set[int]] = {}
    
    @callback
    def discover_new_climate_entities(coordinator: GeckoVesselCoordinator) -> None:
        """Discover climate entities for temperature control zones."""
        zones = coordinator.get_zones_by_type(ZoneType.TEMPERATURE_CONTROL_ZONE)
        
        # Get or create the set of added zone IDs for this coordinator
        vessel_key = f"{coordinator.entry_id}_{coordinator.vessel_id}"
        if vessel_key not in added_zones:
            added_zones[vessel_key] = set()
        
        entities = []
        for zone in zones:
            # Only add if not already added
            if zone.id not in added_zones[vessel_key]:
                entities.append(GeckoClimate(coordinator, zone))
                added_zones[vessel_key].add(zone.id)
        
        if entities:
            async_add_entities(entities)
            _LOGGER.debug(
                "Added %d climate entities for vessel %s",
                len(entities),
                coordinator.vessel_name,
            )
        else:
            _LOGGER.debug("No new climate entities to add for vessel %s", coordinator.vessel_name)
    
    # Set up initial entities and register for updates
    for coordinator in coordinators:
        discover_new_climate_entities(coordinator)
        coordinator.register_zone_update_callback(
            lambda coord=coordinator: discover_new_climate_entities(coord)
        )


class GeckoClimate(GeckoEntityAvailabilityMixin, CoordinatorEntity[GeckoVesselCoordinator], ClimateEntity):
    """Representation of a Gecko climate control.

    Also surfaces two things the device's status enum carries that
    HVACAction alone can't express - both read-only, since
    gecko_iot_client has no method to force a specific heat source
    (the spa's own controller appears to choose automatically between
    its heat pump and electric heater):

    - heat_source: "electric", "heat_pump", "heat_pump_and_electric",
      or "none" - lets automations/dashboards tell a heat-pump-driven
      heating cycle apart from a purely electric one, which
      HVACAction.HEATING alone doesn't distinguish.
    - heat_pump_error: True when the device reports
      TemperatureControlZoneStatus.HEAT_PUMP_ERROR. HVACAction has no
      "error" value, so previously this status silently showed as IDLE
      like a normal idle state - indistinguishable from everything
      being fine. It's surfaced separately here so a genuine fault
      isn't hidden.

    Also surfaces the zone's eco mode (zone.mode.eco) as a read-only
    extra state attribute. The underlying TemperatureControlZone model
    only exposes eco mode for reading - there is no set_eco()/similar
    method to change it via the API - so it is not offered as a
    settable preset, which would imply control that doesn't exist.
    """
    
    _attr_has_entity_name = True
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    _attr_hvac_modes = [HVACMode.HEAT]
    _attr_hvac_mode = HVACMode.HEAT
    _attr_target_temperature_step = 0.5

    def __init__(
        self,
        coordinator: GeckoVesselCoordinator,
        zone: TemperatureControlZone,
    ) -> None:
        """Initialize the climate control."""
        super().__init__(coordinator)
        self._zone = zone
        self._attr_unique_id = f"{coordinator.entry_id}_{coordinator.vessel_id}_climate_{zone.id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(coordinator.vessel_id))}
        )
        self._attr_name = f"Thermostat {zone.id}"
        
        # Set temperature limits
        self._attr_min_temp = self._zone.min_temperature_set_point_c
        self._attr_max_temp = self._zone.max_temperature_set_point_c
        
        # Initialize availability (will be set by async_added_to_hass event registration)
        self._attr_available = False
        
        # Initialize state from zone
        self._update_from_zone()
    
    def _update_from_zone(self) -> None:
        """Update state attributes from zone data."""
        status = self._zone.status
        self._attr_hvac_action = _HVAC_ACTION_BY_STATUS.get(status, HVACAction.IDLE)

        self._attr_extra_state_attributes = {
            "heat_source": _HEAT_SOURCE_BY_STATUS.get(status, "none"),
            "heat_pump_error": status == TemperatureControlZoneStatus.HEAT_PUMP_ERROR,
        }

        self._attr_native_current_temperature = self._zone.temperature
        self._attr_native_target_temperature = self._zone.target_temperature
        self._attr_max_temp = self._zone.max_temperature_set_point_c
        self._attr_min_temp = self._zone.min_temperature_set_point_c

        # Eco mode is read-only in the underlying model (see class
        # docstring), so it is surfaced as an extra state attribute
        # rather than a settable preset.
        self._attr_extra_state_attributes = {
            "eco_mode": self._zone.mode.eco if self._zone.mode else None,
        }

        _LOGGER.debug(
            "Zone %s: current=%s°C, target=%s°C, status=%s",
            self._zone.id,
            self._attr_native_current_temperature,
            self._attr_native_target_temperature,
            status,
        )
    
    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        _LOGGER.debug("Updating climate entity %s", self.entity_id)
        self._update_from_zone()
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature."""
        if (temperature := kwargs.get("temperature")) is None:
            return
        
        try:
            # set_target_temperature is a synchronous method, run in executor
            await self.hass.async_add_executor_job(
                self._zone.set_target_temperature, temperature
            )
          
            _LOGGER.debug(
                "Set target temperature to %.1f°C for %s",
                temperature,
                self.entity_id,
            )
        except Exception as err:
            _LOGGER.error(
                "Error setting temperature for %s: %s", self.entity_id, err
            )
    
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target hvac mode."""
        if hvac_mode != HVACMode.HEAT:
            raise ServiceValidationError(
                f"Unsupported HVAC mode: {hvac_mode}. Only HEAT mode is supported.",
                translation_domain=DOMAIN,
                translation_key="unsupported_hvac_mode",
            )
        
        # HEAT mode is the only supported mode and is always active
        _LOGGER.debug("HVAC mode set to HEAT for %s (no action required)", self.entity_id)
