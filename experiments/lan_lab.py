"""Exercise the pinned wire codec and real UDP sessions, confined to loopback."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import local

ID = "TESTABC-000123-ABCDE"
ADDR = "127.0.0.1"
violations = []


def loopback_only(event, args):
    if event in ("socket.sendto", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname"):
        host = args[0] if event.startswith("socket.get") else args[1][0]
        if host != ADDR:
            violations.append(event)
            raise AssertionError("Non-loopback destination")


class LAN(unittest.TestCase):
    def setUp(self):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.server.bind((ADDR, 0))
        self.server.settimeout(2)
        self.addCleanup(self.server.close)
        port = patch.object(engine, "PPPP_LAN_PORT", self.server.getsockname()[1])
        port.start()
        self.addCleanup(port.stop)
        self.report = {}
        self.received = []
        self.errors = []
        self.frames = []

    def tearDown(self):
        self.assertFalse(violations)
        self.assertFalse(self.errors)

    def simulate(self, action):
        def run():
            try:
                duid = wire.Duid.from_string(ID)
                wrong = wire.Duid.from_string("TESTABC-000124-ABCDE")
                while True:
                    payload, peer = self.server.recvfrom(65535)
                    msg = wire.Message.parse(payload)[0]
                    self.received.append(msg.type)
                    if isinstance(msg, wire.PktLanSearch):
                        reply = wire.PktPunchPkt(wrong if action == "wrong" else duid)
                    elif isinstance(msg, wire.PktP2pRdy):
                        reply = wire.PktP2pRdy(wrong if action == "switched" else duid)
                    elif isinstance(msg, wire.PktDrw):
                        ack = wire.PktDrwAck(chan=msg.chan, count=1, acks=[msg.index])
                        self.server.sendto(ack.pack(), peer)
                        if msg.chan == 0:
                            header, _ = wire.Xzyh.parse(msg.data)
                            if action == "camera":
                                command = json.loads(header.data)["commandType"]
                                self.frames.append(command)
                                if command == wire.P2PSubCmdType.CLOSE_LIVE:
                                    continue
                                header.data = bytes.fromhex("00000167010000016501")
                                header.chan = 1
                            else:
                                header.data = bytes(4)
                            header.len = len(header.data)
                            reply = wire.PktDrw(chan=header.chan, index=0, data=header.pack())
                        else:
                            header, body, tail = wire.Aabb.parse_with_crc(msg.data)
                            self.frames.append(header.frametype)
                            response = wire.Aabb(wire.FileTransfer.REPLY, 0, 0, 1)
                            reply = wire.PktDrw(chan=1, index=len(self.frames)-1,
                                                data=response.pack_with_crc(bytes(1)))
                    elif isinstance(msg, wire.PktClose) and wire.Type.P2P_RDY_ACK in self.received:
                        return
                    else:
                        continue
                    self.server.sendto(reply.pack(), peer)
                    if action in ("identify", "wrong") or (action == "switched" and isinstance(msg, wire.PktP2pRdy)):
                        return
            except Exception as exc:
                self.errors.append(exc)
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def session(self, connect=True):
        return local.session((wire, engine), ADDR, ID, self.report, connect, timeout=1)

    def test_identity_only(self):
        self.simulate("identify")
        with self.session(False):
            pass
        self.worker.join(2)
        self.assertEqual(self.received, [wire.Type.LAN_SEARCH])
        self.assertEqual(self.report, {"identity": "matched"})

    def test_session_closes(self):
        self.simulate("connect")
        with self.session() as api:
            self.assertTrue(api.is_alive())
        self.worker.join(3)
        self.assertFalse(self.worker.is_alive())
        self.assertEqual(self.received[-2:], [wire.Type.P2P_RDY_ACK, wire.Type.CLOSE])
        self.assertEqual(api.sock.fileno(), -1)

    def test_wrong_device(self):
        self.simulate("wrong")
        with self.assertRaises(local.LocalError), self.session():
            self.fail()
        self.worker.join(2)
        self.assertEqual(self.received, [wire.Type.LAN_SEARCH])

    def test_identity_changes(self):
        self.simulate("switched")
        with self.assertRaises(local.LocalError), self.session():
            self.fail()
        self.worker.join(2)
        self.assertNotIn("session", self.report)

    def test_silent_device(self):
        with self.assertRaises(TimeoutError), self.session():
            self.fail()

    def test_udp_camera(self):
        self.simulate("camera")
        with self.session() as api:
            result = local.camera(api, wire, {"user_id": "fixture"}, {"p2p_key": "test"})
        self.worker.join(3)
        self.assertEqual(result, "h264_headers_observed")
        self.assertEqual(self.frames, [wire.P2PSubCmdType.START_LIVE, wire.P2PSubCmdType.CLOSE_LIVE])

    def test_confirmed_slicer_start(self):
        self.slicer_exchange(True)

    def test_slicer_exchange(self):
        self.slicer_exchange(False)

    def slicer_exchange(self, start):
        from tools import printer_link
        from contextlib import nullcontext
        packet = wire.PktPunchPkt(wire.Duid.from_string(ID)).pack()
        fingerprint = printer_link.setup.identity(packet)
        self.assertIsNotNone(fingerprint)
        self.simulate("upload")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(printer_link.setup, "discover", return_value=packet), \
                patch.object(local, "protocol", return_value=nullcontext((wire, engine))):
            path = Path(tmp) / "Liberator.gcode"
            path.write_bytes(b"; simulated transfer only\n")
            printer_link.exchange(ADDR, fingerprint, path, start=start)
        self.worker.join(3)
        expected = [wire.FileTransfer.BEGIN, wire.FileTransfer.DATA]
        if start:
            expected.append(wire.FileTransfer.END)
        self.assertEqual(self.frames, expected)

    def test_udp_upload_only(self):
        self.simulate("upload")
        with tempfile.TemporaryDirectory() as tmp, self.session() as api:
            path = Path(tmp) / "fixture.gcode"
            path.write_bytes(b"; local test only\n")
            local.upload(api, (wire, engine), path, {})
        self.worker.join(3)
        self.assertEqual(self.frames, [wire.FileTransfer.BEGIN, wire.FileTransfer.DATA])

    def test_no_start_frame(self):
        api = Mock()
        api.recv_xzyh.return_value = SimpleNamespace(data=bytes(4))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.gcode"
            path.write_bytes(b"; test only\n" * 3000)
            local.upload(api, (wire, engine), path, {})
        with self.assertRaises(local.LocalError):
            local.UploadOnly(api, wire).aabb_request(b"", frametype=wire.FileTransfer.END)
        self.assertEqual([c.kwargs["frametype"].name for c in api.aabb_request.call_args_list],
                         ["BEGIN", "DATA", "DATA"])

    def test_camera_headers_and_close(self):
        api = Mock()
        api.recv_xzyh.side_effect = [SimpleNamespace(data=b"\0\0\1\x67\x01\0"),
                                     SimpleNamespace(data=b"\0\1\x65\x01")]
        self.assertEqual(local.camera(api, wire, {"user_id": "fixture"}, {"p2p_key": "test"}),
                         "h264_headers_observed")
        self.assertEqual(json.loads(api.send_xzyh.call_args.args[0])["commandType"],
                         wire.P2PSubCmdType.CLOSE_LIVE)

    def test_camera_error_closes(self):
        api = Mock()
        api.recv_xzyh.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            local.camera(api, wire, {"user_id": "fixture"}, {"p2p_key": "test"})
        self.assertEqual(api.send_xzyh.call_count, 2)


if __name__ == "__main__":
    sys.addaudithook(loopback_only)
    with local.protocol() as (wire, engine):
        unittest.main(verbosity=2)
