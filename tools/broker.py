"""Manage a single local M5 broker, without changing DNS or system trust."""
import json
import os
from pathlib import Path
import select
import socket
import socketserver
import ssl
import subprocess
import tempfile
import threading
import time

from tools import live, telemetry
from tools import paths

HOME = paths.broker_home()
ROOT = Path(__file__).resolve().parents[1]
HOSTS = {"us": "make-mqtt.ankermake.com", "eu": "make-mqtt-eu.ankermake.com"}
NO_WORKFLOW = "Install the workflow dependencies first."
NO_PROTOCOL = "This build is missing its printer protocol. Reinstall Unanchored."


def no_protocol():
    """What to say when the printer protocol did not load."""
    return NO_PROTOCOL if paths.bundled() else NO_WORKFLOW


def acls(serial):
    """Topic rules for the app listener and the printer listener, for one M5.

    A stock M5 answers G-code on command/reply (seen on one printer). It logs
    in with a user name, and Mosquitto applies plain "topic" lines to anonymous
    clients only, so the printer listener uses "pattern" lines. With "topic"
    lines the broker silently dropped everything the printer sent.
    """
    phone, device = f"/phone/maker/{serial}/", f"/device/maker/{serial}/"
    heard = ("notice", "command/reply", "query/reply")
    sent = ("command", "query")
    app = "user liberator\n" + "".join(f"topic read {phone}{t}\n" for t in heard) \
        + "".join(f"topic write {device}{t}\n" for t in sent)
    printer = "".join(f"pattern write {phone}{t}\n" for t in heard) \
        + "".join(f"pattern read {device}{t}\n" for t in sent)
    return app, printer


def make_certs(base, domain):
    """Write the CA, broker and app certificates and keys under base."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError:
        raise ValueError("Install the workflow dependencies first.") from None
    import datetime
    import ipaddress
    base = Path(base)
    (base / "server").mkdir(mode=0o700, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc)

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def write(path, data):
        path = base / path
        path.touch(mode=0o600)
        path.chmod(0o600)
        path.write_bytes(data)

    def save(key, key_path, cert, cert_path):
        write(key_path, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        write(cert_path, cert.public_bytes(serialization.Encoding.PEM))

    def build(subject, key, issuer, signer, days, *extensions):
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=days)))
        for extension, critical in extensions:
            builder = builder.add_extension(extension, critical)
        return builder.sign(signer, hashes.SHA256())

    ca_key = rsa.generate_private_key(65537, 3072)
    ca_name = name("Liberator MQTT CA")
    ca = build(ca_name, ca_key, ca_name, ca_key, 3650,
               (x509.BasicConstraints(ca=True, path_length=None), True),
               (x509.KeyUsage(False, False, False, False, False, True, True, False, False), True),
               (x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False))
    save(ca_key, "ca.key", ca, "server/ca.pem")
    for stem, cn, usage, sans in [
            ("server/broker", domain, ExtendedKeyUsageOID.SERVER_AUTH,
             [x509.DNSName(domain), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            ("app", "liberator", ExtendedKeyUsageOID.CLIENT_AUTH, [])]:
        key = rsa.generate_private_key(65537, 2048)
        extensions = [(x509.BasicConstraints(ca=False, path_length=None), True),
                      (x509.ExtendedKeyUsage([usage]), False),
                      (x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)]
        if sans:
            extensions.append((x509.SubjectAlternativeName(sans), False))
        cert = build(name(cn), key, ca_name, ca_key, 825, *extensions)
        save(key, stem + ".key", cert, stem + ".pem")


def mosquitto_conf(config_dir, app_listener, printer_listener):
    """Mosquitto settings. The app listener needs a client certificate.

    Errors only: Mosquitto 2.1 warns about each ACL pattern line, and those name the serial.
    """
    return f"""per_listener_settings true
