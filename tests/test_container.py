"""Static checks on the server image and the Unraid template. No Docker needed."""
from pathlib import Path
import re
import subprocess
import sys
from unittest import TestCase
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "docker/Dockerfile.server"
IGNORE = ROOT / "docker/Dockerfile.server.dockerignore"
TEMPLATE = ROOT / "unraid/unanchored.xml"
WORKFLOW = ROOT / ".github/workflows/container.yml"
PRIVATE = ("data", "captures", "vendor", ".git")


def instructions():
    """Dockerfile instructions as (KEYWORD, rest), with continuation lines joined."""
    text = re.sub(r"\\\n", " ", DOCKERFILE.read_text())
    found = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            word, _, rest = line.partition(" ")
            found.append((word.upper(), rest.strip()))
    return found


def env():
    values = {}
    for word, rest in instructions():
        if word == "ENV":
            for pair in rest.split():
                key, _, value = pair.partition("=")
                values[key] = value
    return values


def rules():
    return [line.strip() for line in IGNORE.read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")]


def configs():
    return {c.get("Target"): c for c in ET.parse(TEMPLATE).getroot().iter("Config")}


class Image(TestCase):
    def test_base_pinned_by_digest(self):
        froms = [rest for word, rest in instructions() if word == "FROM"]
        self.assertEqual(len(froms), 1)
        self.assertRegex(froms[0], r"^python:3\.12-slim@sha256:[0-9a-f]{64}$")

    def test_runs_non_root_lan(self):
        self.assertIn(("USER", "99:100"), instructions())
        cmd = [rest for word, rest in instructions() if word == "CMD"]
        self.assertEqual(len(cmd), 1)
        self.assertIn('"--lan"', cmd[0])

    def test_env_and_healthcheck(self):
        values = env()
        self.assertEqual(values.get("UNANCHORED_DATA"), "/data")
        self.assertEqual(values.get("UNANCHORED_BUNDLED"), "1")
        health = [rest for word, rest in instructions() if word == "HEALTHCHECK"]
        self.assertEqual(len(health), 1)
        self.assertIn("/health", health[0])
        self.assertIn("UNANCHORED_PORT", health[0])

    def test_never_copies_private_state(self):
        for word, rest in instructions():
            if word in ("COPY", "ADD"):
                parts = [p for p in rest.split() if not p.startswith("--")]
                for source in parts[:-1]:
                    self.assertFalse(source.lstrip("./").startswith(PRIVATE), source)
        found = rules()
        self.assertEqual(found[0], "**")
        for rule in found:
            if rule.startswith("!"):
                self.assertFalse(rule[1:].lstrip("/").startswith(PRIVATE), rule)
        self.assertIn("**/__pycache__", found)

    def test_oci_labels(self):
        labels = " ".join(rest for word, rest in instructions() if word == "LABEL")
        for needed in ('source="https://github.com/CasaVargas/Unanchored"', 'licenses="AGPL-3.0-or-later"',
                       'version="${VERSION}"'):
            self.assertIn("org.opencontainers.image." + needed, labels)
        self.assertIn(("ARG", "VERSION=dev"), instructions())

    def test_verifies_protocol(self):
        runs = [rest for word, rest in instructions() if word == "RUN"]
        self.assertTrue(any("vendor_protocol.py verify --folder bundle/ankerctl" in r for r in runs))

    def test_copies_runtime_files(self):
        sources = set()
        for word, rest in instructions():
            if word == "COPY":
                parts = [p for p in rest.split() if not p.startswith("--")]
                sources.update(parts[:-1])
        for name in ("tools/", "docker/setup_server.py", "docker/setup.html", "docker/signin.html",
                     "Liberator.html", "sources.lock.json", "LICENSE", "bundle/ankerctl", "bundle/notices"):
            self.assertIn(name, sources)
            self.assertIn("!" + name.rstrip("/"), rules())


    def test_app_readable_by_runtime_user(self):
        words = [word for word, _ in instructions()]
        found = instructions()
        chmod = [i for i, (word, rest) in enumerate(found) if word == "RUN" and rest == "chmod -R a+rX /app"]
        self.assertEqual(len(chmod), 1)
        last_copy = max(i for i, word in enumerate(words) if word in ("COPY", "ADD"))
        self.assertGreater(chmod[0], last_copy)
        self.assertLess(chmod[0], words.index("USER"))


CHOWN = "If this folder is new, run chown 99:100 /mnt/user/appdata/unanchored once, then start the container."


class Template(TestCase):
    def test_template_says_how_to_own_appdata(self):
        root = ET.parse(TEMPLATE).getroot()
        self.assertIn(CHOWN, root.findtext("Overview"))
        self.assertIn(CHOWN, configs()["/data"].get("Description"))

    def test_template_parses(self):
        root = ET.parse(TEMPLATE).getroot()
        self.assertEqual(root.tag, "Container")
        self.assertEqual(root.findtext("Network"), "host")
        self.assertEqual(root.findtext("Repository"), "ghcr.io/casavargas/unanchored:latest")
        found = configs()
        for target in ("UNANCHORED_PORT", "/data", "UNANCHORED_HOSTS", "UNANCHORED_TOKEN"):
            self.assertIn(target, found)
        self.assertEqual(found["UNANCHORED_TOKEN"].get("Mask"), "true")
        self.assertEqual(found["UNANCHORED_HOSTS"].get("Required"), "true")
        self.assertEqual(found["/data"].get("Default"), "/mnt/user/appdata/unanchored")
        extra = root.findtext("ExtraParams")
        self.assertIn("--read-only", extra)
        self.assertIn("--cap-drop=ALL", extra)

    def test_template_port_matches(self):
        self.assertEqual(configs()["UNANCHORED_PORT"].get("Default"), env()["UNANCHORED_PORT"])
        self.assertIn(f"[PORT:{env()['UNANCHORED_PORT']}]", ET.parse(TEMPLATE).getroot().findtext("WebUI"))


def jobs():
    """Workflow jobs as {name: text}, split on two-space job keys under jobs:."""
    text = WORKFLOW.read_text().split("\njobs:\n", 1)[1]
    found, name = {}, None
    for line in text.splitlines():
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if match:
            name = match.group(1)
            found[name] = ""
        elif name:
            found[name] += line + "\n"
    return found


class Workflow(TestCase):
    def test_workflow_pins_actions(self):
        uses = [line.strip() for line in WORKFLOW.read_text().splitlines()
                if re.match(r"^\s*(-\s+)?uses:", line)]
        self.assertTrue(uses)
        for line in uses:
            line = re.sub(r"^-\s+", "", line)
            self.assertRegex(line, r"^uses: \S+@[0-9a-f]{40}(\s+#.*)?$")
            self.assertRegex(line, r"#\s*v\d")

    def test_workflow_publish_only_on_tags(self):
        text = WORKFLOW.read_text()
        self.assertRegex(text, r"(?m)^permissions:\n  contents: read\n")
        found = jobs()
        login = sorted(name for name, body in found.items() if "ghcr.io" in body and "login-action" in body)
        self.assertEqual(login, ["manifest", "publish"])      # per-arch push, then the multi-arch join
        self.assertRegex(found["publish"], r"(?m)^    needs: \[version, build\]$")
        self.assertRegex(found["manifest"], r"(?m)^    needs: \[version, publish\]$")
        for name in login:
            body = found[name]
            self.assertRegex(body, r"(?m)^    if: .*refs/tags/v")
            self.assertIn("packages: write", body)
            self.assertIn("ghcr.io/casavargas/unanchored", body)
        for name, other in found.items():
            if name not in login:
                self.assertNotIn("packages: write", other)
                self.assertNotIn("docker push", other)
                self.assertNotRegex(other, r"(?m)^\s+push: true")

    def test_workflow_triggers(self):
        text = WORKFLOW.read_text()
        self.assertNotIn("pull_request_target", text)       # would run PR code with repo secrets
        on = text.split("\npermissions:", 1)[0]
        for path in ("tools/**", "tests/**", "docker/**", "sources.lock.json", "LICENSE",
                     ".github/workflows/container.yml"):
            self.assertIn(f'- "{path}"', on)

    def test_workflow_smoke_checks(self):
        text = WORKFLOW.read_text()
        for needed in ("/health", "access-token", "--read-only", "--tmpfs /tmp", "--cap-drop=ALL",
                       "--security-opt=no-new-privileges", "UNANCHORED_HOSTS=localhost",
                       "file: docker/Dockerfile.server", "::add-mask::",
                       "X-Liberator: signin", "Origin: http://localhost:4472", '"protocol"',
                       "hashFiles('sources.lock.json')", "preserve.py verify data/ci-snapshot",
                       "vendor_protocol.py verify --folder bundle/ankerctl"):
            self.assertIn(needed, text)

    def test_workflow_builds_each_arch_natively(self):
        text = WORKFLOW.read_text()
        self.assertNotIn("setup-qemu-action", text)          # its binfmt image comes from Docker Hub
        for needed in ("runner: ubuntu-24.04\n", "runner: ubuntu-24.04-arm", "platforms: linux/${{ matrix.arch }}",
                       "Check the image architecture",
                       '"$IMAGE:$VERSION-amd64" "$IMAGE:$VERSION-arm64"'):
            self.assertIn(needed, text)

    def test_workflow_publishes_the_tested_image(self):
        found = jobs()
        self.assertLess(found["build"].index("Smoke test passed."), found["build"].index("docker save"))
        self.assertIn("docker load", found["publish"])
        self.assertNotIn("build-push-action", found["publish"])

    def test_workflow_latest_only_when_stable(self):
        text = WORKFLOW.read_text()
        self.assertIn('python3 docker/release_tag.py "$GITHUB_REF_NAME"', jobs()["version"])
        self.assertRegex(jobs()["build"], r"(?m)^    needs: version$")      # a bad tag stops everything
        moves = [line.strip() for line in text.splitlines() if '"$IMAGE:latest"' in line]
        self.assertEqual(moves, ['if [ "$LATEST" = true ]; then tags+=(-t "$IMAGE:latest"); fi'])

    def test_workflow_checks_bundled_tools(self):
        for needed in ("docker exec unanchored-ci mosquitto -h", "docker exec unanchored-ci ffmpeg -version"):
            self.assertIn(needed, jobs()["build"])


class ReleaseTag(TestCase):
    def run_tag(self, tag):
        return subprocess.run([sys.executable, str(ROOT / "docker/release_tag.py"), tag],
                              capture_output=True, text=True)

    def test_stable(self):
        for tag in ("v0.1.0", "v1.2.3", "v10.20.30"):
            done = self.run_tag(tag)
            self.assertEqual((done.returncode, done.stdout), (0, f"version={tag[1:]}\nlatest=true\n"))

    def test_prerelease_never_latest(self):
        for tag in ("v0.1.0-rc", "v0.1.0-rc.1", "v1.0.0-alpha-2.x", "v1.0.0-0a"):
            done = self.run_tag(tag)
            self.assertEqual((done.returncode, done.stdout), (0, f"version={tag[1:]}\nlatest=false\n"))

    def test_refused(self):
        for tag in ("v1", "v1.2", "1.2.3", "v01.2.3", "v1.2.3.4", "v1.2.3-", "v1.2.3-rc..1", "v1.2.3-01",
                    "v1.2.3+build", "v1.2.3\n", "vnext", "v1.2.3 x", ""):
            done = self.run_tag(tag)
            self.assertEqual((done.returncode, done.stdout), (1, ""), tag)
            self.assertIn("::error::", done.stderr)


class Docs(TestCase):
    """Safety claims about LAN mode match the code."""
    FILES = (ROOT / "docs/unraid.md", ROOT / "docs/safety.md", ROOT / "tools/serve.py")

    def text(self, path):
        return " ".join(path.read_text().split()).lower()

    def test_no_overclaims(self):
        for path in self.FILES:
            text = self.text(path)
            self.assertFalse("never contacts vendor servers" in text, path.name)
            for claim in ("every route except `/health`", "every route but /health",
                          "every page and every route except"):
                self.assertFalse(claim in text, f"{path.name}: {claim}")

    def test_open_routes_named(self):
        from tools import slicer
        for path in (ROOT / "docs/safety.md", ROOT / "docs/unraid.md"):
            text = path.read_text()
            for method, route in sorted(slicer.OPEN):
                self.assertTrue(re.search(rf"`({method} )?{re.escape(route)}`", text), f"{path.name}: {method} {route}")
