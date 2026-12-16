"""On-demand, identity-bound M5 video and local MQTT sessions."""
import base64
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import uuid

from tools import local, packet, telemetry
from tools import paths
from docker import setup_server as setup

PROFILE = paths.ankerctl_profile()
BROKER = paths.data_dir() / "broker.json"
NO_CAMERA_KEY = local.NO_CAMERA_KEY


def profile(fingerprint, wire):
    if not PROFILE.is_file():
        raise ValueError("Sign in once on the setup page (Camera keys), or run Setup-Camera.command.")
    try:
        config = json.loads(PROFILE.read_text())
        matches = []
        for index, printer in enumerate(config["printers"]):
            if printer.get("model") not in packet.MODELS:
                continue
            identity = printer.get("p2p_duid") or printer.get("p2p_did")
            packed = wire.Duid.from_string(identity).pack()
            if hashlib.sha256(packed).hexdigest() == fingerprint:
                matches.append(index)
        if len(matches) == 1:
            return config, matches[0]
    except Exception:
        raise ValueError("Cannot read this local ankerctl profile.") from None
    raise ValueError("No unique M5 or M5C in the local profile matches the selected printer.")


def decode(stream, receive):
    """Extract complete JPEGs from FFmpeg without writing camera data to disk."""
    buffer = bytearray()
    while chunk := stream.read(16384):
        buffer.extend(chunk)
        while (end := buffer.find(b"\xff\xd9")) >= 0:
            frame = bytes(buffer[:end+2])
            del buffer[:end+2]
            if frame.startswith(b"\xff\xd8"):
                receive(frame)
        if len(buffer) > 4 * 1024 * 1024:
            return


def video(api, wire, account, printer, receive, active):
    ffmpeg = paths.tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("Install FFmpeg to decode camera video.")
    user, key = account.get("user_id"), printer.get("p2p_key")
    if not key:
        raise ValueError(NO_CAMERA_KEY)
    if not user:
        raise ValueError("Missing camera authorization in the M5 profile.")

    def send(command, **fields):
        api.send_xzyh(json.dumps(dict(commandType=command, **fields)).encode(),
                      cmd=wire.P2PCmdType.P2P_JSON_CMD, timeout=3)

    args = [ffmpeg, "-nostdin", "-loglevel", "error", "-threads", "2",
            "-probesize", "32768", "-analyzeduration", "0", "-f", "h264", "-i", "pipe:0",
            "-an", "-vf", "fps=6,scale=960:-2", "-q:v", "5", "-f", "mjpeg", "pipe:1"]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as proc:
        reader = threading.Thread(target=decode, args=(proc.stdout, receive), daemon=True)
        reader.start()
        try:
            send(wire.P2PSubCmdType.START_LIVE, data={"encryptkey": key, "accountId": user})
            while active() and proc.poll() is None:
                frame = api.recv_xzyh(chan=1, timeout=0.5)
                if frame:
                    data = memoryview(frame.data)
                    while data:
                        data = data[os.write(proc.stdin.fileno(), data):]
        finally:
            with suppress(Exception):
                send(wire.P2PSubCmdType.CLOSE_LIVE)
            proc.kill()
            reader.join(2)


class Camera:
    def __init__(self):
        self.worker = None
        self.frame = None
        self.status = "Camera off"
        self.until = 0
        self.owner = None
        self.sink = None            # tools/timelapse.Timelapse.frame, offered every decoded frame

    def running(self):
        return self.worker is not None and self.worker.is_alive()

    def start(self, target, modules):
        if self.running():
            raise ValueError("Close the current camera first.")
        config, index = profile(target[1], modules[0])
        if not packet.CAMERA[packet.MODELS[config["printers"][index]["model"]]]:
            raise ValueError("The M5C has no camera.")
        self.owner = target
        self.frame = None
        self.until = time.monotonic() + 8
        self.status = "Opening camera…"
        self.worker = threading.Thread(target=self.capture, daemon=True,
            args=(target, modules, config["account"], config["printers"][index]))
        self.worker.start()

    def capture(self, target, modules, account, printer):
        ip, fingerprint = target
        self.last = time.monotonic()

        def active():
            now = time.monotonic()
            return now < self.until and now - self.last < 15

        def receive(frame):
            self.frame = (time.monotonic(), base64.b64encode(frame).decode("ascii"))
            self.last = self.frame[0]
            if self.sink:
                self.sink(frame)

        try:
            packet = setup.discover(ip)
            if setup.identity(packet) != fingerprint:
                self.status = "Device identity changed."
                return
            duid, _ = modules[0].Duid.parse(packet[4:])
            with local.session(modules, ip, str(duid), {}, True) as api:
                if active():
                    video(api, modules[0], account, printer, receive, active)
            self.status = "Camera closed." if not self.until else "Camera stream ended. Check other viewers."
        except Exception:
            self.status = "Camera unavailable. Check authorization, FFmpeg and other viewers."
        finally:
            self.frame = None

    def poll(self, target, stop=False):
        if self.owner != target:
            raise ValueError("Camera selection changed.")
        if stop:
            self.until = 0
            return {"status": "Camera off"}
        frame = self.frame
        if self.running() and self.until:
            self.until = time.monotonic() + 8
            if frame and time.monotonic() - frame[0] < 3:
                return {"active": True, "status": "Live", "jpeg": frame[1]}
            return {"active": True, "status": "Waiting for video…"}
        return {"status": self.status}


