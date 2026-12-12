"""Exercise the pinned transfer service with an in-memory printer and no sockets."""
import contextlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
REPO = "Django1982/ankermake-m5-protocol"


network_attempts = []


def block_network(event, args):
    if event.startswith("socket."):
        network_attempts.append(event)
        raise AssertionError(f"Unexpected network operation: {event}")


def load_transfer(source):
    # Import only the transfer service. Do not start the Flask application,
    # load a live printer configuration, or create any external services.
    config = SimpleNamespace(open=lambda: contextlib.nullcontext(None))
    unavailable = Mock(side_effect=ConnectionError("MQTT unavailable"))
    stubs = {
        "web": SimpleNamespace(app=SimpleNamespace(config={"config": config}),
                               borrow_mqtt=unavailable),
        "web.lib.service": SimpleNamespace(Service=object),
        "web.service.pppp": SimpleNamespace(reserve_session=lambda i: contextlib.nullcontext()),
        "web.notifications": SimpleNamespace(AppriseNotifier=None, format_bytes=None),
        "libflagship.notifications.events": SimpleNamespace(EVENT_GCODE_UPLOADED=None),
        "cli.mqtt": None, "libflagship.mqttapi": None, "cli.config": None,
    }
    spec = importlib.util.spec_from_file_location(
        "web.service.filetransfer", source / "web/service/filetransfer.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


class TransferLab(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.recv_xzyh.return_value = SimpleNamespace(data=bytes(4))
        self.service = transfer.FileTransferService()
        self.service.notify = Mock()
        self.service._notify_apprise_upload = Mock()
        transfer.borrow_mqtt.reset_mock()

    def tearDown(self):
        self.assertEqual(network_attempts, [])

    def run_transfer(self, start):
        with patch.object(transfer.cli.pppp, "pppp_open", return_value=self.api):
            self.service.send_bytes(b"; simulation only\n" * 3000, "fixture.gcode",
                                    "simulation", start_print=start)

    def frames(self):
        return [call.kwargs["frametype"].name for call in self.api.aabb_request.call_args_list]

    def test_upload_only(self):
        self.run_transfer(False)
        self.assertEqual(self.frames(), ["BEGIN", "DATA", "DATA"])

    def test_new_job_request_with_mqtt_unavailable(self):
        with self.assertLogs(transfer.log, level="WARNING"):
            self.run_transfer(True)
        self.assertTrue(transfer.borrow_mqtt.called)
        self.assertEqual(self.frames(), ["BEGIN", "DATA", "DATA", "END"])

    def test_failed_data_never_reaches_start(self):
        self.api.aabb_request.side_effect = [None, TimeoutError("fixture timeout")]
        with self.assertLogs(transfer.log, level="WARNING"), self.assertRaises(ConnectionError):
            self.run_transfer(True)
        self.assertEqual(self.frames(), ["BEGIN", "DATA"])
        self.api.stop.assert_called_once()


if __name__ == "__main__":
    sha = json.loads((ROOT / "sources.lock.json").read_text())["sources"][REPO]
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        subprocess.run(["git", "clone", "--quiet", "--no-checkout",
                        ROOT / "data/snapshot/repos" / (REPO + ".bundle"), source], check=True)
        subprocess.run(["git", "-C", source, "checkout", "-q", "--detach", sha], check=True)
        sys.addaudithook(block_network)
        sys.path.insert(0, tmp)
        transfer = load_transfer(source)
        unittest.main(verbosity=2)
