# Recovery snapshot

Use Python 3.10+ and Git from the repository root. The lock lists exact source
revisions and SHA-256 values for selected releases. Keep this checkout and the
snapshot on separate offline media. No vendor login or printer configuration is
part of the snapshot.

## Acquire once, online

    python3 tools/preserve.py fetch

This uses public GitHub HTTPS, keeps Git history and tags advertised at capture
time, and pins each chosen commit in the bundle. Owners are part of the path so
forks never collide. A rerun resumes incomplete downloads and verifies a sealed
snapshot without updating it. For a new capture, review the lock changes and
use a new directory, for example `python3 tools/preserve.py fetch data/next`.
If a file is corrupt, retain that copy and use a new directory or restore from a
known good backup. Never regenerate checksums to silence a failure.

## Extras snapshot

`extras.lock.json` pins the M5C Marlin source, eufyMake's PrusaSlicer vendor
profiles and the AnkerMake Studio source (about 170 MB). It is sealed
separately, so existing snapshots of `sources.lock.json` still verify.

It also has a path-limited export of OrcaSlicer's `resources/profiles/Anker`
folder and license at a pinned commit. The full Orca history is too large to
bundle. Fetch makes a partial clone, writes `git archive` output for those
paths to `exports/` and checks it against the pinned SHA-256. Verify checks that
hash and that every listed path is in the archive. A very different Git version
could produce different archive bytes. Fetch then refuses the file rather than
updating the hash.

    python3 tools/preserve.py fetch --lock extras.lock.json
    python3 tools/preserve.py verify --lock extras.lock.json

The default directory is `data/extras`. Give a directory before `--lock` to use
another one.

## Slicer snapshot

`slicers.lock.json` pins OrcaSlicer 2.5.3 itself, so the slicer that carries the
M5 and M5C profiles survives even if its downloads move. It holds the macOS
universal disk image (about 365 MB), the Linux x86-64 AppImage built for Ubuntu
24.04 (about 200 MB) and a path-limited export of the Anker profiles and
license at the release commit `40c0512`, which is what those installers ship.
It is a third lock with its own directory, `data/slicers`, so existing main and
extras snapshots still verify.

    python3 tools/preserve.py fetch --lock slicers.lock.json
    python3 tools/preserve.py verify --lock slicers.lock.json

Upstream publishes no checksums. The pinned SHA-256 values are of the files as
downloaded from the GitHub release on 2026-12-13, so they prove the copy has
not changed since capture, not who built it. No Windows installer is pinned.
The project moved from `SoftFever/OrcaSlicer` to `OrcaSlicer/OrcaSlicer`. The
old name still redirects, and the extras lock keeps it so its sealed snapshots
stay valid. The profile export in the extras lock is from a newer development
commit. It differs from the 2.5.3 export only in the vendor version number and
the three machine `model_id` values.

To install offline on a Mac, open
`data/slicers/releases/OrcaSlicer/OrcaSlicer/v2.5.3/OrcaSlicer_Mac_universal_V2.5.3.dmg`
and drag OrcaSlicer to Applications. On Linux, mark the AppImage executable and
run it. To read the profiles without installing, extract
`data/slicers/exports/OrcaSlicer/OrcaSlicer@40c05129f566f3aef354ef4f9a6b3761fc678365.tar`.

## Vendored copy for apps

    python3 tools/vendor_protocol.py build [--snapshot data/snapshot] [--out bundle/ankerctl]

Apps cannot rely on Git at run time. This command verifies a sealed snapshot,
then writes the pinned ankerctl protocol files to a plain folder with a
`MANIFEST.sha256` file. The manifest lists the commit and a SHA-256 for every
file. It refuses to write into a folder that exists. The folder is never
committed.

At run time, `UNANCHORED_PROTOCOL` or `bundle/ankerctl` is used if it exists.
It is checked against `sources.lock.json` first. A changed, missing or extra
file stops the load, as do bytecode and links. The manifest vouches for itself,
so this finds accidental changes. It does not stop deliberate substitution by
someone who can write to the folder. There is no fallback to Git or the network. If the folder
is absent, the snapshot bundle is used as before. Tested with local fixtures
only, not with a real snapshot build.

## Verify or restore without a network

Extract the recovery ZIP into data/ so data/snapshot/SHA256SUMS exists. Run

    python3 tools/preserve.py verify

An alternate directory can follow verify. The verifier clones each bundle into
an empty mirror using only local files, runs git fsck, checks the pinned commit,
and compares release hashes and the snapshot manifest. SHA256SUMS detects
accidental changes. Keep a trusted copy separately to detect substitution.

To recover the reference Python source including its submodule, use an empty
destination and the following commands from the project root.

    archive="$PWD/data/snapshot/repos"
    git clone "$archive/Django1982/ankermake-m5-protocol.bundle" data/reference
    git -C data/reference checkout --detach cc800e28e151cde71f13fd66c5be525b52310fa0
    git -C data/reference -c protocol.file.allow=always \
      -c submodule.transwarp.url="$archive/chrivers/transwarp.bundle" \
      submodule update --init transwarp

## Coverage

The snapshot includes both Python forks, the Go remake, ankerctl-ng, research,
hardware documentation, Marlin source, Cura and PrusaSlicer profiles, and
transwarp. It includes selected releases for Apple Silicon, some Linux ARM64
builds, firmware archives and profiles. The Go RC is for comparison only.
Retain the original licenses. No flashing is needed.

This is a source and release archive. It does not preserve GitHub issues,
external links, Git LFS object storage, every platform binary, Python package
indexes, FFmpeg, or a complete firmware build environment. The bundled macOS
Python executable includes its own runtime. Launching that build and validating
its camera dependencies still require a Mac. The vendor Marlin tree alone
cannot replace the complete printer software.
