"""Verify packaged bytes independently of the build directory."""
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

if __package__:
    from .publication import scan
    from .public_ci import require_synthetic
else:
    from publication import scan
    from public_ci import require_synthetic
from zipfile import ZipFile


def verify(path, revision):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or "RELEASE.json" not in names:
            raise ValueError("Missing release manifest or duplicate member")
        if archive.comment or any(
            info.comment or info.extra or stat.S_ISLNK(info.external_attr >> 16)
            or info.filename.startswith("/") or "\\" in info.filename
            or any(part in {"", ".", ".."} or ":" in part for part in info.filename.split("/"))
            for info in archive.infolist()
        ):
            raise ValueError("Unsafe archive member or metadata")
        scan("RELEASE.json", archive.read("RELEASE.json"))
        manifest = json.loads(archive.read("RELEASE.json"))
        if manifest["format"] != 1 or manifest["source"]["commit"] != revision:
            raise ValueError("Unexpected release format or revision")
        files = manifest["files"]
        if "index.html" not in files or set(names) - {"RELEASE.json"} != set(files):
            raise ValueError("Archive members differ from the manifest")
        for name, digest in files.items():
            data = archive.read(name)
            scan(name, data)
            if name.startswith('dataset/') and name.endswith('/facility.json'):
                require_synthetic(json.loads(data).get('meta'))
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Digest mismatch for {name}")


def verify_build(path, revision, *options):
    verify(path, revision)
    with tempfile.TemporaryDirectory() as temp:
        expected = Path(temp) / "expected.zip"
        subprocess.run([sys.executable, str(Path(__file__).with_name("package-replay.py")),
                        str(expected), *options], check=True, stdout=subprocess.DEVNULL)
        if expected.read_bytes() != Path(path).read_bytes():
            raise ValueError("Archive differs from the selected build")


if __name__ == "__main__":
    verify_build(*sys.argv[1:])
