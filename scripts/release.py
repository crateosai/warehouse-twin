"""Verify six candidate files before a human requests a draft release."""

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

if __package__:
    from .verify_release import verify
    from .version import ROOT, metadata, notes, VERSION
else:
    from verify_release import verify
    from version import ROOT, metadata, notes, VERSION

REPO = "crateosai/warehouse-twin"
FILES = ("source", "warehouse-replay", "warehouse-study")


def validate_run(run, sha, workflow):
    if (
        run["head_sha"] != sha
        or run["head_branch"] != "main"
        or run["path"] != ".github/workflows/" + workflow
        or run["repository"]["full_name"] != REPO
        or run["head_repository"]["full_name"] != REPO
        or run["conclusion"] != "success"
        or run["event"] not in ("push", "workflow_dispatch")
        or (workflow == "verify-study.yml" and run["event"] != "workflow_dispatch")
    ):
        raise ValueError("Expected a successful trusted main run for " + workflow + " on " + sha)


def validate_files(folder, sha):
    names = {stem + ext for stem in FILES for ext in (".zip", ".sha256")}
    if {p.name for p in folder.iterdir()} != names or any(
        p.is_symlink() or not p.is_file() for p in folder.iterdir()
    ):
        raise ValueError("Expected exactly three ZIPs and three checksums")
    for stem in FILES:
        archive = folder / (stem + ".zip")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if (folder / (stem + ".sha256")).read_text().split() != [digest, archive.name]:
            raise ValueError("Incorrect checksum for " + stem)
        if stem != "source":
            verify(archive, sha)
    expected = subprocess.check_output(
        ["git", "archive", "--format=zip", "--prefix=warehouse-twin/", sha], cwd=ROOT
    )
    with ZipFile(BytesIO(expected)) as source, ZipFile(folder / "source.zip") as actual:
        if (
            actual.comment != sha.encode()
            or sorted(actual.namelist()) != sorted(source.namelist())
            or any(actual.read(n) != source.read(n) for n in source.namelist())
        ):
            raise ValueError("Source archive does not match the selected Git revision")
        for stem in FILES[1:]:
            with ZipFile(folder / (stem + ".zip")) as bundle:
                for name in source.namelist():
                    if name.startswith("warehouse-twin/app/public/models/") and not name.endswith("/"):
                        if bundle.read("models/" + Path(name).name) != source.read(name):
                            raise ValueError("Model differs from source")
                scenarios = ("amr",) if stem == "warehouse-replay" else ("amr", "cart", "robots", "shuttle")
                for scenario in scenarios:
                    if f"dataset/{scenario}/events.epcis.json.gz" not in bundle.namelist():
                        raise ValueError("Missing scenario " + scenario)


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", "repos/" + REPO + "/" + path]))


def release_pr(prs, tag, sha):
    for pr in prs:
        if (
            pr["merged_at"]
            and pr["merge_commit_sha"] == sha
            and pr["base"]["ref"] == "main"
            and pr["head"]["ref"] == "release/" + tag
            and (pr["head"].get("repo") or {}).get("full_name") == REPO
        ):
            return pr["number"]
    raise ValueError("Expected an internal release PR merged at the selected revision")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("sha")
    parser.add_argument("folder", type=Path)
    parser.add_argument("runs", nargs=3, type=int)
    args = parser.parse_args()
    if (
        not re.fullmatch("v" + VERSION, args.tag)
        or args.tag != "v" + metadata()
        or not re.fullmatch("[0-9a-f]{40}", args.sha)
        or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != args.sha
        or api("commits/main")["sha"] != args.sha
    ):
        parser.error("Expected current main at the requested version")
    if any(r["ref"] == "refs/tags/" + args.tag for r in api("git/matching-refs/tags/" + args.tag)):
        parser.error("Tag already exists")
    print("Release PR", release_pr(api(f"commits/{args.sha}/pulls"), args.tag, args.sha))
    body = notes(ROOT, args.tag[1:])
    args.folder.mkdir()
    for workflow, run_id, prefix in zip(
        ("verify.yml", "verify-study.yml", "publication.yml"),
        args.runs,
        ("warehouse-replay", "warehouse-study", None),
    ):
        validate_run(api(f"actions/runs/{run_id}"), args.sha, workflow)
        if prefix:
            subprocess.run(
                [
                    "gh",
                    "run",
                    "download",
                    str(run_id),
                    "-R",
                    REPO,
                    "-n",
                    prefix + "-" + args.sha,
                    "--dir",
                    str(args.folder),
                ],
                check=True,
            )
    digest = hashlib.sha256((args.folder / "warehouse-study.zip").read_bytes()).hexdigest()
    (args.folder / "warehouse-study.sha256").write_text(digest + "  warehouse-study.zip\n")
    validate_files(args.folder, args.sha)
    (args.folder.parent / "notes.md").write_text(body + "\n")
    print("Verified", args.tag, args.sha)


if __name__ == "__main__":
    main()