class Feed:
    """One explicit subscription, discarded when the viewing tab stops polling."""
    def __init__(self):
        self.thread = None
        self.model = "m5"           # set from the saved profile when a monitor starts
        self.lock = threading.RLock()
        self.target = None
        self.until = 0
        self.values = {}
        self.client = None
        self.status = "Disconnected"
        self.heard = threading.Condition()
        self.replies = []
        self.listed = (0, [])       # (count, entries) from the printer's last file list
        self.picked = (0, None)     # (count, path) from the printer's last file notice
        self.watcher = None         # tools/history.Tracker. Only told what was seen and sent

    def start(self, target, modules, source):
        import ssl
        import paho.mqtt.client as mqtt
        from libflagship import mqtt as codec
        from libflagship.mqttapi import AnkerMQTTBaseClient
        if self.thread and self.thread.is_alive():
            raise ValueError("A monitor is running for another printer or broker. Disconnect it first.")
        config, index = profile(target[1], modules[0])
        topic, key = telemetry.profile(config, index, tuple(packet.MODELS))
        model = packet.MODELS[config["printers"][index]["model"]]
        build = packet.sender(model, AnkerMQTTBaseClient.make_mqtt_pkt)
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
        client.connect_timeout = 6
        if source == "vendor":
            account = config["account"]
            host = {"us": "make-mqtt.ankermake.com", "eu": "make-mqtt-eu.ankermake.com"}[account["region"]]
            port = 8789
            cert = Path(codec.__file__).parents[1] / "ssl/ankermake-mqtt.crt"
            context = ssl.create_default_context(cafile=str(cert))
            client.username_pw_set("eufy_" + str(account["user_id"]), account["email"])
        elif source == "local":
            if not BROKER.is_file():
                raise ValueError("Open Broker setup and start the local broker.")
            options = json.loads(BROKER.read_text())
            host, port = telemetry.endpoint(options["address"]), int(options["port"])
            context = telemetry.tls(options["ca"], options["cert"], options["key"])
        else:
            raise ValueError("Choose a broker.")
        client.tls_set_context(context)
        self.target, self.source = target, source
        self.topic, self.key = topic, key
        self.packet, self.model = build, model
        self.values = {}
        self.status = "Connecting…"
        self.until = time.monotonic() + 15
        readings = telemetry.Readings(topic, key, codec, formats=packet.ACCEPT[model])

        # One stock M5 answered G-code on command/reply. The others are kept in case firmware differs.
        extra = [topic.replace("/notice", "/command/reply"), topic.replace("/notice", "/query/reply")]
        required = []
        answers = {name: telemetry.Readings(name, key, codec, formats=packet.ACCEPT[model]) for name in extra}   # status query replies

        def connected(c, userdata, flags, reason, properties):
            rc, mid = c.subscribe(topic)
            if reason.is_failure or rc:
                raise ConnectionError
            required.append(mid)
            for name in extra:
                c.subscribe(name)       # optional: an older local broker setup refuses these

        def subscribed(c, userdata, mid, reasons, properties):
            if mid not in required:
                return
            if not reasons or any(reason.is_failure for reason in reasons):
                raise ConnectionError
            self.status = "Subscribed"
            self.client = c

        def receive(c, userdata, msg):
            if (msg.topic in [topic] + extra and not msg.retain
                    and 81 <= len(msg.payload) <= 65535):
                try:
                    packet, tail = codec.MqttMsg.parse(msg.payload, key=key)
                    content = json.loads(packet.data)
                    self.hear(content if isinstance(content, list) else [content])
                except Exception:
                    pass                # never print packet bytes
            changes = answers[msg.topic].accept(msg) if msg.topic in answers else readings.accept(msg)
            if changes:
                with self.lock:
                    for name, value in changes.items():
                        self.values[name] = time.monotonic(), value
                if self.watcher:
                    try:
                        self.watcher.observe(changes)
                    except Exception:
                        pass            # history must never break the monitor

        def run():
            try:
                client.connect(host, port)
                while time.monotonic() < self.until:
                    if client.loop(0.3):
                        raise ConnectionError
                self.status = "Disconnected"
            except Exception:
                self.status = "MQTT unavailable. Check network and profile."
            finally:
                with self.lock:
                    self.client = None
                    self.values.clear()
                client.disconnect()

        client.on_connect, client.on_subscribe, client.on_message = connected, subscribed, receive
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def hear(self, events):
        """Keep G-code reply text from decoded printer messages."""
        found = [event["resData"] for event in events
                 if isinstance(event, dict) and event.get("commandType") == 1043
                 and isinstance(event.get("resData"), str)]
        if found:
            with self.heard:
                self.replies.extend(found[:16])
                del self.replies[:-64]
                self.heard.notify_all()
        for event in events:
            if not isinstance(event, dict):
                continue
            if event.get("commandType") == 1009 and isinstance(event.get("fileLists"), list):
                with self.heard:
                    self.listed = (self.listed[0] + 1, event["fileLists"][:500])
                    self.heard.notify_all()
            elif event.get("commandType") == 1044 and isinstance(event.get("filePath"), str):
                with self.heard:
                    self.picked = (self.picked[0] + 1, event["filePath"][:1024])
                    self.heard.notify_all()

    def post(self, target, content):
        """Publish one command to the printer, once."""
        with self.lock:
            active = self.thread and self.thread.is_alive() and self.until > time.monotonic()
            if self.target != target or not active or not self.client:
                raise ValueError("Start the monitor for this M5 first.")
            packet = self.packet(str(uuid.uuid4()), json.dumps(content).encode()).pack(key=self.key)
            topic = self.topic.replace("/phone/", "/device/").replace("/notice", "/command")
            if self.client.publish(topic, packet, qos=0, retain=False).rc:
                raise ValueError("The command could not be sent.")

    patience = 6        # seconds to wait for the printer's file list or file notice

    def files(self, target, value, timeout=None):
        """Ask for the stored file list (MQTT 1009). A read. Sent once. 1 is onboard, 0 is USB."""
        if value not in (0, 1):
            raise ValueError("Unknown storage.")
        with self.heard:
            mark = self.listed[0]
        self.post(target, {"commandType": 1009, "value": value})
        with self.heard:
            if not self.heard.wait_for(lambda: self.listed[0] > mark, timeout or self.patience):
                raise TimeoutError("No file list arrived.")
            return list(self.listed[1])

    def select(self, target, path, timeout=None):
        """Ask the printer to load a stored file (MQTT 1010). Sent once.

        Returns the path the printer names in its 1044 notice, or None when no notice comes.
        """
        if not isinstance(path, str) or not path:
            raise ValueError("No file path.")
        with self.heard:
            mark = self.picked[0]
        self.post(target, {"commandType": 1010, "filePath": path, "type": 0})
        with self.heard:
            self.heard.wait_for(lambda: self.picked[0] > mark, timeout or self.patience)
            return self.picked[1] if self.picked[0] > mark else None

    def begin(self, target, path):
        """Start the stored file just selected (MQTT 1008 value 1). Sent once. No reply."""
        if not isinstance(path, str) or not path:
            raise ValueError("No file path.")
        with self.lock:
            self.values.pop("print_state", None)
        self.post(target, {"commandType": 1008, "value": 1, "printMode": 1, "filePath": path})
        if self.watcher:
            self.watcher.named(path)

    settle = 1.0     # seconds of quiet that end a reply. One M5 sent a single message within 0.2 s

    def gcode(self, target, line, timeout=10, settle=None):
        """Send one G-code line as MQTT 1043 and return the reply text.

        The caller decides whether the line may be sent (tools/transport.py).
        Waits for the first reply, then until the printer has been quiet for
        `settle` seconds. Raises TimeoutError when nothing comes back. Never
        sends twice.
        """
        settle = self.settle if settle is None else settle
        with self.lock:
            active = self.thread and self.thread.is_alive() and self.until > time.monotonic()
            if self.target != target or not active or not self.client:
                raise ValueError("Start the monitor for this M5 first.")
            self.until = time.monotonic() + timeout + settle + 15
            body = json.dumps({"commandType": 1043, "cmdData": line, "cmdLen": len(line)}).encode()
            packet = self.packet(str(uuid.uuid4()), body).pack(key=self.key)
            topic = self.topic.replace("/phone/", "/device/").replace("/notice", "/command")
            with self.heard:
                self.replies.clear()
            if self.client.publish(topic, packet, qos=0, retain=False).rc:
                raise ValueError("Command not sent. Check the monitor.")
        end = time.monotonic() + timeout
        with self.heard:
            while not self.replies:
                if not self.heard.wait(max(0, end - time.monotonic())) and not self.replies:
                    raise TimeoutError
            while self.heard.wait(settle) and time.monotonic() < end + settle:
                pass
            return "".join(self.replies)

    def query(self, target):
        """Ask the printer to report its state (MQTT 1027). A read. Sent once."""
        with self.lock:
            active = self.thread and self.thread.is_alive() and self.until > time.monotonic()
            if self.target != target or not active or not self.client:
                raise ValueError("Start the monitor for this M5 first.")
            body = json.dumps({"commandType": 1027}).encode()
            packet = self.packet(str(uuid.uuid4()), body).pack(key=self.key)
            topic = self.topic.replace("/phone/", "/device/").replace("/notice", "/query")
            self.client.publish(topic, packet, qos=0, retain=False)

    def level(self, target):
        """Start bed levelling (MQTT 1007). Sent once. The printer sends no reply."""
        with self.lock:
            active = self.thread and self.thread.is_alive() and self.until > time.monotonic()
            if self.target != target or not active or not self.client:
                raise ValueError("Start the monitor for this M5 first.")
            body = json.dumps({"commandType": 1007, "value": 0}).encode()
            packet = self.packet(str(uuid.uuid4()), body).pack(key=self.key)
            topic = self.topic.replace("/phone/", "/device/").replace("/notice", "/command")
            if self.client.publish(topic, packet, qos=0, retain=False).rc:
                raise ValueError("The levelling command could not be sent.")

    def current(self):
        now = time.monotonic()
        return {k: v for k, (t, v) in self.values.items() if now - t < 60}

    def job(self):
        """Print state for the failure watcher, kept alive by progress notices.

        The M5 reports its state only when it changes, so a state event is
        older than 60 seconds for most of a print. A progress notice strictly
        between 0 and 100 percent in the last 60 seconds shows a job is still
        running. It keeps the last state event current, or stands in as
        "progress" when the monitor started mid-print and saw no state event.
        """
        now = time.monotonic()
        state = self.values.get("print_state")
        if state and now - state[0] < 60:
            return state[1]
        beat = self.values.get("reported_progress_pct")
        if beat and now - beat[0] < 60 and 0 < beat[1] < 100:
            return state[1] if state and state[1] in ("printing", "paused") else "progress"
        return None

    def request(self, target, action):
        with self.lock:
            if self.target != target:
                raise ValueError("Monitor selection changed.")
            if action == "disconnect":
                self.until = 0
                return {"status": "Disconnected"}
            active = self.thread.is_alive() and self.until > time.monotonic()
            if active:
                self.until = time.monotonic() + 15
            if action == "read":
                return {"active": active, "status": self.status, "source": self.source, "model": self.model,
                        "values": self.current() if active else {},
                        "job": self.job() if active else None}
            if action.startswith("auto-"):
                # Failure watcher only. A pause is recoverable, so running-job
                # evidence is enough. A stop needs a reported printing state.
                action = action[5:]
                state = self.job()
                allowed = {"printing": ("pause", "stop"), "progress": ("pause",)}
            else:
                state = self.current().get("print_state")
                allowed = {"printing": ("pause", "stop"), "paused": ("resume", "stop")}
            if not active or not self.client or action not in allowed.get(state, ()):
                raise ValueError("No recent matching print state. Check the M5.")
            self._control({"pause": 2, "resume": 3, "stop": 4}[action])
            return {"status": "Request sent. Verify the result on the M5."}

    def control(self, target, value, form="nested"):
        """Pause (2), resume (3) or stop (4) a print (MQTT 1008). Sent once. No reply comes."""
        with self.lock:
            active = self.thread and self.thread.is_alive() and self.until > time.monotonic()
            if self.target != target or not active or not self.client:
                raise ValueError("Start the monitor for this M5 first.")
            self._control(value, form)

    def _control(self, value, form="nested"):
        # Value 0 starts the last job again. It is never sent from here.
        if value not in (2, 3, 4) or form not in ("nested", "flat"):
            raise ValueError("Not a print control Unanchored sends.")
        content = {"commandType": 1008, "data": {"value": value}} if form == "nested" \
            else {"commandType": 1008, "value": value}
        packet = self.packet(str(uuid.uuid4()), json.dumps(content).encode()).pack(key=self.key)
        topic = self.topic.replace("/phone/", "/device/").replace("/notice", "/command")
        self.values.pop("print_state", None)
        if self.client.publish(topic, packet, qos=0, retain=False).rc:
            raise ValueError("Command not confirmed. Check the M5.")
        if value == 4 and self.watcher:
            self.watcher.stop_sent()
