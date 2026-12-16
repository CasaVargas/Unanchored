"""Stock M5 LAN diagnostics. No vendor login, web server, or MQTT connection."""
import argparse
from contextlib import contextmanager, suppress
from ipaddress import IPv4Address, IPv4Network
import json
import logging
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

if __package__:
    from . import paths
else:
    import paths

ROOT = Path(__file__).resolve().parents[1]
REPO = "Django1982/ankermake-m5-protocol"
LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class LocalError(Exception):
    pass


@contextmanager
def protocol():
    """Only load the pinned transport from local media. No upstream startup code."""
    if __package__:
        from . import vendor_protocol
    else:
        sys.modules.setdefault("local", sys.modules[__name__])  # one LocalError class when run as a script
        import vendor_protocol
    sha = json.loads((ROOT / "sources.lock.json").read_text())["sources"][REPO]
    folder = vendor_protocol.location()
    if folder.exists():
        vendor_protocol.verify(folder, sha)
        sys.path.insert(0, str(folder))
        keep = sys.dont_write_bytecode
        sys.dont_write_bytecode = True  # never add unverified bytecode to the folder
        try:
            from libflagship import pppp, ppppapi
            yield pppp, ppppapi
        finally:
            sys.dont_write_bytecode = keep
            sys.path.remove(str(folder))
        return
    bundle = ROOT / "data/snapshot/repos" / (REPO + ".bundle")
    if not bundle.is_file():
        raise LocalError("Restore data/snapshot and run tools/preserve.py verify first.")
    with tempfile.TemporaryDirectory() as tmp:
        git = ["git", "-c", "protocol.allow=never", "-c", "protocol.file.allow=always"]
        subprocess.run([*git, "clone", "-q", "--no-checkout", bundle, tmp], check=True)
        subprocess.run([*git, "-C", tmp, "checkout", "-q", sha, "--", "cli", "libflagship", "ssl/ankermake-mqtt.crt"],
                       check=True)
        sys.path.insert(0, tmp)
        try:
            from libflagship import pppp, ppppapi
            yield pppp, ppppapi
        finally:
            sys.path.remove(tmp)


def select(config, index, override=None):
    printers = config["printers"]
    if type(printers) is not list or not 0 <= index < len(printers):
        raise LocalError("Printer index out of range.")
    item = printers[index]
    if item.get("model") != "V8111":
        raise LocalError("This version supports the stock M5 (V8111) only.")
    identity = item.get("p2p_duid") or item.get("p2p_did")
    if not isinstance(identity, str) or not re.fullmatch(r"[A-Za-z0-9]{7}-[0-9]{1,10}-[A-Za-z0-9]{5}", identity):
        raise LocalError("Check the saved M5 identity in your local configuration.")
    address = override or item.get("ip_addr")
    if not isinstance(address, str) or not any(IPv4Address(address) in net for net in LAN):
        raise LocalError("Specify one private printer IPv4 address with --ip.")
    return address, identity


@contextmanager
def session(modules, address, identity, report, connect, timeout=5):
    wire, engine = modules
    duid = wire.Duid.from_string(identity)
    if duid.serial > 0xffffffff:
        raise LocalError("Invalid printer identity.")
    api = engine.AnkerPPPPApi.open_lan(duid, address)
    try:
        deadline = time.monotonic() + timeout
        api.connect_lan_search()
        matched = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            msg = api.recv(timeout=remaining)
            if isinstance(msg, (wire.PktPunchPkt, wire.PktP2pRdy)):
                if msg.duid.pack() != duid.pack():
                    raise LocalError("Different printer at this address. Check the DHCP lease.")
            if isinstance(msg, wire.PktPunchPkt) and not matched:
                matched = True
                report["identity"] = "matched"
                if not connect:
                    yield None
                    return
                api.process(msg)
            elif matched and isinstance(msg, wire.PktP2pRdy):
                api.process(msg)
                break
            elif isinstance(msg, wire.PktClose):
                raise LocalError("Printer declined the session. Close other viewers and retry.")
            elif isinstance(msg, (wire.PktAlive, wire.PktHello)):
                api.process(msg)
        report["session"] = "established"
        api.start()
        yield api
    finally:
        if api.ident is not None:
            api.stop(timeout=2)
        api.sock.close()


NO_CAMERA_KEY = ("This profile has no camera key. A profile made from the printer's own "
                 "file may not have one. See Camera keys in docs/local.md.")


