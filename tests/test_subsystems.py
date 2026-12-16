import hashlib
import json
import subprocess
import sys
from zipfile import ZipFile

import pytest

from scripts import subsystems
from scripts.verify_release import verify as verify_release


CHECK = "tests/sample.test.ts#reads output"
ENTRY = {"owns": ["app/src/sample/"], "check": CHECK}


def test_missing_or_skipped_consumer_fails():
    entries = {"sample": ENTRY}
    subsystems.verify(entries, [(CHECK, True)])
    for observations in ([], [(CHECK, False)], [(CHECK, True), (CHECK, False)], [(CHECK + " renamed", True)]):
        with pytest.raises(ValueError, match="sample"):
            subsystems.verify(entries, observations)


def test_ownership_only_covers_declared_paths():
    files = ["app/src/sample/entry.ts"]
    entries = {"sample": ENTRY}
    assert subsystems.owners(entries, files) == {files[0]: "sample"}
    with pytest.raises(ValueError, match="No owner"):
        subsystems.owners(entries, files + ["app/src/sample/nested/file.ts"])
    with pytest.raises(ValueError, match="duplicate owners"):
        subsystems.owners({**entries, "other": ENTRY}, files)
    with pytest.raises(ValueError, match="unused"):
        subsystems.owners(entries, [])


def test_contract_requires_each_field_and_unique_ids():
    source = subsystems.CATALOG.read_text()
    first = next(iter(subsystems.parse(source)))
    for field in subsystems.FIELDS:
        line = next(line for line in source.splitlines() if line.startswith(f"- **{field.title()}** "))
        with pytest.raises(ValueError, match="missing"):
            subsystems.parse(source.replace(line, "", 1))
    with pytest.raises(ValueError, match="duplicate"):
        subsystems.parse(source + f"\n## {first}\n")


def test_release_consumer_checks_files_and_revision(tmp_path):
    path = tmp_path / "viewer.zip"
    manifest = {
        "format": 1,
        "source": {"commit": "fixture"},
        "files": {"index.html": hashlib.sha256(b"viewer").hexdigest()},
    }

    def package(files):
        with ZipFile(path, "w") as archive:
            archive.writestr("RELEASE.json", json.dumps(manifest))
            for name, data in files:
                archive.writestr(name, data)

    valid = ("index.html", "viewer")
    package([valid])
    verify_release(path, "fixture")
    with pytest.raises(ValueError, match="revision"):
        verify_release(path, "other")
    for files in ([], [valid, ("extra", "unlisted")], [("index.html", "changed")]):
        package(files)
        with pytest.raises(ValueError):
            verify_release(path, "fixture")
    with pytest.warns(UserWarning, match="Duplicate"):
        package([valid, valid])
    with pytest.raises(ValueError, match="duplicate"):
        verify_release(path, "fixture")


def test_agent_can_find_contract_by_file():
    def query(*args):
        return subprocess.run([sys.executable, "scripts/subsystems.py", "--json", *args],
                              cwd=subsystems.ROOT, capture_output=True, text=True)

    result = query("--file", "app/src/contracts/stock.ts")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == json.loads(query("stock").stdout) == {
        "version": 1, "subsystems": {"stock": subsystems.parse(subsystems.CATALOG.read_text())["stock"]}
    }
    missing = query("--file", "unknown")
    assert missing.returncode != 0 and not missing.stdout
