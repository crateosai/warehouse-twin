"""Public CI accepts reviewed synthetic inputs and a narrow set of diagnostics."""
import argparse
import json
from pathlib import Path
import struct
import zlib

WORKFLOWS = {'evidence', 'governance', 'publication', 'release', 'verify', 'verify-study'}
ASPECTS = {'layout', 'motion', 'timestamps', 'inventory', 'orders', 'resources'}
FIXTURE_ROOTS = ('app/src/examples/', 'generator/fixtures/', 'schemas/fixtures/',
                 'verification/fixtures/', 'verification/baselines/')
SHOTS = {
    'warehouse': (
        'demo-frames/yard.png', 'demo-frames/overview.png',
        'demo-frames/density.png', 'demo-frames/traffic.png',
        'twin-browser/robot-zone.png', 'twin-browser/shipping.png',
        'library-browser/examples-light.png', 'library-browser/examples-dark.png',
        'pallet-wrapper.png',
    ),
    'live': ('twin-live-browser/live-operator.png', 'twin-live-browser/stale-operator.png'),
    'study': ('study-browser/shuttle-warehouse.png', 'study-browser/cart-warehouse.png',
              'study-browser/robot-warehouse.png', 'study-browser/carry.png'),
}


def require_synthetic(meta):
    grounding = meta.get('grounding') if isinstance(meta, dict) else None
    if (not isinstance(grounding, dict) or not ASPECTS.issubset(grounding)
            or any(value != 'synthetic' for value in grounding.values())):
        raise ValueError('Public demo requires synthetic grounding for every aspect')


def check_fixture(name, data):
    if name.endswith('/facility.json'):
        require_synthetic(json.loads(data).get('meta'))
    elif name.endswith('/meta.json'):
        require_synthetic(json.loads(data))
    elif name.endswith('/annex-mapping.json') and json.loads(data).get('synthetic') is not True:
        raise ValueError('Public handoff must declare synthetic inputs')


def check_workflow(name, data):
    if name not in {f'.github/workflows/{key}.yml' for key in WORKFLOWS}:
        raise ValueError('Unreviewed public workflow')
    text = data.decode()
    if 'python3 scripts/publication.py' not in text:
        raise ValueError('Missing public input preflight')
    diagnostics = {
        'warehouse-browser-evidence': 'warehouse',
        'warehouse-live-evidence': 'live',
        'shuttle-study-browser-evidence': 'study',
    }
    packages = {'warehouse-replay', 'warehouse-study', 'warehouse-live', 'candidate'}
    for step in text.split('uses: actions/upload-artifact@')[1:]:
        lines = step.split('\n      - ', 1)[0].splitlines()
        names = [line.strip()[6:] for line in lines if line.strip().startswith('name: ')]
        if len(names) != 1:
            raise ValueError('Expected a single artifact name')
        artifact = names[0]
        if artifact in {stem + '-${{ github.sha }}' for stem in packages}:
            continue
        group = diagnostics.get(artifact)
        if not group or lines[1:] != [
            '        with:',
            '          name: ' + artifact,
            '          path: ${{ runner.temp }}/public-' + group + '/*.png',
            '          if-no-files-found: error',
            '          retention-days: 7',
        ]:
            raise ValueError('Diagnostics require a reviewed staging directory and seven days')


def screen_png(data):
    """Keep only rendering chunks. Exclude metadata, attached text and trailing bytes."""
    signature = b'\x89PNG\r\n\x1a\n'
    if not data.startswith(signature):
        raise ValueError('Expected screenshot PNG')
    out = bytearray(signature)
    offset = len(signature)
    chunks = []
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from('>I4s', data, offset)
        end = offset + 12 + size
        if end > len(data) or zlib.crc32(data[offset+4:end-4]) != int.from_bytes(data[end-4:end], 'big'):
            raise ValueError('Invalid screenshot chunk')
        if kind in (b'IHDR', b'PLTE', b'IDAT', b'IEND', b'tRNS'):
            chunks.append(kind)
            out.extend(data[offset:end])
        offset = end
        if kind == b'IEND':
            break
    if (offset != len(data) or chunks[:1] != [b'IHDR'] or b'IDAT' not in chunks
            or chunks[-1:] != [b'IEND'] or size != 0):
        raise ValueError('Incomplete or appended screenshot')
    return out


def stage(root, group):
    root = root.resolve(strict=True)
    destination = root / ('public-' + group)
    destination.mkdir(mode=0o700)
    for name in SHOTS[group]:
        path = root / name
        if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError('Unsafe screenshot input')
        (destination / path.name).write_bytes(screen_png(path.read_bytes()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', choices=SHOTS)
    parser.add_argument('paths', nargs='+', type=Path)
    args = parser.parse_args()
    if args.stage:
        if len(args.paths) != 1:
            parser.error('Supply one runner directory')
        stage(args.paths[0], args.stage)
    else:
        for path in args.paths:
            require_synthetic(json.loads(path.read_bytes()).get('meta'))
