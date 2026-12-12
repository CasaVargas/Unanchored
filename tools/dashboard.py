"""Serve the read-only dashboard on loopback using one authorized local MQTT reader."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
import webbrowser

if __package__:
    from . import local, telemetry
else:
    import local
    import telemetry

TTL = 60
WINDOW = 3600
TEMPS = ("nozzle_c", "bed_c")


class Monitor:
    def __init__(self, index, clock=time.monotonic):
        self.index = index
        self.clock = clock
        self.lock = threading.Lock()
        self.status = "connecting"
        self.latest = {}
        self.history = {k: deque(maxlen=WINDOW + 1) for k in TEMPS}

    def connection(self, state):
        with self.lock:
            self.status = state
            self.latest.clear()
            for series in self.history.values():
                series.clear()

    def record(self, changes):
        with self.lock:
            if self.status != "subscribed":
                return
            now = self.clock()
            for name, value in changes.items():
                if name not in (*TEMPS, "layer", "reported_progress_pct"):
                    continue
                self.latest[name] = (now, value)
                if name in TEMPS:
                    series = self.history[name]
                    if series and int(series[-1][0]) == int(now):
                        series.pop()
                    series.append((now, value))

    def snapshot(self):
        with self.lock:
            now = self.clock()
            history = {}
            for name, series in self.history.items():
                while series and now - series[0][0] > WINDOW:
                    series.popleft()
                history[name] = [[int(now - t), v] for t, v in series]
            return {
                "printer": self.index, "broker": self.status, "ttl": TTL,
                "age": {k: int(now - t) for k, (t, _) in self.latest.items()},
                "observed": {k: v for k, (t, v) in self.latest.items() if now - t < TTL},
                "history": history, "machine_state": "unknown", "print_start": "disabled",
            }


def listen(monitor, stop, readings, address, port, context):
    while not stop.is_set():
        try:
            telemetry.observe(readings, address, port, context, 10,
                              lambda: monitor.connection("subscribed"),
                              stop=stop, on_values=monitor.record)
        except (OSError, ValueError, RuntimeError):
            monitor.connection("disconnected")
            stop.wait(5)
        except Exception:
            monitor.connection("error")
            return


def server(monitor, port):
    page = (local.ROOT / "Liberator.html").read_text().replace(
        "default-src 'none';", "default-src 'none'; connect-src 'self';"
    ).replace('<html lang="en"', '<html data-monitor="true" lang="en"').encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            host = f"127.0.0.1:{self.server.server_port}"
            if (self.headers.get("Host") != host or
                    self.headers.get("Origin", f"http://{host}") != f"http://{host}"):
                return self.send_error(403)
            if self.path == "/":
                payload, mime = page, "text/html"
            elif self.path == "/api/monitor" and self.headers.get("X-Liberator") == "1":
                payload = json.dumps(monitor.snapshot(), allow_nan=False).encode()
                mime = "application/json"
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path.home() /
                        "Library/Application Support/ankerctl/default.json")
    parser.add_argument("--printer", type=int, required=True)
    parser.add_argument("--broker", type=telemetry.endpoint, required=True)
    parser.add_argument("--port", type=int, default=8883)
    for name in ("ca", "cert", "key"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--progress-scale", type=int, choices=[100, 10000], default=10000)
    parser.add_argument("--http-port", type=int, default=4471)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 <= args.http_port <= 65535:
        parser.error("Invalid port")
    try:
        import paho.mqtt.client  # Check availability before launching the worker.
        topic, key = telemetry.profile(json.loads(args.config.read_text()), args.printer)
        context = telemetry.tls(args.ca, args.cert, args.key)
        monitor = Monitor(args.printer)
        stop = threading.Event()
        with local.protocol(), server(monitor, args.http_port) as http:
            from libflagship import mqtt
            readings = telemetry.Readings(topic, key, mqtt, args.progress_scale)
            thread = threading.Thread(target=listen, daemon=True,
                                      args=(monitor, stop, readings, args.broker, args.port, context))
            thread.start()
            url = f"http://127.0.0.1:{http.server_port}/"
            print(f"Read-only M5 monitor at {url}  (Ctrl+C to stop)", flush=True)
            try:
                if not args.no_browser:
                    webbrowser.open(url)
                http.serve_forever()
            finally:
                stop.set()
                thread.join(timeout=6)
    except KeyboardInterrupt:
        pass
    except local.LocalError as exc:
        parser.exit(2, f"{exc}\n")
    except Exception as exc:
        parser.exit(2, f"{type(exc).__name__}. Check profile, dependencies, certificates and port.\n")


if __name__ == "__main__":
    sys.exit(main())