persistence false
log_type error
retain_available false
listener {app_listener}
certfile {config_dir}/broker.pem
keyfile {config_dir}/broker.key
cafile {config_dir}/ca.pem
require_certificate true
use_identity_as_username true
allow_anonymous false
acl_file {config_dir}/app.acl
listener {printer_listener}
certfile {config_dir}/broker.pem
keyfile {config_dir}/broker.key
allow_anonymous true
acl_file {config_dir}/printer.acl
"""


def provision(serial, domain, printer_ip, host):
    if live.BROKER.exists() or HOME.exists():
        raise ValueError("Existing broker settings preserved. Check the selected M5.")
    HOME.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME.parent) as tmp:
        base = Path(tmp)
        server = base / "server"
        server.mkdir(mode=0o700)

        make_certs(base, domain)
        app, printer = acls(serial)
        (server / "app.acl").write_text(app, encoding="utf-8")
        (server / "printer.acl").write_text(printer, encoding="utf-8")
        (server / "mosquitto.conf").write_text(mosquitto_conf("/config", "8883", "8789"), encoding="utf-8")
        for path in base.rglob("*"):
            if path.is_file():
                path.chmod(0o600)
        base.rename(HOME)
    options = dict(address="127.0.0.1", port=8883, ca=str(HOME / "server/ca.pem"),
                   cert=str(HOME / "app.pem"), key=str(HOME / "app.key"),
                   domain=domain, printer=printer_ip, host=host, managed=True)
    with live.BROKER.open("x", encoding="utf-8") as f:
        json.dump(options, f, indent=2)
    return options


def compose(*args):
    env = dict(os.environ, BROKER_CONFIG=str(HOME / "server"),
               BROKER_UID=str(os.getuid()), BROKER_GID=str(os.getgid()))
    if not (env.get("DOCKER_HOST") or subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            text=True, timeout=5).strip()).startswith("unix://"):
        raise ValueError("Select your local Docker Desktop context.")
    subprocess.run(["docker", "compose", "-f", str(ROOT / "compose.broker.yaml"), *args],
                   env=env, check=True, capture_output=True, timeout=90)


class DockerRunner:
    """Developer fallback. Needs Docker Desktop."""
    hint = "Check Docker Desktop and broker logs."

    def start(self):
        compose("up", "-d")

    def stop(self):
        compose("stop")

    def restart(self):
        compose("restart")


class NativeRunner:
    """Mosquitto as a child process. Never restarted if it dies."""
    hint = "Check broker.log in the broker folder."

    def __init__(self, binary, home):
        self.binary = Path(binary)
        self.home = Path(home)
        self.process = None

    def start(self):
        if self.process and self.process.poll() is None:
            return
        conf = self.home / "server/native.conf"
        folder, command, cwd = str(self.home / "server"), [str(self.binary), "-c", str(conf)], None
        if os.name == "nt":
            # Mosquitto opens files by their ANSI names, so a user folder such as
            # C:\Users\Jörg would not open. Relative names never hold it.
            folder, command, cwd = ".", [str(self.binary), "-c", conf.name], conf.parent
        conf.write_text(mosquitto_conf(folder, "8883 127.0.0.1", "18789 127.0.0.1"),
                        encoding="utf-8")
        conf.chmod(0o600)
        path = self.home / "broker.log"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "ab") as log:
            os.chmod(path, 0o600)
            self.process = subprocess.Popen(command, cwd=cwd,
                                            stdout=log, stderr=log, stdin=subprocess.DEVNULL)

    def exited(self, grace=.5):
        """True if the broker process ended within grace seconds."""
        if not self.process:
            return True
        try:
            self.process.wait(grace)
        except subprocess.TimeoutExpired:
            return False
        return True

    def stop(self):
        process, self.process = self.process, None
        if not process or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def restart(self):
        self.stop()
        self.start()


def runner():
    binary = paths.tool("mosquitto")
    if binary:
        return NativeRunner(binary, HOME)
    if paths.bundled():
        raise ValueError("This build is missing its broker. Reinstall Unanchored.")
    return DockerRunner()


def check_tls(options):
    context = telemetry.tls(options["ca"], options["cert"], options["key"])
    with socket.create_connection(("127.0.0.1", 8883), timeout=2) as sock:
        with context.wrap_socket(sock, server_hostname="127.0.0.1") as client:
            client.sendall(b"\x10\x0e\x00\x04MQTT\x04\x02\x00\x0a\x00\x02ok")
            return client.recv(4) == b"\x20\x02\x00\x00"


class Forward(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.create_connection(("127.0.0.1", 18789), timeout=4) as upstream:
            self.request.settimeout(5)
            upstream.settimeout(5)
            peers = {self.request: upstream, upstream: self.request}
            while not self.server.stopping.is_set():
                for src in select.select(list(peers), [], [], 1)[0]:
                    data = src.recv(65536)
                    if not data:
                        return
                    peers[src].sendall(data)


class Relay(socketserver.ThreadingTCPServer):
    allow_reuse_address = os.name != "nt"       # on Windows it would share a port in use
    daemon_threads = True

    def __init__(self, options):
        self.printer = options["printer"]
        self.stopping = threading.Event()
        super().__init__((options["host"], 8789), Forward)

    def verify_request(self, request, peer):
        return peer[0] == self.printer


class Manager:
    def __init__(self):
        self.relay = None
        self.runner = None
        self.lock = threading.RLock()
        self.closed = False

    def close(self):
        """Stop for good: no later start spawns anything. Never raises, never touches Docker."""
        with self.lock:
            self.closed = True
            self._stop()

    def _stop(self):
        """Stop the relay and a native broker."""
        if isinstance(self.runner, NativeRunner):
            try:
                self.runner.stop()
            except Exception:
                pass
        if self.relay:
            self.relay.stopping.set()
            self.relay.shutdown()
            self.relay.server_close()
            self.relay = None

    def action(self, op, target, modules):
        with self.lock:
            return self._action(op, target, modules)

    def _action(self, op, target, modules):
        if not modules:
            raise ValueError(no_protocol())
        config, index = live.profile(target[1], modules[0])
        telemetry.profile(config, index, tuple(live.packet.MODELS))
        serial = config["printers"][index]["sn"]
        domain = HOSTS[config["account"]["region"]]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((target[0], 8789))
            host = telemetry.endpoint(route.getsockname()[0])
        result = dict(host=host, printer=target[0], domain=domain, running=False)
        if not live.BROKER.exists():
            if op != "start":
                return result
            opts = provision(serial, domain, target[0], host)
        else:
            opts = json.loads(live.BROKER.read_text(encoding="utf-8"))
        if not opts.get("managed"):
            raise ValueError("Your custom broker settings are unchanged. Choose Local MQTT → Monitor.")
        if op == "stop":
            self._stop()
            if self.runner is None:
                self.runner = runner()
            if not isinstance(self.runner, NativeRunner):
                self.runner.stop()
            (HOME / "disabled").touch()
            return result
        if (opts["printer"], opts["host"], opts["domain"]) != (target[0], host, domain) or (
                f"topic read /phone/maker/{serial}/notice" not in (HOME / "server/app.acl").read_text(encoding="utf-8").splitlines()):
            raise ValueError("Broker settings differ from this M5 or this computer's address. Check DHCP reservations.")
        if op == "start":
            if self.closed:
                raise ValueError("Unanchored is shutting down.")
            # Brokers set up before the console existed lack the reply topics.
            wanted = dict(zip(("app.acl", "printer.acl"), acls(serial)))
            stale = [name for name, text in wanted.items() if (HOME / "server" / name).read_text(encoding="utf-8") != text]
            for name in stale:
                (HOME / "server" / name).write_text(wanted[name], encoding="utf-8")
                (HOME / "server" / name).chmod(0o600)
            if self.runner is None:
                self.runner = runner()
            before = getattr(self.runner, "process", None)
            self.runner.start()
            if stale:
                self.runner.restart()
            for _ in range(20):
                try:
                    if check_tls(opts):
                        break
                except OSError:
                    pass
                time.sleep(.25)
            else:
                raise ValueError("MQTT handshake failed. " + self.runner.hint)
            # A broker left over from an earlier run answers the handshake while ours
            # exits with "Address already in use". Only a new child is checked.
            if (isinstance(self.runner, NativeRunner) and self.runner.process is not before
                    and self.runner.exited()):
                self.runner.process = None
                raise ValueError("Another broker is already using port 8883. Stop it, then try again. "
                                 + self.runner.hint)
            if not self.relay:
                self.relay = Relay(opts)
                threading.Thread(target=self.relay.serve_forever, daemon=True).start()
            (HOME / "disabled").unlink(missing_ok=True)
        try:
            result["running"] = bool(self.relay and check_tls(opts))
        except OSError:
            pass
        return result
