"""Regression coverage for light entity availability and add-abort cleanup.

Use the actual upstream GoveeDevice (3.3.1) and production light methods;
simulate HA's entity lifecycle without touching a real lamp or network.
"""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import override
import unittest
from unittest.mock import Mock

from govee_local_api import GoveeDevice
from govee_local_api.message import DevStatusResponse

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ast.parse((ROOT / "custom_components/govee_light_local/light.py").read_text())
DEVICE_TIMEOUT = timedelta(seconds=90)


class EntityFixture:
    """Small HA contract: register cleanup, abort even after added hook."""

    available = True

    def __init__(self, device):
        self._device = device
        self._zone = 0
        self._section = 0
        self.hass = object()
        self.entity_id = "light.test"
        self._remove_callbacks = []
        self.async_write_ha_state = Mock()
        self.coordinator = SimpleNamespace(
            h1270_draw_mode_marks_lights_unavailable=Mock(return_value=False),
            h1270_screen_sync_marks_lights_unavailable=Mock(return_value=False),
            h1270_screen_sync_keeps_lights_available=Mock(return_value=False),
            h1270_zone_state_available=Mock(return_value=True),
            h1270_section_visual_state_available=Mock(return_value=True),
        )

    async def async_added_to_hass(self):
        pass

    def async_on_remove(self, remove):
        self._remove_callbacks.append(remove)

    def abort(self):
        while self._remove_callbacks:
            self._remove_callbacks.pop()()
        self.hass = None
        self.entity_id = None


def load_light(name):
    """Compile the real methods, retaining the zero-argument super() binding."""
    cls = next(node for node in SOURCE.body if isinstance(node, ast.ClassDef)
               and node.name == name)
    keep = {"available", "async_added_to_hass", "_remove_device_callback",
            "_update_callback"}
    fixture = ast.ClassDef(
        name=cls.name, bases=[ast.Name(id="EntityFixture", ctx=ast.Load())],
        keywords=[], decorator_list=[], type_params=[],
        body=[node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
              and node.name in keep],
    )
    namespace = dict(globals(), callback=lambda method: method,
                     H1270_SKU="H1270", H1270_ZONE_BACKGROUND=1,
                     dt_util=SimpleNamespace(utcnow=lambda: datetime.now(timezone.utc)))
    exec(compile(ast.fix_missing_locations(ast.Module(body=[fixture], type_ignores=[])),
                 "<production light methods>", "exec"), namespace)
    return namespace[name]


MASTER = load_light("GoveeLight")
ZONE = load_light("GoveeH1270ZoneLight")
SECTION = load_light("GoveeH1270BackgroundSectionLight")


def new_device(sku="H1270"):
    return GoveeDevice(Mock(), "192.0.2.10", "test-device", sku)


def report(device):
    device.update(DevStatusResponse({"onOff": 1, "brightness": 42,
                                    "color": {"r": 1, "g": 2, "b": 3},
                                    "colorTemInKelvin": 3000}))


class LightLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def test_timezone_aware_presence_for_all_three_light_types(self):
        device = new_device()
        report(device)
        self.assertIsNotNone(device.lastseen.tzinfo)
        for cls in (MASTER, ZONE, SECTION):
            with self.subTest(cls=cls.__name__):
                self.assertTrue(cls(device).available)
        device._lastseen = datetime.now(timezone.utc) - timedelta(seconds=91)
        for cls in (MASTER, ZONE, SECTION):
            with self.subTest(cls=cls.__name__):
                self.assertFalse(cls(device).available)
        report(device)
        self.assertTrue(MASTER(device).available)
        self.assertTrue(MASTER(new_device("H6159")).available)

    def test_existing_mode_and_zone_availability_rules_are_preserved(self):
        device = new_device()
        for cls in (MASTER, ZONE, SECTION):
            entity = cls(device)
            entity.coordinator.h1270_draw_mode_marks_lights_unavailable.return_value = True
            self.assertFalse(entity.available)
            entity.coordinator.h1270_draw_mode_marks_lights_unavailable.return_value = False
            entity.coordinator.h1270_screen_sync_marks_lights_unavailable.return_value = True
            self.assertFalse(entity.available)
        zone = ZONE(device)
        zone.coordinator.h1270_zone_state_available.return_value = False
        self.assertFalse(zone.available)
        section = SECTION(device)
        section.coordinator.h1270_section_visual_state_available.return_value = False
        self.assertFalse(section.available)

    async def test_report_and_cleanup_after_failed_initial_write(self):
        device = new_device()
        entity = MASTER(device)
        await entity.async_added_to_hass()
        # The first real HA state serialization reads the available property.
        self.assertTrue(entity.available)
        report(device)
        entity.async_write_ha_state.assert_called_once()
        stale_callback = device.update_callback
        entity.abort()
        self.assertIsNone(device.update_callback)
        report(device)
        stale_callback(device)
        entity.async_write_ha_state.assert_called_once()

    async def test_stale_entity_cannot_remove_or_write_for_replacement(self):
        device = new_device()
        old = MASTER(device)
        replacement = MASTER(device)
        await old.async_added_to_hass()
        stale_callback = device.update_callback
        await replacement.async_added_to_hass()
        old.abort()
        self.assertEqual(device.update_callback, replacement._update_callback)
        stale_callback(device)
        report(device)
        old.async_write_ha_state.assert_not_called()
        replacement.async_write_ha_state.assert_called_once()
        replacement.abort()
        self.assertIsNone(device.update_callback)


if __name__ == "__main__":
    unittest.main()
