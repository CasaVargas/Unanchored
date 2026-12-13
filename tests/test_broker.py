import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import broker


class BrokerTests(unittest.TestCase):
    def test_relay_only_accepts_the_saved_address(self):
        with broker.Relay({"host": "127.0.0.1", "printer": "192.168.1.55"}) as relay:
            self.assertFalse(relay.verify_request(None, ("192.168.1.54", 10000)))
            self.assertTrue(relay.verify_request(None, ("192.168.1.55", 10001)))

    def test_manual_config_preserved(self):
        with TemporaryDirectory() as directory:
            config = Path(directory) / "broker.json"
            config.write_text('{"port": 9876}')
            with patch.object(broker.live, "BROKER", config), self.assertRaises(ValueError):
                broker.provision("TEST", "test.invalid", "192.168.1.50", "192.168.1.60")
            self.assertEqual(json.loads(config.read_text()), {"port": 9876})

    @patch.dict("os.environ", {"DOCKER_HOST": "tcp://remote.invalid"})
    def test_refuse_remote_engine(self):
        with self.assertRaises(ValueError):
            broker.compose("up", "-d")
