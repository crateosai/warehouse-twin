"""Check the Git index without opening ignored local data or following links."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess

if __package__:
    from .public_ci import FIXTURE_ROOTS, check_fixture, check_workflow
else:
    from public_ci import FIXTURE_ROOTS, check_fixture, check_workflow

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = 'docs/public-inputs.json'
ROOT_FILES = set('.gitignore AGENTS.md CHANGELOG.md GOVERNANCE.md MAINTAINERS.md CONTRIBUTING.md LICENSE NOTICE README.md SECURITY.md package.json package-lock.json vitest.config.ts'.split())
DIRECTORIES = set('.agents .claude .github app docs gateway generator schemas scripts tests verification'.split())
TEXT = set('.ts .tsx .mjs .js .py .json .md .yml .css .sh .html .txt .csv'.split())
MEDIA = {'.png', '.webp', '.glb'}
RESERVED = re.compile(r'(^|[._/-])(private|marketing|clients?|customers?|internal|renders?|secrets?|credentials|roadmaps?|local|env)([._/-]|$)', re.I)
SENSITIVE = re.compile(
    rb'/(?:Users|home|Volumes)/[\w.-]+/|[a-z]:\\Users\\|'
    rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[a-z0-9]{30,}|'
    rb'(?:https?|ssh|wss?)://(?:[^\s/]+@|[\w.-]+\.(?:internal|corp|local)\b|'
    rb'(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.)', re.I)


def category(name):
    path = Path(name)
    if name.startswith('.github/workflows/'):
        return 'public-workflow'
    if name.startswith(FIXTURE_ROOTS) and path.suffix in {'.json', '.csv', '.gz'}:
        return 'synthetic-fixture'
    if path.suffix in MEDIA:
        return 'model' if path.suffix == '.glb' else 'demo-image'
    if path.name in {'package.json', 'package-lock.json', 'requirements.txt', 'requirements-dev.txt'}:
        return 'dependencies'
    if path.suffix in {'.csv', '.gz', '.json'} and name != INVENTORY:
        return 'schema-config-or-synthetic-data'
    return None


def check_path(name):
    path = Path(name)
    if name in ROOT_FILES or name in {'.github/CODEOWNERS', 'verification/.gitignore', 'app/src/datasource/local-replay.ts', 'docs/roadmap.md'}:
        return
    if (not re.fullmatch(r'[\w.-]+(?:/[\w.-]+)+', name, re.ASCII)
            or path.parts[0] not in DIRECTORIES or '..' in name
            or any(part.startswith('.') for part in path.parts[1:])
            or any(part in {'node_modules', '__pycache__'} for part in path.parts)
            or (path.suffix == '.glb' and path.parent != Path('app/public/models'))
            or (path.suffix == '.webp' and path.parent != Path('app/src/ui/media'))
            or (path.suffix == '.png' and path.parent != Path('docs/images'))
            or RESERVED.search(name) or path.suffix not in TEXT | MEDIA | {'.gz'}
            or name.startswith(('app/dist/', 'app/public/dataset/'))
            or (path.suffix == '.gz' and not name.startswith('generator/fixtures/seed-42/'))):
        raise ValueError('unapproved source path or type')


# Retired tractor, its yard captures, and the noncommercial demo asset.
RETIRED_MEDIA = {
    'dc4f5475fe687825b2c1c5ebc3b59c94f81be31d3c93d975564f2e1c70ea71f0',
    'f72a7597089a34d6105f0b74bb7e098c780e864aef4c0422a26d6e0671c2e1a5',
    '74d80f8176b31cb4bda7a6abc40de6dfcf24a6ae475d5f2a7ba1adca8b2ab32e',
    '8a1c07ec70f41a9b1b4b39d7e1fd52369fddab2ff8a6bfdcd8be422fbf894180',
    'ee1b00ceb63a1f4138c2f9b9421b3b9bd946eecad7221f0939eabddf1a66176d',
}


def scan(name, data, terms=()):
    if Path(name).suffix in MEDIA and hashlib.sha256(data).hexdigest() in RETIRED_MEDIA:
        raise ValueError('retired media cannot be published')
    if terms and any(term in data.lower() for term in terms):
        raise ValueError('restricted term')
    if name.endswith('.gz'):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            data = stream.read(256 * 1024 * 1024 + 1)
        if len(data) > 256 * 1024 * 1024:
            raise ValueError('expanded data too large')
    if Path(name).suffix not in MEDIA:
        if b'\0' in data or data.startswith((b'PK\x03\x04', b'glTF', b'RIFF')):
            raise ValueError('unexpected binary')
        try:
            data.decode('utf8')
        except UnicodeDecodeError:
            raise ValueError('unexpected encoding') from None
    if SENSITIVE.search(data):
        raise ValueError('sensitive pattern')
    if terms:
        lower = name.lower().encode() + b'\n' + data.lower()
        if any(term in lower for term in terms):
            raise ValueError('restricted term')


def validate(name, data, inventory, terms=()):
    check_path(name)
    kind = category(name)
    if kind and inventory.get(name) != [kind, hashlib.sha256(data).hexdigest()]:
        raise ValueError('input has no matching review record')
    if kind == 'synthetic-fixture':
        check_fixture(name, data)
    elif kind == 'public-workflow':
        check_workflow(name, data)
    elif name.endswith(('.csv', '.gz', '/facility.json', '/events.epcis.json', '/handling.json')):
        raise ValueError('Warehouse data must be a reviewed synthetic fixture')
    scan(name, data, terms)


def check_index(terms=()):
    raw = subprocess.check_output(['git', 'ls-files', '--stage', '-z'], cwd=ROOT)
    files = {}
    for entry in raw.split(b'\0')[:-1]:
        metadata, name = entry.decode().split('\t', 1)
        mode, oid, stage = metadata.split()
        if mode != '100644' or stage != '0':
            raise ValueError('only regular, unconflicted files allowed')
        files[name] = oid
    def read(oid):
        return subprocess.check_output(['git', 'cat-file', 'blob', oid], cwd=ROOT)
    inventory = json.loads(read(files[INVENTORY]))
    if set(inventory) != {name for name in files if category(name)}:
        raise ValueError('review inventory differs from staged inputs')
    for name, oid in files.items():
        try:
            validate(name, read(oid), inventory, terms)
        except ValueError as error:
            location = 'restricted review' if terms else name
            raise ValueError(f'{location}: {error}') from None
    print(f'Checked {len(files)} staged files and {len(inventory)} pinned inputs.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--terms', type=Path, help='External restricted terms, one per line')
    args = parser.parse_args()
    terms = []
    if args.terms:
        if args.terms.resolve().is_relative_to(ROOT):
            parser.error('Keep restricted terms outside the checkout')
        terms = [line.strip().lower() for line in args.terms.read_bytes().splitlines() if line.strip()]
        if not terms:
            parser.error('Empty restricted list')
    check_index(terms)
