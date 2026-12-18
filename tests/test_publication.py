import gzip
import hashlib
import json
import subprocess
import sys
from zipfile import ZipFile

import pytest

from scripts.publication import check_path, scan, validate
from scripts.verify_release import verify, verify_build


@pytest.mark.parametrize('name', [
    'docs/site.webp', 'docs/launch.mp4', 'docs/roadmap.private.md', 'marketing/post.md',
    'app/.env', 'docs/other/roadmap.md', 'app/public/dataset/site.json',
    'docs/customer-notes.md', 'app/dist/index.html', 'docs/../notes.md',
])
def test_private_paths(name):
    with pytest.raises(ValueError):
        check_path(name)


def test_renaming_retired_media_cannot_bypass_review(monkeypatch):
    data = b'synthetic retired model'
    monkeypatch.setattr('scripts.publication.RETIRED_MEDIA', {hashlib.sha256(data).hexdigest()})
    with pytest.raises(ValueError, match='retired media'):
        scan('models/another-name.glb', data)


def test_rejects_changed_input():
    name = 'verification/fixtures/pick.csv'
    records = {name: ['synthetic-fixture', hashlib.sha256(b'synthetic').hexdigest()]}
    validate(name, b'synthetic', records)
    with pytest.raises(ValueError):
        validate(name, b'changed', records)


def test_content_checks():
    for data in (b'\x00\x00\x00\x18ftyp', b'https://' + b'portal.internal/', b'-----BEGIN ' + b'PRIVATE KEY-----'):
        with pytest.raises(ValueError):
            scan('docs/example.md', data)
    with pytest.raises(ValueError, match='restricted term') as error:
        scan('events.json.gz', gzip.compress(b'Site ABC'), [b'site abc'])
    assert 'ABC' not in str(error.value)


@pytest.mark.parametrize('extra', ['../escape', '/absolute', 'assets/unwanted.js'])
def test_self_declared_extra(tmp_path, extra, monkeypatch):
    path = tmp_path / 'archive.zip'
    files = {'index.html': b'viewer', extra: b'unexpected'}
    with ZipFile(path, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr('RELEASE.json', json.dumps({
            'format': 1, 'source': {'commit': 'test'},
            'files': {n: hashlib.sha256(d).hexdigest() for n, d in files.items()},
        }))
    if extra.startswith('assets/'):
        def rebuild(args, **kwargs):
            from pathlib import Path
            Path(args[2]).write_bytes(b'clean build')
        monkeypatch.setattr('scripts.verify_release.subprocess.run', rebuild)
        with pytest.raises(ValueError, match='differs'):
            verify_build(path, 'test')
    else:
        with pytest.raises(ValueError, match='Unsafe'):
            verify(path, 'test')


def test_schema_digest_checked_before_parsing(tmp_path):
    schema = tmp_path / 'schema.json'
    schema.write_bytes(b'not a trusted schema')
    result = subprocess.run(
        [sys.executable, 'scripts/verify-schemas.py', str(schema), str(tmp_path)],
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert 'does not match the pinned GS1' in result.stderr


def test_public_workflow_policy():
    from scripts.public_ci import WORKFLOWS, check_workflow
    from scripts.publication import ROOT, INVENTORY
    inventory = json.loads((ROOT / INVENTORY).read_text())
    paths = list((ROOT / '.github/workflows').glob('*.yml'))
    assert {p.stem for p in paths} == WORKFLOWS
    for path in paths:
        name = path.relative_to(ROOT).as_posix()
        data = path.read_bytes()
        validate(name, data, inventory)
        with pytest.raises(ValueError, match='preflight'):
            check_workflow(name, data.replace(b'python3 scripts/publication.py', b'true'))
        with pytest.raises(ValueError, match='matching review'):
            validate(name, data + b'\n# unreviewed change\n', inventory)
        if b'retention-days:' in data:
            for before, after in [(b'retention-days: 7', b'retention-days: 30'),
                                  (b'/*.png', b'/**'), (b'retention-days: 7', b'')]:
                with pytest.raises(ValueError, match='Diagnostics'):
                    check_workflow(name, data.replace(before, after))
    with pytest.raises(ValueError, match='Unreviewed'):
        check_workflow('.github/workflows/extra.yml', b'')


def test_synthetic_grounding_and_mapping():
    from scripts.public_ci import ASPECTS, check_fixture, require_synthetic
    grounding = dict.fromkeys(ASPECTS, 'synthetic')
    require_synthetic({'grounding': grounding})
    for modified in [None, {}, {**grounding, 'orders': 'observed'}, {**grounding, 'extra': 'derived'}]:
        with pytest.raises(ValueError, match='synthetic'):
            check_fixture('verification/fixtures/warehouse/facility.json',
                          json.dumps({'meta': {'grounding': modified}}).encode())
    with pytest.raises(ValueError, match='synthetic'):
        check_fixture('verification/fixtures/annex-mapping.json', b'{"synthetic":false}')
    with pytest.raises(ValueError):
        validate('docs/example.csv', b'rows', {})


def test_diagnostics_only_stage_expected_screenshots(tmp_path):
    import struct
    import zlib
    from scripts.public_ci import SHOTS, stage, screen_png

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
           + chunk(b'tEXt', b'note\0example') + chunk(b'IDAT', zlib.compress(bytes(4))) + chunk(b'IEND', b''))
    for bad in [b'not png', png[:-3], png + b'trailing', png[:-1] + b'x']:
        with pytest.raises(ValueError):
            screen_png(bad)
    for name in SHOTS['live']:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(png)
    (path.parent / 'trace.zip').write_bytes(b'not public')
    stage(tmp_path, 'live')
    files = list((tmp_path / 'public-live').iterdir())
    assert len(files) == 2
    assert all(f.suffix == '.png' and b'example' not in f.read_bytes() for f in files)
    with pytest.raises(FileExistsError):
        stage(tmp_path, 'live')
    link = tmp_path / SHOTS['study'][0]
    link.parent.mkdir()
    link.symlink_to(path)
    with pytest.raises(ValueError, match='Unsafe'):
        stage(tmp_path, 'study')
