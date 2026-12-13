"""Tests for GeckoFan.async_set_percentage speed selection."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1]))

from gecko_iot_client.models.flow_zone import FlowZone  # noqa: E402

from custom_components.gecko.fan import GeckoFan  # noqa: E402


def _fan_with_zone(minimum: int, maximum: int, step: int):
    zone = FlowZone(
        "1",
        {
            "speed": {"minimum": minimum, "maximum": maximum, "stepIncrement": step},
            "active": True,
        },
    )
    zone.set_speed = Mock()
    zone.deactivate = Mock()
    fan = object.__new__(GeckoFan)
    fan._attr_name = "Pump 1"
    fan._get_zone = Mock(return_value=zone)
    return fan, zone


class TestSetPercentage(unittest.TestCase):
    def _set(self, fan, percentage):
        asyncio.run(fan.async_set_percentage(percentage))

    def test_offset_presets_pick_the_valid_speed(self):
        fan, zone = _fan_with_zone(10, 90, 20)

        self._set(fan, 30)

        zone.set_speed.assert_called_once_with(30)

    def test_nonzero_request_never_selects_zero(self):
        fan, zone = _fan_with_zone(0, 100, 50)

        self._set(fan, 25)

        zone.set_speed.assert_called_once_with(50)
        zone.deactivate.assert_not_called()

    def test_request_below_minimum_selects_minimum(self):
        fan, zone = _fan_with_zone(25, 100, 25)

        self._set(fan, 10)

        zone.set_speed.assert_called_once_with(25)

    def test_five_percent_step(self):
        fan, zone = _fan_with_zone(0, 100, 5)

        self._set(fan, 62)

        zone.set_speed.assert_called_once_with(60)

    def test_zero_turns_the_pump_off(self):
        fan, zone = _fan_with_zone(0, 100, 25)
        with patch.object(GeckoFan, "async_turn_off") as turn_off:
            self._set(fan, 0)

        turn_off.assert_called_once()
        zone.set_speed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
