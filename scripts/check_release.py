"""Check the staged publication files, optionally also the built archives and installed demo."""
import argparse
import json
import subprocess
import tarfile
import zipfile
from decimal import Decimal
from pathlib import Path, PurePosixPath


# Git blob IDs from the audited public data. Review content before updating these.
PUBLIC_DATA = {
    "ccmonitor/assets/pricing.json": "55523a080abf8ca82b0e6cd173c94cdfb08b3d6b",
    "pricing.json": "cc522c7a9abf4b6b04513598bf0d154a9866ae84",
    "examples/demo/projects/orchard/archive-season.jsonl": "f1408163b69ece8b60b9495ef065d5d6248b6612",
    "examples/demo/projects/orchard/demo.jsonl": "72d049ff89b6d8a720cfe21f97ac7e09dd4795b4",
    "examples/demo/projects/orchard/demo/subagents/agent-weather.jsonl": "1d95a68e1ca181cde28e916d17f7c32ae2848282",
    "examples/demo/projects/orchard/demo/subagents/agent-weather.meta.json": "dfd380a6491877c2edd10f2e896aae941e353552",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def index():
    lines = subprocess.check_output(["git", "ls-files", "--stage", "-z"]).decode().split("\0")
    files = {}
    for line in filter(None, lines):
        attrs, name = line.split("\t", 1)
        mode, blob, stage = attrs.split()
        check(stage == "0", f"Unresolved index entry: {name}")
        check(mode in {"100644", "100755"} or (name == "pricing.json" and mode == "120000"),
              f"Unexpected link or file type: {name}")
        files[name] = blob
    ignored = subprocess.check_output(["git", "ls-files", "-ci", "--exclude-per-directory=.gitignore"])
    check(not ignored, "Ignored paths in the Git index:\n" + ignored.decode())
    for name, blob in PUBLIC_DATA.items():
        check(files.get(name) == blob, f"Review changed or missing public fixture or rate table: {name}")
    return files


def check_archives(dist, files):
    sdist, = dist.glob("*.tar.gz")
    wheel, = dist.glob("*.whl")
    with tarfile.open(sdist) as archive:
        names = set()
        for member in archive:
            path = PurePosixPath(member.name)
            check(path.parts[0] == sdist.name.removesuffix(".tar.gz") and ".." not in path.parts,
                  f"Unexpected source path: {path}")
            if member.isdir():
                continue
            name = "/".join(path.parts[1:])
            metadata = {"PKG-INFO", "setup.cfg"} | {
                "claude_code_monitor.egg-info/" + f for f in
                ("PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt",
                 "requires.txt", "top_level.txt")
            }
            check(member.isfile() and (name in files or name in metadata), f"Unexpected source file: {name}")
            names.add(name)
        # The source archive ships the offline test suite. A helper absent from
        # MANIFEST.in can break that suite while the wheel still works.
        required = (set(PUBLIC_DATA) - {"pricing.json"}) | {
            "LICENSE", "README.md", "CHANGELOG.md", "pyproject.toml", "ci/package.json", "ci/package-lock.json",
        }
        required.update(name for name in files if name.startswith((
            "ccmonitor/", "docs/images/", "scripts/", "tests/", "experiments/classifier-comparison/",
        )))
        check(required <= names, f"Missing from source distribution: {sorted(required - names)}")

    with zipfile.ZipFile(wheel) as archive:
        package = {n for n in files if n.startswith("ccmonitor/")}
        names = set(archive.namelist())
        info, = [n.removesuffix("METADATA") for n in names if n.endswith(".dist-info/METADATA")]
        allowed = package | {info + f for f in (
            "METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD", "licenses/LICENSE")}
        check(not names - allowed, f"Unexpected wheel files: {sorted(names - allowed)}")
        check(package <= names, f"Missing wheel resources: {sorted(package - names)}")
        check(archive.read(info + "licenses/LICENSE") == Path("LICENSE").read_bytes(), "Wheel license differs")
        check("License-Expression: MIT" in archive.read(info + "METADATA").decode().splitlines(),
              "Missing MIT package metadata")


def check_demo(report):
    totals = json.loads((report / "usage.json").read_text())["totals"]
    html = (report / "dashboard.html").read_text(encoding="utf-8")
    snapshot = html.split('<script id="snapshot" type="application/json">', 1)[1].split("</script>", 1)[0]
    tasks = json.loads(snapshot)
    savings = sum(day[0] - max(day[1:]) for t in tasks if t["flag"] for day in t["pricesByDay"].values())
    actual = (len(tasks), totals["calls"], totals["tokens"]["total"], round(totals["usd"]["total"], 2),
              round(Decimal(savings) / 10**9, 2))
    check(actual == (17, 316, 44_232_069, 495.14, Decimal("385.05")), f"Demo totals changed: {actual}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, help="directory containing one source archive and one wheel")
    parser.add_argument("--report", type=Path, help="installed CLI output from the synthetic orchard demo")
    args = parser.parse_args()
    tracked = index()
    if args.dist:
        check_archives(args.dist, tracked)
    if args.report:
        check_demo(args.report)
    print("Publication checks passed.")
