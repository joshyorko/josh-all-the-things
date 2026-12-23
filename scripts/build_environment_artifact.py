#!/usr/bin/env python3

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

DEFAULT_RCC = "rcc"
EXPECTED_RCC_VERSION = "v18.20.2"
RCC_SOURCE = {
    "repository": "https://github.com/joshyorko/rcc",
    "tag": "v18.20.2",
    "commit": "ba834191c7e408fc37700f675c841e03222cec35",
}
HAULER_VERSION_COMMAND = (
    "python",
    "-c",
    ("import os, shutil, subprocess, sys; executable = shutil.which('hauler'); "
    "prefix = os.environ.get('CONDA_PREFIX'); prefix_root = os.path.realpath(prefix) if prefix else ''; "
    "resolved = os.path.realpath(executable) if executable else ''; "
    "python_resolved = os.path.realpath(sys.executable); "
    "inside = bool(prefix_root and resolved.startswith(prefix_root + os.sep)); "
    "python_inside = bool(prefix_root and python_resolved.startswith(prefix_root + os.sep)); "
    "result = subprocess.run([resolved, 'version'], check=False, capture_output=True, text=True) if inside and python_inside else None; "
    "reported = [line.split(':', 1)[1].strip().removeprefix('v') for line in (result.stdout + '\\n' + result.stderr).splitlines() if line.startswith('GitVersion:')] if result else []; "
    "sys.stdout.write(result.stdout if result else ''); sys.stderr.write(result.stderr if result else ''); "
    "sys.exit(127 if result is None else result.returncode or (0 if len(sys.argv) == 2 and reported == [sys.argv[1].removeprefix('v')] else 1))"),
)


def _environment(source: dict[str, str], home: Path, rcc_home: Path) -> dict[str, str]:
    result = {key: value for key, value in source.items() if key not in {"HOME", "ROBOCORP_HOME"}}
    result.update(HOME=str(home), ROBOCORP_HOME=str(rcc_home))
    return result


def _run(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        argv, cwd=cwd, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False
    )
    if result.returncode:
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(argv)}\n{result.stderr[-4000:]}")
    return result