def camera(api, wire, account, printer):
    key, user = printer.get("p2p_key"), account.get("user_id")
    if not key:
        raise LocalError(NO_CAMERA_KEY)
    if not user:
        raise LocalError("Camera requires your existing local ankerctl configuration.")

    def send(command, **fields):
        payload = json.dumps({"commandType": command, **fields}).encode()
        api.send_xzyh(payload, cmd=wire.P2PCmdType.P2P_JSON_CMD, timeout=3)

    try:
        send(wire.P2PSubCmdType.START_LIVE, data={"encryptkey": key, "accountId": user})
        end = time.monotonic() + 10
        sample = bytearray()
        while time.monotonic() < end and len(sample) < 4 * 1024 * 1024:
            frame = api.recv_xzyh(chan=1, timeout=0.5)
            if frame:
                sample.extend(frame.data)
                if re.search(rb"\x00\x00\x01[\x07\x27\x47\x67]", sample) and re.search(
                        rb"\x00\x00\x01[\x05\x25\x45\x65]", sample):
                    return "h264_headers_observed"
        raise LocalError("No H.264 sequence header and keyframe observed within the limit.")
    finally:
        with suppress(OSError):
            send(wire.P2PSubCmdType.CLOSE_LIVE)


class UploadOnly:
    """Never allow a completion/start frame through this adapter."""
    def __init__(self, api, wire):
        self.api = api
        self.wire = wire

    def send_xzyh(self, data, *, cmd, timeout):
        if cmd != self.wire.P2PCmdType.P2P_SEND_FILE:
            raise LocalError("Unexpected upload command.")
        return self.api.send_xzyh(data, cmd=cmd, timeout=timeout)

    def recv_xzyh(self, **kwargs):
        return self.api.recv_xzyh(**kwargs)

    def reset_chan_tx(self, **kwargs):
        return self.api.reset_chan_tx(**kwargs)

    def aabb_request(self, data, *, frametype, **kwargs):
        if frametype not in (self.wire.FileTransfer.BEGIN, self.wire.FileTransfer.DATA):
            raise LocalError("Print execution is disabled.")
        return self.api.aabb_request(data, frametype=frametype, **kwargs)


def upload(api, modules, path, account):
    from cli.pppp import pppp_send_file
    wire, engine = modules
    data = path.read_bytes()
    if not data or b"\0" in data or path.suffix.lower() != ".gcode":
        raise LocalError("Select a nonempty plain .gcode file.")
    info = engine.FileUploadInfo.from_data(data, path.name, "Liberator",
                                            account.get("user_id") or "-", uuid.uuid4().hex.upper())
    pppp_send_file(UploadOnly(api, wire), info, data, rate_limit_mbps=5, show_progress=False)
    return "data_acknowledged_storage_unverified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("identify", "connect", "camera", "upload"))
    parser.add_argument("--printer", required=True, type=int)
    parser.add_argument("--ip", help="Override the saved private IPv4 address for this run")
    parser.add_argument("--config", type=Path,
                        default=paths.ankerctl_profile())
    parser.add_argument("--file", type=Path)
    parser.add_argument("--idle-and-replace-upload", action="store_true",
                        help="I verified the printer is idle and accept replacing the last upload")
    args = parser.parse_args()
    if args.action == "upload" and not (args.file and args.idle_and_replace_upload):
        parser.error("Upload may overwrite the last job. Requires --file and --idle-and-replace-upload.")
    report = dict(printer_index=args.printer, identity="untested", session="untested",
                  camera="untested", upload="untested", machine_state="unknown",
                  print_start="disabled", vendor_mqtt="unused")
    # The reference library logs printer identifiers. Keep the CLI output redacted.
    logging.disable(logging.CRITICAL)
    try:
        if not args.config.is_file():
            raise LocalError("No local configuration found. Supply --config with an existing profile.")
        config = json.loads(args.config.read_text())
        address, identity = select(config, args.printer, args.ip)
        account = config.get("account") or {}
        with protocol() as modules, session(modules, address, identity, report,
                                             args.action != "identify") as api:
            if args.action == "camera":
                report["camera"] = camera(api, modules[0], account, config["printers"][args.printer])
            if args.action == "upload":
                report["upload"] = upload(api, modules, args.file, account)
    except LocalError as exc:
        report["error"] = str(exc)
    except ImportError:
        report["error"] = "Missing protocol dependencies. See docs/local.md."
    except TimeoutError:
        report["error"] = "LAN timeout. Check the printer locally before retrying."
    except Exception as exc:
        report["error"] = f"{type(exc).__name__} during {args.action}. Check profile and LAN."
    print(json.dumps(report, indent=2))
    return int("error" in report)


if __name__ == "__main__":
    raise SystemExit(main())
