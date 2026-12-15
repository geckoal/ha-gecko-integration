"""Tests for GeckoFan.async_set_percentage speed selection."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1]))

from gecko_iot_client.models.flow_zone import FlowZone  # noqa: E402

from custom_components.gecko import fan as fan_module  # noqa: E402
from custom_components.gecko.fan import GeckoFan  # noqa: E402


async def _run_inline(func, *args):
    return func(*args)


def _fan_with_zone(minimum: int, maximum: int, step: int, active: bool = True):
    zone = FlowZone(
        "1",
        {
            "speed": {"minimum": minimum, "maximum": maximum, "stepIncrement": step},
            "active": active,
        },
    )
    zone.set_speed = Mock()
    zone.deactivate = Mock()
    fan = object.__new__(GeckoFan)
    fan._attr_name = "Pump 1"
    fan._get_zone = Mock(return_value=zone)
    fan.hass = Mock()
    fan.hass.async_add_executor_job = _run_inline
    fan._coordinator = Mock(zone_update_seq=0)
    return fan, zone


def _spa_reports_active(fan, zone):
    """Make the first publish look like the spa started the zone."""

    def set_speed(speed, active=True):
        zone.active = True
        fan._coordinator.zone_update_seq += 1

    zone.set_speed.side_effect = set_speed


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


class TestSetPercentageFromOff(unittest.TestCase):
    """An inactive zone ignores a higher speed until it runs at the lowest."""

    def setUp(self):
        patcher = patch.multiple(
            fan_module,
            ACTIVATION_POLL_INTERVAL=0.01,
            ACTIVATION_MIN_DELAY=0.0,
            ACTIVATION_TIMEOUT=0.1,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _set(self, fan, percentage):
        asyncio.run(fan.async_set_percentage(percentage))

    def test_higher_speed_from_off_starts_at_lowest_first(self):
        fan, zone = _fan_with_zone(50, 100, 50, active=False)
        _spa_reports_active(fan, zone)

        self._set(fan, 100)

        self.assertEqual([c.args[0] for c in zone.set_speed.call_args_list], [50, 100])

    def test_lowest_speed_from_off_is_sent_once(self):
        fan, zone = _fan_with_zone(50, 100, 50, active=False)

        self._set(fan, 50)

        zone.set_speed.assert_called_once_with(50)

    def test_running_zone_gets_the_speed_directly(self):
        fan, zone = _fan_with_zone(50, 100, 50, active=True)

        self._set(fan, 100)

        zone.set_speed.assert_called_once_with(100)

    def test_local_active_flag_alone_does_not_end_the_wait(self):
        """set_speed() sets zone.active before publishing; wait for the spa."""
        fan, zone = _fan_with_zone(50, 100, 50, active=False)

        def set_speed(speed, active=True):
            zone.active = True  # local only, no update from the spa

        zone.set_speed.side_effect = set_speed
        with self.assertLogs(fan_module._LOGGER, "WARNING"):
            self._set(fan, 100)

        self.assertEqual([c.args[0] for c in zone.set_speed.call_args_list], [50, 100])


if __name__ == "__main__":
    unittest.main()
