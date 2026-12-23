import copy
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema.exceptions import ValidationError


@pytest.fixture
def release_pair(tmp_path):
    root = Path(__file__).parents[1]
    source = tmp_path / 'release-source'
    (source / 'runtime').mkdir(parents=True)
    (source / 'docs').mkdir()
    for name in ('rcc.json', 'hauler.json'):
        (source / 'runtime' / name).write_bytes((root / 'runtime' / name).read_bytes())
    schema = json.loads((root / 'docs/environment-artifact-receipt.schema.json').read_text())
    (source / 'docs/environment-artifact-receipt.schema.json').write_text(json.dumps(schema))
    rcc = json.loads((source / 'runtime/rcc.json').read_text())
    hauler = json.loads((source / 'runtime/hauler.json').read_text())
    archive = tmp_path / 'renamed-linux-download.rcca'
    archive.write_bytes(b'synthetic verified archive bytes')
    record = {
        'format_version': 3, 'operation': 'build', 'success': True,
        'jat_git_sha': 'a' * 40, 'rcc_executable': '/producer/rcc',
        'rcc_version': rcc['version'], 'hauler_version': hauler['hauler']['version'],
        'rcc_source': {**rcc['source'], **{k: rcc['platforms']['linux_amd64'][k] for k in ('asset', 'sha256')}},
        'platform': 'linux_amd64', 'artifact_digest': 'sha256:' + 'b' * 64,
        'specification_digest': 'sha256:' + 'c' * 64, 'legacy_blueprint_key': 'd' * 16,
        'archive': {'filename': 'original-producer.rcca', 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'size': archive.stat().st_size},
        'verified_acquire': {'fresh_home': True, 'no_build': True},
        'verified_no_build': {'fresh_home': True, 'no_build': True},
        'verified_exec': {'fresh_home': True},
        'verified_shared_runtime': {
            'protocol': 1, 'python': '3.13.11', 'age': '1.3.1', 'restic': '0.19.1',
            'boto3': '1.43.82', 'zstandard': '0.25.0', 'imports_sha256': '9' * 64, 'verified_writer': 'room-append-v1',
            'age_sha256': '1' * 64, 'age_keygen_sha256': '2' * 64,
            'restic_sha256': '3' * 64, 'reader_sha256': '4' * 64,
        },
        'verified_warm_reuse': {'fresh_home': True, 'no_build': True, 'provider_unavailable': True},
        'verified_hauler': {'fresh_home': True, 'command': ['hauler', 'version'],
                            'launcher': schema['properties']['verified_hauler']['properties']['launcher']['const'],
                            'resolved_under_conda_prefix': True, 'exit_code': 0},
    }
    receipt = tmp_path / 'receipt.json'
    receipt.write_text(json.dumps(record))
    return source, archive, receipt, record


def validate(pair):
    from scripts.validate_runtime_receipt import validate_receipt
    source, archive, receipt, _ = pair
    return validate_receipt(source, archive, receipt, 'a' * 40, 'linux_amd64')


def test_valid_receipt_accepts_renamed_release_asset(release_pair):
    assert validate(release_pair)['success'] is True


@pytest.mark.parametrize('field,value', [
    ('format_version', 2), ('success', False), ('verified_warm_reuse', None),
    ('verified_no_build.no_build', False), ('verified_hauler.exit_code', 1),
    ('jat_git_sha', 'e' * 40), ('platform', 'windows_amd64'),
    ('rcc_source.asset', 'rcc-windows64.exe'), ('rcc_source.sha256', 'e' * 64),
    ('archive.sha256', 'e' * 64), ('archive.size', 999),
    ('verified_shared_runtime.reader_sha256', 'x' * 64), ('verified_shared_runtime.protocol', 0),
    ('verified_shared_runtime.verified_writer', 'restic-backup'),
    ('verified_shared_runtime.imports_sha256', None), ('verified_shared_runtime.age', '1.0.0'),
])
def test_invalid_producer_evidence_is_rejected_before_acquire(release_pair, field, value):
    _, _, receipt, original = release_pair
    record = copy.deepcopy(original)
    target = record
    parts = field.split('.')
    for part in parts[:-1]:
        target = target[part]
    target[parts[-1]] = value
    receipt.write_text(json.dumps(record))
    with pytest.raises((ValueError, ValidationError)):
        validate(release_pair)


def test_legacy_launcher_uses_its_own_source_schema(release_pair):
    source, _, receipt, record = release_pair
    schema_path = source / 'docs/environment-artifact-receipt.schema.json'
    schema = json.loads(schema_path.read_text())
    legacy = ['python', '-c', 'legacy prefix ownership proof']
    schema['properties']['verified_hauler']['properties']['launcher']['const'] = legacy
    schema_path.write_text(json.dumps(schema))
    record['verified_hauler']['launcher'] = legacy
    receipt.write_text(json.dumps(record))
    assert validate(release_pair)['verified_hauler']['launcher'] == legacy


def test_archive_corruption_is_rejected(release_pair):
    release_pair[1].write_bytes(b'changed archive')
    with pytest.raises(ValueError, match='archive'):
        validate(release_pair)


def test_utf8_bom_windows_receipt_is_accepted(release_pair):
    _, _, receipt, record = release_pair
    receipt.write_text(json.dumps(record), encoding='utf-8-sig')
    assert validate(release_pair)['success'] is True


def test_arm64_release_receipt_matches_pinned_platform(release_pair):
    from scripts.validate_runtime_receipt import validate_receipt

    source, archive, receipt, record = release_pair
    pin = json.loads((source / 'runtime/rcc.json').read_text())['platforms']['linux_arm64']
    record['platform'] = 'linux_arm64'
    record['rcc_source'].update(asset=pin['asset'], sha256=pin['sha256'])
    receipt.write_text(json.dumps(record))
    assert validate_receipt(source, archive, receipt, 'a' * 40, 'linux_arm64')['success']
    record['rcc_source']['asset'] = 'rcc-linux64'
    receipt.write_text(json.dumps(record))
    with pytest.raises(ValueError, match='rcc_source'):
        validate_receipt(source, archive, receipt, 'a' * 40, 'linux_arm64')
