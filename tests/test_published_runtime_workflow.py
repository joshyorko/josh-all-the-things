"""Regression guards for read-only qualification of immutable runtime releases."""

from pathlib import Path


WORKFLOWS = Path('.github/workflows')


def verifier():
    path = WORKFLOWS / 'verify-published-runtime.yml'
    assert path.is_file(), 'published verification needs its own read-only entrypoint'
    return path.read_text()


def test_published_verifier_has_no_publication_dependency_or_write_permissions():
    workflow = verifier()
    assert 'workflow_dispatch:' in workflow
    assert 'workflow_call:' in workflow
    assert 'contents: read' in workflow
    for forbidden in ('contents: write', 'packages: write', 'publish-jat-runtime', 'gh release create', 'gh release upload', 'gh release edit', 'env publish'):
        assert forbidden not in workflow
    assert 'needs: validate-release' in workflow
    assert 'JAT_RELEASE_TAG: ${{ inputs.release_tag }}' in workflow
    assert 'default: v0.1.26-jat-runtime' in workflow
    assert 'JAT_RELEASE_SOURCE_SHA: ${{ inputs.source_sha }}' in workflow
    assert 'JAT_VERIFIER_CODE_SHA: ${{ github.workflow_sha }}' in workflow
    assert 'release["immutable"] is True' in workflow
    assert 'release["draft"] is False' in workflow
    assert 'refs/tags/${JAT_RELEASE_TAG}^{}' in workflow
    assert 'test "$tag_sha" = "$JAT_RELEASE_SOURCE_SHA"' in workflow
    assert workflow.count('ref: ${{ env.JAT_RELEASE_SOURCE_SHA }}') == 3
    assert workflow.index('test "$tag_sha" = "$JAT_RELEASE_SOURCE_SHA"') < workflow.index(
        'ref: ${{ env.JAT_RELEASE_SOURCE_SHA }}'
    )


def test_publisher_calls_the_same_verifier_instead_of_copying_it():
    workflow = (WORKFLOWS / 'windows-runtime.yml').read_text()
    assert 'uses: ./.github/workflows/verify-published-runtime.yml' in workflow
    assert 'needs: publish-jat-runtime' in workflow
    assert 'verify-published-windows:' not in workflow
    assert 'verify-published-linux:' not in workflow
    assert workflow.index('python3 scripts/validate_runtime_receipt.py') < workflow.index('Upload staged release inputs')
    assert 'for lane in linux-amd64 linux-arm64 windows-amd64' in workflow
    for platform in ("Linux", "Windows"):
        download = verifier().split(f"Download the published {platform} archive and receipt")[1].split("      - name:", 1)[0]
        assert "--proto-redir '=https'" in download and "GH_TOKEN" not in download


def test_release_draft_cannot_reuse_a_prefix_or_same_name_stale_asset(tmp_path, monkeypatch):
    import hashlib
    import json
    import sys
    import textwrap
    import pytest

    workflow = (WORKFLOWS / "windows-runtime.yml").read_text()
    body = workflow.split('python3 - "$RUNNER_TEMP/release.json" "$JAT_RELEASE_SOURCE_SHA" "$JAT_RELEASE_TAG" <<\'PY\'\n')[1]
    gate = textwrap.dedent(body.split("\n          PY\n", 1)[0])
    sha = "a" * 40
    tag = "v0.1.26-jat-runtime"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["-", "release.json", sha, tag])
    directory = Path("dist/release-assets")
    directory.mkdir(parents=True)
    names = {"SHA256SUMS", "jat-runtime-provenance.json"}
    for lane in ("linux_amd64", "linux_arm64", "windows_amd64"):
        names.add(f"environment_{lane}_freeze.yaml")
        names.update(f"jat-runtime-{lane.replace('_', '-')}.{suffix}" for suffix in ("rcca", "json"))
    assets = []
    for name in names:
        data = name.encode()
        (directory / name).write_bytes(data)
        assets.append(dict(name=name, size=len(data), state="uploaded", digest="sha256:" + hashlib.sha256(data).hexdigest()))
    release = dict(tag_name=tag, target_commitish=sha, assets=assets, draft=True)

    def verify():
        Path("release.json").write_text(json.dumps(release))
        exec(gate, {})

    verify()
    release["target_commitish"] = sha[:7]
    with pytest.raises(SystemExit, match="source commit"):
        verify()
    release["target_commitish"] = sha
    assets[0]["digest"] = "sha256:" + "0" * 64
    with pytest.raises(SystemExit, match="bytes"):
        verify()


