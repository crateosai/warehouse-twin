"""Plan a release locally. Only --write changes the release branch."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def bump(current, kind):
    if not re.fullmatch(VERSION, current):
        raise ValueError("Expected a stable numeric version")
    parts = list(map(int, current.split(".")))
    i = ["major", "minor", "patch"].index(kind)
    return ".".join(map(str, parts[:i] + [parts[i] + 1] + [0] * (2 - i)))


def metadata(root=ROOT):
    package, lock = [json.loads((root / file).read_text()) for file in ("package.json", "package-lock.json")]
    version = package["version"]
    if (
        not re.fullmatch(VERSION, version)
        or version != lock["version"]
        or version != lock["packages"][""]["version"]
    ):
        raise ValueError("Package and lock versions must agree")
    return version


def notes(root, version):
    text = (root / "CHANGELOG.md").read_text()
    headings = re.findall(r"^## (.+)$", text, re.M)
    if not headings or headings[0] != "v" + version or len(set(headings)) != len(headings):
        raise ValueError("Missing, duplicate or out-of-order changelog entry")
    body = re.split(r"^## .+$", text, flags=re.M)[1].strip()
    if not body or re.search(r"\b(TODO|TBD|FIXME)\b", body, re.I):
        raise ValueError("Write the release notes before review")
    return body


def prepare(root, target, body):
    metadata(root)
    updates = {}
    for name in ("package.json", "package-lock.json"):
        data = json.loads((root / name).read_text())
        data["version"] = target
        if name == "package-lock.json":
            data["packages"][""]["version"] = target
        updates[name] = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    inventory = json.loads((root / "docs/public-inputs.json").read_text())
    for name, value in updates.items():
        inventory[name][1] = hashlib.sha256(value.encode()).hexdigest()
    updates["docs/public-inputs.json"] = json.dumps(inventory, indent=2) + "\n"
    log = (root / "CHANGELOG.md").read_text()
    if (
        not body.strip()
        or re.search(r"^## |\b(TODO|TBD|FIXME)\b", body, re.M | re.I)
        or "## v" + target + "\n" in log
    ):
        raise ValueError("Supply reviewed notes for one new version")
    updates["CHANGELOG.md"] = log.replace("\n## ", f"\n## v{target}\n\n{body.strip()}\n\n## ", 1)
    for name, value in updates.items():
        (root / name).write_text(value)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["patch", "minor", "major"])
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    current = metadata()
    target = bump(current, args.kind)
    tag = "v" + current
    commits = git("log", "--first-parent", "--format=%h %s", tag + "..HEAD").splitlines()
    result = dict(
        schema=1,
        previous=tag,
        proposed="v" + target,
        head=git("rev-parse", "HEAD"),
        changes=commits,
        written=False,
    )
    if args.write:
        if (
            not args.notes
            or args.notes.resolve().is_relative_to(ROOT)
            or not commits
            or git("status", "--porcelain")
            or git("branch", "--show-current") != "release/v" + target
        ):
            parser.error(
                "Use a clean release/v" + target + " branch with new work and --notes FILE outside Git"
            )
        if git("rev-parse", "origin/main") != result["head"] or git("tag", "--list", "v" + target):
            parser.error("Start from current origin/main with an unused version")
        subprocess.run(["git", "merge-base", "--is-ancestor", tag, "HEAD"], cwd=ROOT, check=True)
        prepare(ROOT, target, args.notes.read_text())
        result["written"] = True
    if args.json:
        print(json.dumps(result))
    else:
        print(tag, "→", "v" + target, "·", "local changes written" if args.write else "preview only")
        for title in commits:
            print("".join(c for c in title if c.isprintable()))
        if not commits:
            print("No changes since the last tag. No release needed.")


if __name__ == "__main__":
    main()
