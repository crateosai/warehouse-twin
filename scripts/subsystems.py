"""Read the contributor catalog and verify consumer tests against fresh test reports."""
import argparse
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "docs/subsystems.md"
FIELDS = {"owns", "input", "output", "consumer", "assumptions", "failure", "check"}


def parse(text):
    entries = {}
    for section in re.split(r"^## ", text, flags=re.M)[1:]:
        key, *lines = section.strip().splitlines()
        if not re.fullmatch(r"[a-z][a-z0-9-]+", key) or key in entries:
            raise ValueError(f"Invalid or duplicate subsystem ID: {key}")
        entry = {}
        for line in filter(str.strip, lines):
            match = re.fullmatch(r"- \*\*([A-Za-z]+)\*\* (.+)", line)
            if not match:
                raise ValueError(f"{key}: malformed field {line!r}")
            field, value = match[1].lower(), match[2].strip()
            if field not in FIELDS or field in entry or not value or value.lower() in {"todo", "tbd", "n/a", "none", "-"}:
                raise ValueError(f"{key}: invalid or duplicate {field}")
            entry[field] = value
        if missing := FIELDS - entry.keys():
            raise ValueError(f"{key}: missing {sorted(missing)}")
        if not re.fullmatch(r"`[^`\s]+`(?: `[^`\s]+`)*", entry["owns"]):
            raise ValueError(f"{key}: malformed ownership paths")
        entry["owns"] = entry["owns"].replace("`", "").split()
        entry["check"] = entry["check"].strip("`")
        entries[key] = entry
    if not entries:
        raise ValueError("No subsystem contracts found")
    return entries


def sources():
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    ).decode().split("\0")
    for path in paths:
        if not path or path.startswith(("tests/", "generator/tests/", "verification/", ".github/", "docs/")):
            continue
        if path.startswith(("app/src/", "app/public/models/", "schemas/", "generator/", "gateway/", "scripts/")) or (
            PurePosixPath(path).suffix in {".js", ".ts", ".tsx", ".mjs", ".py", ".jsx", ".rs", ".go", ".sh"}
            and path != "vitest.config.ts"
        ) or path == "app/index.html":
            yield path


def owners(entries, files):
    scopes, checks = {}, {}
    for key, entry in entries.items():
        for scope in entry["owns"]:
            if scope in scopes:
                raise ValueError(f"{scope}: duplicate owners {scopes[scope]} and {key}")
            scopes[scope] = key
        check = entry["check"]
        file, _, title = check.partition("#")
        if not title or not re.fullmatch(r"(?:tests/[\w./-]+\.test\.ts|(?:generator/)?tests/[\w/-]*test_\w+\.py)", file) or ".." in file:
            raise ValueError(f"{key}: invalid consumer check {check}")
        if check in checks:
            raise ValueError(f"{key}: consumer check already claimed by {checks[check]}")
        checks[check] = key
    result, used = {}, set()
    for path in sorted(files):
        scope = path if path in scopes else str(PurePosixPath(path).parent) + "/"
        if scope not in scopes:
            raise ValueError(f"No owner for {path} in docs/subsystems.md")
        used.add(scope)
        result[path] = scopes[scope]
    if stale := scopes.keys() - used:
        raise ValueError(f"Missing or unused ownership paths: {sorted(stale)}")
    return result


def results(js, python):
    for suite in js["testResults"]:
        file = Path(suite["name"]).relative_to(ROOT).as_posix()
        for test in suite["assertionResults"]:
            yield file + "#" + test["title"], test["status"] == "passed"
    for test in python.iter("testcase"):
        name = test.get("name").split("[", 1)[0]
        yield test.get("file", "") + "#" + name, not any(test.find(tag) is not None for tag in ("error", "failure", "skipped"))


def verify(entries, observations):
    outcomes = {}
    for name, passed in observations:
        outcomes.setdefault(name, []).append(passed)
    failures = []
    for key, entry in entries.items():
        name = entry["check"]
        if not outcomes.get(name) or not all(outcomes[name]):
            failures.append(f"{key}: missing, skipped or failed consumer test {name}")
    if failures:
        raise ValueError("\n".join(failures))


def run(entries):
    with tempfile.TemporaryDirectory() as tmp:
        js = Path(tmp) / "vitest.json"
        py = Path(tmp) / "pytest.xml"
        subprocess.run(["node", "node_modules/vitest/vitest.mjs", "run", "--reporter=default",
                        "--reporter=json", f"--outputFile.json={js}"], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "pytest", "generator/tests", "tests",
                        "-q", "-o", "junit_family=legacy", f"--junitxml={py}"], cwd=ROOT, check=True)
        verify(entries, results(json.loads(js.read_text()), ElementTree.parse(py)))
        subprocess.run([sys.executable, "scripts/verify-stock-output.py"], cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("subsystem", nargs="?")
    parser.add_argument("--file", help="Repository-relative source path")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    entries = parse(CATALOG.read_text())
    mapping = owners(entries, sources())
    for key, entry in entries.items():
        if not (ROOT / entry["check"].partition("#")[0]).is_file():
            raise ValueError(f"{key}: missing test file")
    if args.file is not None:
        if args.verify or args.subsystem:
            parser.error("--file selects one subsystem and cannot be combined with a name or --verify")
        if args.file not in mapping:
            parser.error("Unknown source path: " + args.file)
        args.subsystem = mapping[args.file]
    if args.verify:
        if args.json or args.subsystem:
            parser.error("Verification always runs all subsystems")
        run(entries)
        print(f"Verified {len(entries)} subsystem contracts across {len(mapping)} files.")
        return
    if args.subsystem:
        if args.subsystem not in entries:
            parser.error("Unknown subsystem: " + args.subsystem)
        entries = {args.subsystem: entries[args.subsystem]}
    if args.json:
        print(json.dumps({"version": 1, "subsystems": entries}, indent=2))
    else:
        for key, entry in entries.items():
            print(key, entry["output"])
            if args.subsystem:
                for field, value in entry.items():
                    if field != "output":
                        print(" ", field, value)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
