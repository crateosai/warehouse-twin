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
    records = {name: ['schema-config-or-synthetic-data', hashlib.sha256(b'synthetic').hexdigest()]}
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
