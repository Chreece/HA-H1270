"""Exercise production H1270 LAN hooks with the actual pinned upstream library.

No hardware or network sockets are opened. The incoming UDP protocol is faked.
"""
import ast
import asyncio
import base64
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
import unittest
from unittest.mock import Mock

from govee_local_api import GoveeController, GoveeDevice
from govee_local_api.message import GoveeMessage, PtRealMessage, ScanResponse, StatusMessage
from govee_local_api.protocol import GoveeControllerProtocol

ROOT = Path(__file__).resolve().parents[1]
source = ast.parse((ROOT / "custom_components/govee_light_local/coordinator.py").read_text())
names = {"_bool_value", "_decode_b64", "_PartialStatus", "H1270RazerMessage", "H1270AwareGoveeController"}
namespace = dict(globals(), H1270_SKU="H1270", _LOGGER=logging.getLogger(__name__))
exec(compile(ast.Module(body=[node for node in source.body if getattr(node, "name", "") in names],
                        type_ignores=[]), "<production LAN adapter>", "exec"), namespace)
Controller = namespace["H1270AwareGoveeController"]


class GoveeLanAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_upstream_scan_and_status_dispatch(self):
        reports = Mock()
        controller = Controller(
            loop=asyncio.get_running_loop(), listening_addresses="127.0.0.1",
            discovery_enabled=False, update_enabled=False, status_callback=reports,
        )
        protocol = SimpleNamespace(transport=Mock(), listening_address="127.0.0.1")
        addr = ("192.0.2.10", 4002)
        fingerprint = "00:00:00:00:00:00:00:01"

        async def receive(command, data, sender=addr, receiver=protocol):
            message = json.dumps({"msg": {"cmd": command, "data": data}}).encode()
            await controller._handle_datagram_received(message, sender, receiver)

        await receive("scan", {"device": fingerprint, "sku": "H1270", "ip": addr[0]})
        device = controller.get_device_by_fingerprint(fingerprint)
        self.assertIsNotNone(device)
        self.assertIs(device.transport, protocol.transport)
        status = {"onOff": 1, "brightness": 42, "color": {"r": 1, "g": 2, "b": 3},
                  "colorTemInKelvin": 3000}
        await receive("devStatus", status)
        self.assertTrue(device.on)
        self.assertEqual(device.brightness, 42)
        reports.assert_called_with(device, "devStatus", status)

        newer = SimpleNamespace(transport=Mock(), listening_address="127.0.0.1")
        await receive("status", {"brightness": 73}, receiver=newer)
        self.assertEqual(device.brightness, 73)
        self.assertTrue(device.on)
        self.assertIs(device.transport, newer.transport)
        reports.assert_called_with(device, "status", {"brightness": 73})

        # DHCP updates must continue through upstream scan dispatch.
        await receive("scan", {"device": fingerprint, "sku": "H1270", "ip": "192.0.2.11"},
                      sender=("192.0.2.11", 4002))
        self.assertEqual(device.ip, "192.0.2.11")

        controller._closing = True
        await receive("status", {"brightness": 5}, sender=("192.0.2.11", 4002))
        self.assertEqual(device.brightness, 73)


if __name__ == "__main__":
    unittest.main()