def test_windows_exec_keeps_raw_child_stdout_separate_from_validated_receipts():
    workflow = verifier().split('  verify-published-windows:', 1)[1]
    commands = [line for line in workflow.splitlines() if '& $rcc --no-build env exec' in line]
    assert len(commands) == 8
    for command in commands:
        options, _ = command.split(' -- ', 1)
        assert '--artifact $artifact' in options
        assert '--inherit-streams --receipt-file' in options
        assert '--json' not in options
    for name in ('variables', 'hauler', 'haulerPython', 'shared', 'doctor', 'build', 'restore', 'serve'):
        assert f'Assert-ExecutionReceipt ${name}Receipt' in workflow
    assert '$execution.artifactDigest -cne $artifact' in workflow
    assert '$execution.exitCode -ne 0' in workflow
    assert '$execution.verification.valid -ne $true' in workflow
    assert '$runtimeVariables = Get-Content -Raw $variablesPath | ConvertFrom-Json' in workflow
    assert 'taskkill.exe /PID $serve.Id' not in workflow
    assert 'process.wait(timeout=10)' in Path('scripts/verify_jat_serve.py').read_text()


def test_verifier_retains_runtime_integrity_and_real_operation_gates():
    workflow = verifier()
    for required in (
        'validate_runtime_receipt.py', '--archive', '--receipt', '--source-sha', '--platform',
        '$acquired.artifactDigest -ne $receipt.artifact_digest',
        '$acquired.verification.valid -ne $true',
        '$runtimeVariables.conda_prefix', '-- $haulerExecutable version',
        '$haulerExecutable = Join-Path $runtimeVariables.conda_prefix',
        'verify_hauler_runtime.py', 'doctor --json', 'build --folder',
        'restore --haul', 'verify_jat_serve.py',
    ):
        assert required in workflow


def test_receipt_validation_uses_trusted_tools_and_release_source_before_acquire():
    workflow = verifier()
    assert workflow.count('ref: ${{ env.JAT_VERIFIER_CODE_SHA }}') == 2
    assert workflow.count('shell: python') == 2
    assert workflow.count('runtime-verifier-requirements.txt') >= 2
    for platform, job in [('Linux', 'verify-published-linux'), ('Windows', 'verify-published-windows')]:
        body = workflow.split('  '+job+':', 1)[1]
        assert body.index('Stage trusted receipt and runtime validators') < body.index('ref: ${{ env.JAT_RELEASE_SOURCE_SHA }}')
        assert body.index('Validate the complete '+platform+' producer receipt') < body.index('env acquire')
        assert '--source-root' in body and '--source-sha' in body
        assert 'PYTHONPATH: ${{ runner.temp }}/jat-receipt-tools' in body


def test_linux_no_build_probe_uses_the_acquired_artifact_identity():
    workflow = verifier().split('  verify-published-linux:', 1)[1].split('  verify-published-windows:', 1)[0]
    assert '--no-build ht vars --robot "$PWD/robot.yaml"' not in workflow
    assert '--receipt-file "$RUNNER_TEMP/linux-release-no-build.json"' in workflow
    assert 'execution["verification"]["valid"] is not True' in workflow


def test_linux_operations_execute_inside_the_acquired_artifact_without_robot_resolution():
    workflow = verifier().split('  verify-published-linux:', 1)[1].split('  verify-published-windows:', 1)[0]
    assert 'task run --robot' not in workflow
    for operation in ('doctor', 'build', 'restore'):
        assert 'python -m jat.cli '+operation in workflow
    assert 'verify_jat_serve.py' in workflow
    assert 'verify_execution "$RUNNER_TEMP/linux-release-serve.json"' in workflow


def test_serving_probe_retains_the_canonical_workspace_route():
    probe = Path('scripts/verify_jat_serve.py').read_text()
    assert 'joshs-all-the-things-workspace.tar.zst' in probe
    assert 'start_new_session=os.name !=' in probe
