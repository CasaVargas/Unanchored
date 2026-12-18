"""Read M5 notices from an authorized local MQTT broker. No control or publishing."""
import argparse
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import socket
import ssl
import sys
import time

if __package__:
    from . import local, paths
else:
    import local
    import paths


def endpoint(value):
    address = IPv4Address(value)
    if str(address) != "127.0.0.1" and not any(address in net for net in local.LAN):
        raise ValueError("Expected a private broker address")
    return str(address)


def profile(config, index, models=("V8111",)):
    printers = config["printers"]
    if not isinstance(printers, list) or not 0 <= index < len(printers):
        raise ValueError("Invalid index")
    item = printers[index]
    serial = item["sn"]
    if item["model"] not in models or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", serial):
        raise ValueError("Invalid M5 profile")
    if sum(p["sn"] == serial for p in printers) != 1:
        raise ValueError("Ambiguous M5 profile")
    key = bytes.fromhex(item["mqtt_key"])
    if len(key) not in (16, 24, 32):
        raise ValueError("Invalid key length")
    return f"/phone/maker/{serial}/notice", key


class Readings:
    """Only emit observed numbers. Never infer idle, completion or permission to print."""
    def __init__(self, topic, key, codec, scale=10000, formats=(2,)):
        self.formats = formats                          # header formats this printer model may send
        self.least = 41 if 1 in formats else 81         # header, one cipher block, checksum
        self.topic = topic
        self.key = key
        self.codec = codec
        self.scale = scale
        self.values = {}
        self.rejected = 0

    def accept(self, message):
        if (message.topic != self.topic or message.retain or message.dup
                or not self.least <= len(message.payload) <= 65535):
            self.rejected += 1
            return
        try:
            packet, tail = self.codec.MqttMsg.parse(message.payload, key=self.key)
            if tail or packet.m5 not in self.formats or packet.packet_type != self.codec.MqttPktType.Single:
                raise ValueError
            content = json.loads(packet.data)
        except Exception:
            # Upstream errors can include packet bytes. Never print them.
            self.rejected += 1
            return
        changes = {}
        for event in content if isinstance(content, list) else [content]:
            if not isinstance(event, dict):
                continue
            cmd = event.get("commandType")
            if type(cmd) is not int:
                continue
            if cmd in (1003, 1004):
                raw = event.get("currentTemp", event.get("value"))
                if type(raw) is int and 0 <= raw <= 50000:
                    changes["nozzle_c" if cmd == 1003 else "bed_c"] = raw / 100
                goal = event.get("targetTemp")
                if type(goal) is int and 0 <= goal <= 50000:
                    changes["nozzle_target_c" if cmd == 1003 else "bed_target_c"] = goal / 100
            elif cmd in (1000, 1001):
                if cmd == 1000 and type(event.get("value")) is int:
                    # One M5 sent 8 while heating for a print, then 1, then 4 when done.
                    # 3 is stopped in one firmware analysis. History tells finished from stopped.
                    changes["print_state"] = {1: "printing", 2: "paused", 8: "heating", 0: "ended",
                                              3: "ended", 4: "ended"}.get(event["value"], "unknown")
                value = event.get("progress")
                if type(value) in (int, float) and 0 <= value <= self.scale:
                    changes["reported_progress_pct"] = round(100 * value / self.scale, 2)
            elif cmd in (1005, 1006, 1021):
                # From the status reply. On one real M5 the Z value followed M290 in 1/100 mm.
                # The speed and fan values stayed 0 when idle. Their meaning is unverified.
                raw = event.get("value")
                if type(raw) is int and -100000 <= raw <= 100000:
                    changes[{1005: "fan_reported", 1006: "speed_reported", 1021: "z_reported"}[cmd]] = raw
            elif cmd == 1007:
                # Levelling progress: a point count out of 50. Not seen on hardware yet.
                point = event.get("value")
                if type(point) is int and 0 <= point <= 50:
                    changes["level_point"] = point
            elif cmd == 1072:
                if event.get("isLeveled") in (0, 1):
                    changes["levelled"] = bool(event["isLeveled"])
            elif cmd == 1052:
                layer = event.get("value", event.get("currentLayer", event.get("layer")))
                if type(layer) is int and 0 <= layer < 1000000:
                    changes["layer"] = layer

        self.values.update(changes)
        return changes

    def report(self):
        return {"observed": self.values.copy(), "ignored_messages": self.rejected,
                "machine_state": "unknown", "print_start": "disabled"}


