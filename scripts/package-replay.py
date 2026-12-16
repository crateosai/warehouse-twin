#!/usr/bin/env python3
"""Package the warehouse build produced by the current clean source checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from verify_assets import verified_assets


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'app/dist'
DEMO_FILES = {
    'index.html', 'help.json', 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md',
    *(f'dataset/{scenario}{file}' for scenario in ('', 'amr/') for file in (
        'facility.json', 'events.epcis.json.gz', 'handling.json.gz',
    )),
}
STUDY_FILES = {
    f'dataset/{scenario}/{file}' for scenario in ('shuttle', 'cart', 'robots')
    for file in ('facility.json', 'events.epcis.json.gz', 'handling.json.gz')
}
ASSET_PATH = re.compile(r'assets/(?:[\w-]+\.(?:js|css|webp)|events\.epcis-[\w-]+\.js)')
LIVE_BUILDS = {
    'gateway/main.mjs': ROOT / '.local/live-gateway/main.js',
    'gateway/feed.mjs': ROOT / '.local/live-feeder/feed-live.js',
}
LIVE_FILES = {
    'LIVE-QUICKSTART.md': ROOT / 'docs/live-quickstart.md',
    'schemas/facility.schema.json': ROOT / 'schemas/facility.schema.json',
    'schemas/live-v1.schema.json': ROOT / 'schemas/live-v1.schema.json',
    'schemas/fixtures/live-v1.json': ROOT / 'schemas/fixtures/live-v1.json',
}


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def write_file(archive, name, data):
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New ZIP file outside app/dist')
    parser.add_argument('--live', action='store_true', help='Include the built live gateway and synthetic feeder')
    parser.add_argument('--study', action='store_true', help='Include the three generated warehouse study layouts')
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(DIST) or output.exists():
        parser.error('Choose a new ZIP path outside app/dist')
    if git('status', '--porcelain', '--untracked-files=no'):
        parser.error('Build and package from a clean source revision')
    if not DIST.is_dir():
        parser.error('Build the app before packaging it')

    paths = sorted(path for path in DIST.rglob('*') if not path.is_dir() or path.is_symlink())
    files = {path.relative_to(DIST).as_posix(): path for path in paths}
    try:
        expected = DEMO_FILES | verified_assets(DIST)
        if args.study:
            expected |= STUDY_FILES
    except (OSError, ValueError) as error:
        parser.error(str(error))
    unexpected = set(files) - expected
    if (expected - files.keys() or not unexpected or
            any(ASSET_PATH.fullmatch(name) is None for name in unexpected) or
            any(path.is_symlink() or not path.is_file() for path in paths)):
        parser.error('Build must contain the selected synthetic demos, models, dependency notices, and compiled app assets')
    receipts = json.loads((ROOT / '.local/viewer-build.json').read_text())
    if set(receipts) != unexpected | {'index.html', 'help.json', 'THIRD_PARTY_NOTICES.md'}:
        parser.error('Build inventory differs from compiler output')
    for name, digest in receipts.items():
        if hashlib.sha256(files[name].read_bytes()).hexdigest() != digest:
            parser.error('Compiler output changed after the build')
    for name in expected - receipts.keys():
        source = ROOT / name if name in {'LICENSE', 'NOTICE'} else ROOT / 'app/public' / name
        if source.is_symlink() or source.read_bytes() != files[name].read_bytes():
            parser.error('Copied input differs from the source')
    if args.live:
        for bundle in LIVE_BUILDS.values():
            if not bundle.is_file() or bundle.is_symlink() or set(bundle.parent.iterdir()) != {bundle}:
                parser.error(f'Build a standalone {bundle.name} before packaging live monitoring')
        files.update(sorted((LIVE_BUILDS | LIVE_FILES).items()))

    manifest = {
        'format': 1,
        'source': {'repository': 'crateosai/warehouse-twin', 'commit': git('rev-parse', 'HEAD')},
        'files': {},
    }
    revision = manifest['source']['commit']
    resources = sorted({name for guide in json.loads(files['help.json'].read_bytes())['guides']
                        for name in guide['resources']})
    for name in resources:
        if not (ROOT / name).resolve().is_relative_to(ROOT) or not (ROOT / name).is_file():
            parser.error('Help refers to a missing source file')
    instructions = f"""Warehouse Twin | Warehouse replay

Extract the entire ZIP. In the folder containing index.html, run

    python3 -m http.server 8080 --bind 127.0.0.1

Open http://127.0.0.1:8080/ in a WebGL 2 browser. Choose robot picking
or the conventional shift. Press ? for Help. Stop the server with Ctrl+C.
The examples use synthetic data. Keep private warehouse files out of this folder.

Source revision
{revision}

The paths in help.json are relative to the project root in the matching
source.zip. Extract that archive and open warehouse-twin/ to find the guides.
With Git access, check out the revision above in a separate checkout of
{manifest['source']['repository']}. RELEASE.json lists the file hashes.

Guide resources
""" + ''.join(f'  {name}\n' for name in resources)
    with ZipFile(output, 'x') as archive:
        for name, path in files.items():
            data = path.read_bytes()
            manifest['files'][name] = hashlib.sha256(data).hexdigest()
            write_file(archive, name, data)
        start = instructions.encode()
        manifest['files']['START-HERE.txt'] = hashlib.sha256(start).hexdigest()
        write_file(archive, 'START-HERE.txt', start)
        write_file(archive, 'RELEASE.json', (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode())
    print(f'{hashlib.sha256(output.read_bytes()).hexdigest()}  {output.name}')


if __name__ == '__main__':
    main()