def _json(result: subprocess.CompletedProcess[str]) -> dict:
    return json.loads(result.stdout)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stage_copy(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    staged = Path(name)
    try:
        with source.open("rb") as reader, os.fdopen(descriptor, "wb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        return staged
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def _platform_name() -> str:
    machine = platform.machine().lower()
    machine = {"x86_64": "amd64", "aarch64": "arm64"}.get(machine, machine)
    return f"{platform.system().lower()}_{machine}"


def _rcc_identity(root: Path, executable: str) -> dict[str, str]:
    manifest = json.loads((root / "runtime" / "rcc.json").read_text())
    platform_name = _platform_name()
    pin = manifest["platforms"].get(platform_name)
    binary = shutil.which(executable)
    if not pin or not binary:
        raise RuntimeError(f"no pinned RCC binary is available for {platform_name}")
    digest = _sha256(Path(binary))
    source = manifest.get("source")
    if (
        manifest.get("version") != EXPECTED_RCC_VERSION
        or source != RCC_SOURCE
        or digest != pin["sha256"]
    ):
        raise RuntimeError("RCC executable does not match runtime/rcc.json")
    return {**source, "asset": pin["asset"], "sha256": digest}


def _hauler_version(root: Path) -> str:
    manifest = json.loads((root / "runtime" / "hauler.json").read_text())
    version = manifest["hauler"]["version"]
    if not isinstance(version, str) or not version.startswith("v"):
        raise ValueError("runtime/hauler.json must pin an exact Hauler release")
    return version

def _git_sha(root: Path, env: dict[str, str], timeout: int) -> str:
    dirty = _run(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=root, env=env, timeout=timeout).stdout
    if dirty:
        raise RuntimeError("JAT source checkout must be clean before building its runtime artifact")
    return _run(["git", "rev-parse", "HEAD"], cwd=root, env=env, timeout=timeout).stdout.strip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build and verify a JAT RCC environment artifact.")
    parser.add_argument("--robot", type=Path, default=Path("robot.yaml"))
    parser.add_argument("--output", type=Path, default=Path("dist/jat-runtime.rcca"))
    parser.add_argument("--receipt", type=Path, default=Path("dist/jat-runtime.json"))
    parser.add_argument("--rcc", default=DEFAULT_RCC)
    parser.add_argument("--timeout", type=int, default=1800)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    robot = args.robot.resolve()
    output = args.output.resolve()
    receipt_path = args.receipt.resolve()
    if output.exists():
        raise FileExistsError(f"output already exists: {output}")
    if receipt_path.exists():
        raise FileExistsError(f"receipt already exists: {receipt_path}")
    if not robot.is_file():
        raise FileNotFoundError(f"robot configuration is unavailable: {robot}")
    root = robot.parent
    with tempfile.TemporaryDirectory(prefix="jat-environment-artifact-") as directory:
        work = Path(directory)
        producer_home, producer_rcc = work / "producer-home", work / "producer-rcc"
        verifier_home, verifier_rcc = work / "verifier-home", work / "verifier-rcc"
        producer_home.mkdir()
        verifier_home.mkdir()
        producer_env = _environment(dict(os.environ), producer_home, producer_rcc)
        verifier_env = _environment(dict(os.environ), verifier_home, verifier_rcc)
        version = _run([args.rcc, "version"], cwd=root, env=producer_env, timeout=30).stdout.splitlines()[0].strip()
        if version != EXPECTED_RCC_VERSION:
            raise RuntimeError(f"RCC {EXPECTED_RCC_VERSION} is required; found {version or 'unknown'}")
        rcc_source = _rcc_identity(root, args.rcc)
        hauler_version = _hauler_version(root)
        hauler_command = (*HAULER_VERSION_COMMAND, hauler_version)
        jat_sha = _git_sha(root, producer_env, args.timeout)
        if len(jat_sha) != 40 or any(character not in "0123456789abcdef" for character in jat_sha):
            raise ValueError("JAT git SHA must be a full lowercase commit digest")
        publish = _json(_run([args.rcc, "env", "publish", "--robot", str(robot), "--provider", "local", "--json"], cwd=root, env=producer_env, timeout=args.timeout))
        artifact = publish["artifactDigest"]
        specification = publish["specificationDigest"]
        legacy = publish["legacyBlueprintKey"]
        archive = work / "jat-runtime.rcca"
        _run([args.rcc, "env", "export", "--artifact", artifact, "--provider", "local", "--output", str(archive)], cwd=root, env=producer_env, timeout=args.timeout)
        producer_home.rename(work / "producer-home-unavailable")
        if producer_rcc.exists():
            producer_rcc.rename(work / "producer-rcc-unavailable")
        acquired = _json(_run([args.rcc, "env", "acquire", "--archive", str(archive), "--permissive-local", "--json"], cwd=root, env=verifier_env, timeout=args.timeout))
        if acquired.get("artifactDigest") != artifact or acquired.get("verification", {}).get("valid") is not True:
            raise RuntimeError("fresh verifier did not validate the exported artifact")
        variables = _json(_run([args.rcc, "--no-build", "ht", "vars", "--robot", str(robot), "--json"], cwd=root, env=verifier_env, timeout=args.timeout))
        if not isinstance(variables, list):
            raise TypeError("no-build verification did not return RCC variables")
        execution = _json(_run([args.rcc, "--no-build", "env", "exec", "--artifact", artifact, "--permissive-local", "--json", "--", "python", "-c", "print('jat-runtime-proof')"], cwd=root, env=verifier_env, timeout=args.timeout))
        if execution.get("artifactDigest") != artifact or execution.get("exitCode") != 0:
            raise RuntimeError("environment execution proof failed")
        hauler_execution = _json(
            _run(
                [
                    args.rcc,
                    "--no-build",
                    "env",
                    "exec",
                    "--artifact",
                    artifact,
                    "--permissive-local",
                    "--json",
                    "--",
                    *hauler_command,
                ],
                cwd=root,
                env=verifier_env,
                timeout=args.timeout,
            )
        )
        if hauler_execution.get("artifactDigest") != artifact or hauler_execution.get("exitCode") != 0:
            raise RuntimeError("Hauler version execution proof failed")
        trust_carrier = Path(verifier_env["ROBOCORP_HOME"]) / "artifacts" / "v1" / "content" / "trust"
        warm_execution = _json(
            _run(
                [
                    args.rcc,
                    "--no-build",
                    "env",
                    "exec",
                    "--artifact",
                    artifact,
                    "--permissive-local",
                    "--provider",
                    "http://127.0.0.1:1",
                    "--trust-carrier",
                    str(trust_carrier),
                    "--trust-carrier-type",
                    "filesystem",
                    "--json",
                    "--",
                    "python",
                    "-c",
                    "print('jat-warm-reuse-proof')",
                ],
                cwd=root,
                env=verifier_env,
                timeout=args.timeout,
            )
        )
        if warm_execution.get("artifactDigest") != artifact or warm_execution.get("exitCode") != 0:
            raise RuntimeError("warm no-build execution with an unreachable provider failed")
        report = work / "shared-runtime.json"
        verified = _json(_run(
            [args.rcc, "--no-build", "env", "exec", "--artifact", artifact, "--permissive-local",
             "--json", "--", "python", "-I", str(root / "scripts/verify_shared_runtime.py"),
             "--output", str(report)],
            cwd=root, env=verifier_env, timeout=args.timeout,
        ))
        if (verified.get("artifactDigest") != artifact or verified.get("exitCode") != 0
                or verified.get("verification", {}).get("valid") is not True):
            raise RuntimeError("shared runtime execution did not verify the acquired artifact")
        shared = json.loads(report.read_bytes())
        if _git_sha(root, producer_env, args.timeout) != jat_sha:
            raise RuntimeError("JAT source checkout changed while building its runtime artifact")
        archive_info = {"filename": output.name, "sha256": _sha256(archive), "size": archive.stat().st_size}
        receipt = {
            "format_version": 3,
            "operation": "build",
            "success": True,
            "jat_git_sha": jat_sha,
            "rcc_executable": args.rcc,
            "rcc_version": version,
            "hauler_version": hauler_version,
            "rcc_source": rcc_source,
            "platform": _platform_name(),
            "artifact_digest": artifact,
            "specification_digest": specification,
            "legacy_blueprint_key": legacy,
            "archive": archive_info,
            "verified_acquire": {"fresh_home": True, "no_build": True},
            "verified_no_build": {"fresh_home": True, "no_build": True},
            "verified_warm_reuse": {
                "fresh_home": True,
                "no_build": True,
                "provider_unavailable": True,
            },
            "verified_exec": {"fresh_home": True},
            "verified_shared_runtime": shared,
            "verified_hauler": {
                "fresh_home": True,
                "command": ["hauler", "version"],
                "launcher": list(hauler_command),
                "resolved_under_conda_prefix": True,
                "exit_code": 0,
            },
        }
        staged_receipt = work / "jat-runtime.json"
        staged_receipt.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        staged_archive_output = _stage_copy(archive, output)
        staged_receipt_output = None
        archive_promoted = False
        try:
            staged_receipt_output = _stage_copy(staged_receipt, receipt_path)
            os.link(staged_archive_output, output)
            archive_promoted = True
            os.link(staged_receipt_output, receipt_path)
        except BaseException:
            if archive_promoted:
                output.unlink(missing_ok=True)
            raise
        finally:
            staged_archive_output.unlink(missing_ok=True)
            if staged_receipt_output is not None:
                staged_receipt_output.unlink(missing_ok=True)
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
