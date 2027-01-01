"""Regression tests for logical zone devices using actual entity methods.

The HA interfaces are stubs; registry behavior is additionally checked
against the HA Core 2026.12.3 source, not a running Core instance.
"""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from test_offline import zone

SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / "ialarm-mk" / "binary_sensor.py"


class FakeCoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return True

    @classmethod
    def __class_getitem__(cls, _):
        return cls


class FakeBinaryEntity:
    pass


def load_entity():
    tree = ast.parse(SOURCE.read_text())
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
    ns = {
        "CoordinatorEntity": FakeCoordinatorEntity,
        "BinarySensorEntity": FakeBinaryEntity,
        "iAlarmMkDataUpdateCoordinator": object,
        "BinarySensorDeviceClass": SimpleNamespace(MOTION="motion", OPENING="opening"),
        "DeviceInfo": dict,
        "DOMAIN": "ialarm-mk",
        "flags": zone.flags,
    }
    exec(compile(ast.Module(body=[cls], type_ignores=[]), str(SOURCE), "exec"), ns)
    return ns[cls.name]


class ZoneDevices(unittest.TestCase):
    def setUp(self):
        self.entity_class = load_entity()
        self.api = Mock()
        self.api.get_sensor_status.return_value = 9
        self.api.is_sensor_open.return_value = True
        self.coordinator = SimpleNamespace(mac="00:11:22:33:44:55", ialarmmk=self.api)

    def entity(self, index, name, coordinator=None):
        data = {
            "id": f"zone-{index:03d}",
            "index": index - 1,
            "zone": {"Name": name, "Type": 2},
            "last_observed_transition": "2027-01-01T10:00:00+00:00",
        }
        return self.entity_class(coordinator or self.coordinator, data)

    def test_existing_unique_id_and_suggested_entity_id_unchanged(self):
        sensor = self.entity(94, "Window A")
        self.assertEqual(sensor._attr_unique_id, "00:11:22:33:44:55_zone-094")
        self.assertEqual(sensor.entity_id, "binary_sensor.ialarmmk_window_a_zone-094")

    def test_main_entity_uses_only_zone_device_name(self):
        sensor = self.entity(1, "front door")
        self.assertTrue(sensor._attr_has_entity_name)
        self.assertIsNone(sensor._attr_name)
        self.assertEqual(sensor._attr_device_info["name"], "Front door")
        self.assertNotIn("via_device", sensor._attr_device_info)
        self.assertNotIn("parent_device_id", sensor._attr_device_info)

    def test_same_label_distinct_zones(self):
        a, b = self.entity(1, "Window"), self.entity(91, "Window")
        self.assertNotEqual(a._attr_device_info["identifiers"], b._attr_device_info["identifiers"])
        self.assertNotEqual(a._attr_unique_id, b._attr_unique_id)
        self.assertNotEqual(a.entity_id, b.entity_id)

    def test_relabel_keeps_device_and_entity_registry_identity(self):
        a, b = self.entity(1, "Window"), self.entity(1, "Side window")
        self.assertEqual(a._attr_unique_id, b._attr_unique_id)
        self.assertEqual(a._attr_device_info["identifiers"], b._attr_device_info["identifiers"])
        self.assertNotEqual(a._attr_device_info["name"], b._attr_device_info["name"])

    def test_multiple_panels_do_not_collide(self):
        other = SimpleNamespace(mac="00:00:61:00:00:99", ialarmmk=self.api)
        a, b = self.entity(1, "Window"), self.entity(1, "Window", other)
        self.assertNotEqual(a._attr_device_info["identifiers"], b._attr_device_info["identifiers"])

    def test_no_shared_panel_mac_registration(self):
        sensor = self.entity(1, "Door")
        self.assertNotIn("connections", sensor._attr_device_info)
        self.assertEqual(sensor._attr_device_info["identifiers"], {("ialarm-mk", sensor._attr_unique_id)})

    def test_device_class_unchanged(self):
        self.assertEqual(self.entity(6, "radar room")._attr_device_class, "motion")
        self.assertEqual(self.entity(2, "Window")._attr_device_class, "opening")

    def test_state_and_transition_attributes_unchanged(self):
        sensor = self.entity(94, "Window")
        self.assertTrue(sensor.is_on)
        self.assertTrue(sensor.available)
        attrs = sensor.extra_state_attributes
        self.assertEqual(attrs["zone_number"], 94)
        self.assertEqual(attrs["raw_status"], 9)
        self.assertTrue(attrs["fault"])
        self.assertEqual(attrs["last_observed_transition"], "2027-01-01T10:00:00+00:00")
        self.api.get_sensor_status.return_value = None
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.extra_state_attributes["raw_status"])


if __name__ == "__main__":
    unittest.main()
