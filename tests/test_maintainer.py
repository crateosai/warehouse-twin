import hashlib
import json
from pathlib import Path
import shutil

import pytest

from scripts.release import validate_run, validate_files, REPO
from scripts.version import bump, metadata, notes, prepare


def test_rejects_untrusted_runs():
    repo = {"full_name": REPO}
    run = dict(
        head_sha="b" * 40,
        head_branch="main",
        repository=repo,
        head_repository=repo,
        path=".github/workflows/verify.yml",
        conclusion="success",
        event="push",
    )
    validate_run(run, "b" * 40, "verify.yml")
    for key, value in [
        ("head_branch", "other"),
        ("head_sha", "a" * 40),
        ("event", "pull_request"),
        ("path", "unknown"),
        ("conclusion", "cancelled"),
        ("head_repository", {"full_name": "fork"}),
    ]:
        with pytest.raises(ValueError):
            validate_run({**run, key: value}, "b" * 40, "verify.yml")


def test_plan_and_prepare(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "docs").mkdir()
    for name in [
        "package.json",
        "package-lock.json",
        "docs/public-inputs.json",
        "CHANGELOG.md",
    ]:
        shutil.copy(root / name, tmp_path / name)
    current = metadata(tmp_path)
    assert notes(tmp_path, current)
    assert [bump("0.1.3", k) for k in ("patch", "minor", "major")] == [
        "0.1.4",
        "0.2.0",
        "1.0.0",
    ]
    target = bump(current, "patch")
    with pytest.raises(ValueError):
        prepare(tmp_path, target, "TODO")
    prepare(tmp_path, target, "Synthetic correction")
    assert metadata(tmp_path) == target
    assert notes(tmp_path, target) == "Synthetic correction"
    inventory = json.loads((tmp_path / "docs/public-inputs.json").read_text())
    for name in ("package.json", "package-lock.json"):
        assert (
            inventory[name][1]
            == hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        )


def test_no_partial_candidate(tmp_path):
    with pytest.raises(ValueError, match="exactly three"):
        validate_files(tmp_path, "a" * 40)


def test_release_requires_exact_merged_release_pr():
    from scripts.release import release_pr

    pr = dict(
        number=12,
        merged_at="2026-01-01",
        merge_commit_sha="b" * 40,
        base={"ref": "main"},
        head={"ref": "release/v0.2.0", "repo": {"full_name": REPO}},
    )
    assert release_pr([pr], "v0.2.0", "b" * 40) == 12
    for wrong in (
        dict(pr, merged_at=None),
        dict(pr, merge_commit_sha="d" * 40),
        dict(pr, head={"ref": "release/v0.2.0", "repo": {"full_name": "fork"}}),
    ):
        with pytest.raises(ValueError):
            release_pr([wrong], "v0.2.0", "b" * 40)