def tls(ca, cert, key):
    context = ssl.create_default_context(cafile=str(ca))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    return context


def observe(readings, address, port, context, seconds, on_ready=None, *, stop=None, on_values=None):
    import paho.mqtt.client as mqtt
    address = endpoint(address)
    if not 1 <= port <= 65535 or not 1 <= seconds <= 60:
        raise ValueError("Invalid port or duration")
    if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
        raise ValueError("TLS verification required")

    class DirectReader(mqtt.Client):
        # Paho 2.2 socket hook. No proxy inheritance and close on TLS failure.
        def _create_socket(self):
            sock = socket.create_connection((address, port), timeout=5)
            try:
                return context.wrap_socket(sock, server_hostname=address)
            except BaseException:
                sock.close()
                raise

        def publish(self, *args, **kwargs):
            raise PermissionError("Read-only client")

    client = DirectReader(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311,
                          clean_session=True, reconnect_on_failure=False)
    client.tls_set_context(context)
    subscribed = False

    def connected(client, userdata, flags, reason, properties):
        if reason.is_failure:
            raise ConnectionError("MQTT connection refused")
        result, _ = client.subscribe(readings.topic, qos=0)
        if result != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError("Subscription not sent")

    def ready(client, userdata, mid, reasons, properties):
        nonlocal subscribed
        if not reasons or any(reason.is_failure for reason in reasons):
            raise ConnectionError("Subscription refused")
        subscribed = True
        if on_ready:
            on_ready()

    client.on_connect = connected
    client.on_subscribe = ready

    def received(client, userdata, message):
        changes = readings.accept(message)
        if changes and on_values and subscribed:
            on_values(changes)

    client.on_message = received
    client.connect_timeout = 5
    try:
        client.connect(address, port, keepalive=30)
        deadline = time.monotonic() + seconds
        while not (stop and stop.is_set()):
            if time.monotonic() >= deadline and (stop is None or not subscribed):
                break
            if client.loop(timeout=0.2) != mqtt.MQTT_ERR_SUCCESS:
                raise ConnectionError("Local broker disconnected")
        if not subscribed and not (stop and stop.is_set()):
            raise ConnectionError("Subscription not confirmed")
        return readings.report()
    finally:
        client.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=paths.ankerctl_profile())
    parser.add_argument("--printer", type=int, required=True)
    parser.add_argument("--check-profile", action="store_true",
                        help="Validate the selected local profile without opening any connection")
    parser.add_argument("--broker", type=endpoint)
    parser.add_argument("--port", type=int, default=8883)
    parser.add_argument("--ca", type=Path)
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--progress-scale", type=int, choices=[100, 10000], default=10000)
    args = parser.parse_args()
    try:
        topic, key = profile(json.loads(args.config.read_text()), args.printer)
        if args.check_profile:
            print(json.dumps({"printer_index": args.printer, "profile": "valid_format",
                              "broker": "untested", "printer": "untested"}))
            return 0
        if not all((args.broker, args.ca, args.cert, args.key)):
            parser.error("Reading requires --broker, --ca, --cert and --key")
        context = tls(args.ca, args.cert, args.key)
        with local.protocol():
            from libflagship import mqtt as codec
            readings = Readings(topic, key, codec, args.progress_scale)
            result = observe(readings, args.broker, args.port, context, args.seconds)
    except local.LocalError as exc:
        parser.exit(2, f"{exc}\n")
    except Exception as exc:
        parser.exit(2, f"{type(exc).__name__}: check profile, broker, reader certificate and CA.\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["observed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
