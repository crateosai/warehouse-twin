"""Verify the Blender asset library and print its release file paths."""

import argparse
import json
from pathlib import Path
import re
import struct


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / 'app/public'
LIBRARY = Path('models/library.json')
MODEL_ID = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')


def verify_glb(path):
    if path.is_symlink():
        raise ValueError(f'{path.name}: use a regular GLB file')
    data = path.read_bytes()
    if len(data) < 20:
        raise ValueError(f'{path.name}: incomplete GLB')
    magic, version, length, json_length, tag = struct.unpack_from('<4sIII4s', data)
    if magic != b'glTF' or version != 2 or length != len(data) or tag != b'JSON' or json_length > len(data) - 20:
        raise ValueError(f'{path.name}: invalid GLB 2.0 header')
    contents = json.loads(data[20:20 + json_length])
    if not contents.get('meshes'):
        raise ValueError(f'{path.name}: no mesh geometry')
    for item in contents.get('buffers', []) + contents.get('images', []):
        if 'uri' in item:
            raise ValueError(f'{path.name}: embed buffers and images in the GLB')


def verified_assets(dist=None):
    library = json.loads((PUBLIC / LIBRARY).read_text())
    if library.get('version') != 1 or not isinstance(library.get('models'), list):
        raise ValueError('Expected model library version 1')

    assets = {LIBRARY.as_posix()}
    for model in library['models']:
        model_id = model.get('id', '')
        if not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id):
            raise ValueError(f'Invalid model ID {model_id!r}')
        relative = f'models/{model_id}.glb'
        if relative in assets:
            raise ValueError(f'Duplicate model {model_id}')
        sources = model.get('source')
        label = model.get('label')
        if model.get('license') != 'Apache-2.0' or not isinstance(label, str) or not label.strip() or not isinstance(sources, list) or not sources:
            raise ValueError(f'{model_id}: provide a label, license, and reproducible source')
        for source in sources:
            if not isinstance(source, str) or not source.strip():
                raise ValueError(f'{model_id}: invalid source path')
            file = (ROOT / source).resolve()
            if not file.is_relative_to(ROOT) or not file.is_file() or Path(source).is_absolute():
                raise ValueError(f'{model_id}: missing repository source {source}')
        verify_glb(PUBLIC / relative)
        assets.add(relative)

    unregistered = {path.relative_to(PUBLIC).as_posix() for path in (PUBLIC / 'models').glob('*.glb')} - assets
    if unregistered:
        raise ValueError(f'Unregistered models: {", ".join(sorted(unregistered))}')
    if dist is not None:
        for relative in assets:
            if (PUBLIC / relative).read_bytes() != (dist / relative).read_bytes():
                raise ValueError(f'Build changed {relative}')
    return assets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, help='Compare the shipped copies to the library')
    args = parser.parse_args()
    try:
        for asset in sorted(verified_assets(args.dist)):
            print(asset)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
