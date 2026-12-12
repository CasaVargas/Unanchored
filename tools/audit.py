"""Measure the local ankerctl API. Never upload, start a job or send G-code."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from pathlib import Path


class ProbeError(Exception):
    pass


class LocalAPI:
    def __init__(self, port):
        self.port = port

    def __call__(self, path):
        # No redirects, DNS hostnames, environment proxies or remote endpoints.
        conn = HTTPConnection("127.0.0.1", self.port, timeout=15)
        method = "POST" if path == "/api/printers/lan-search" else "GET"
        key = os.environ.get("ANKERCTL_API_KEY")
        try:
            conn.request(method, path, headers={"X-Api-Key": key} if key else {})
            res = conn.getresponse()
            if res.status != 200:
                raise ProbeError(f"http_{res.status}")
            body = res.read(8388609)
            if len(body) > 8388608:
                raise ProbeError("oversize")
            if path.startswith("/api/snapshot?"):
                return (res.getheader("Content-Type", "").split(";")[0] == "image/jpeg"
                        and len(body) > 128 and body.startswith(b"\xff\xd8\xff")
                        and body.endswith(b"\xff\xd9"))
            obj = json.loads(body)
            if not isinstance(obj, dict):
                raise ProbeError("invalid_response")
            return obj
        except (HTTPException, OSError, ValueError, RecursionError):
            raise ProbeError("connection_or_decode_error") from None
        finally:
            conn.close()


def temperature(value):
    return type(value) in (float, int) and math.isfinite(value)


def audit(api, index, isolated=False, discover=False, camera=False):
    checks = dict.fromkeys(("server", "target", "discovery", "telemetry", "camera",
                            "file_transfer", "print_start", "controls", "fresh_setup",
                            "restore_without_login"), "untested")
    report = {"time_utc": datetime.now(timezone.utc).isoformat(), "printer_index": index,
              "network": "operator_confirmed_cold_isolation" if isolated else "baseline",
              "cloud_independence": "unproven", "checks": checks}
    query = f"?printer_index={index}"

    def check(name, fn):
        try:
            checks[name] = "observed" if fn() else "not_observed"
        except ProbeError as exc:
            checks[name] = str(exc)
        except (KeyError, TypeError, AttributeError, OverflowError):
            checks[name] = "invalid_response"
        return checks[name] == "observed"

    def target():
        obj = api("/api/printers")
        rows = [p for p in obj["printers"] if p["index"] == index]
        if obj["active_index"] != index or len(rows) != 1 or not rows[0]["supported"]:
            raise ProbeError("check_active_printer")
        if len(obj["printers"]) > 1 and obj.get("locked") is not True:
            raise ProbeError("set_PRINTER_INDEX_and_restart")
        return rows[0]["sn"]

    def discovery():
        obj = api("/api/printers/lan-search")
        active = obj["active_printer"]
        return (active["updated"] is True and bool(active["duid"]) and
                any(row["duid"] == active["duid"] for row in obj["discovered"]))

    def telemetry():
        obj = api("/api/printer" + query)
        return obj["state"]["flags"]["operational"] is True and all(
            temperature(obj["temperature"][tool]["actual"]) for tool in ("tool0", "bed"))

    def snapshot():
        settings = api("/api/settings/camera" + query)["camera"]
        if settings["effective_source"] != "printer":
            raise ProbeError("internal_camera_unavailable")
        return api("/api/snapshot" + query) is True

    if not check("server", lambda: api("/api/version")["api"] == "0.1"):
        return report
    identity = []
    def select():
        identity.append(target())
        return bool(identity[0])

    if not check("target", select):
        return report
    if discover:
        check("discovery", discovery)
    check("telemetry", telemetry)
    if camera:
        check("camera", snapshot)
    if not check("target", lambda: target() == identity[0]):
        for name in ("discovery", "telemetry", "camera"):
            checks[name] = "discarded_target_changed"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4470)
    parser.add_argument("--printer", type=int, required=True, help="Active zero-based index")
    parser.add_argument("--cold-isolated", action="store_true",
                        help="Attest BOTH devices restarted without WAN and remain isolated")
    parser.add_argument("--discover", action="store_true",
                        help="Run ankerctl LAN discovery, which can update saved printer IPs")
    parser.add_argument("--camera", action="store_true", help="Request one internal JPEG")
    args = parser.parse_args()
    if not 0 < args.port <= 65535 or args.printer < 0:
        parser.error("Invalid port or printer index")
    report = audit(LocalAPI(args.port), args.printer, args.cold_isolated,
                   args.discover, args.camera)
    directory = Path(__file__).resolve().parents[1] / "data/reports"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (report["time_utc"].replace(":", "-") + ".json")
    payload = json.dumps(report, indent=2)
    path.write_text(payload + "\n")
    print(payload)
    print("Saved", path)
    return int(any(v not in ("observed", "untested") for v in report["checks"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
