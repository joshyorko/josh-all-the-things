import io
import os
import sys
import tarfile
from pathlib import Path

import pytest

from jat.archive import ArchiveAdapter, parse_verbose_listing
from jat.hauler import HaulerAdapter
from jat.process import ProcessResult, ProcessRunner
from jat.safety import validate_archive_members


class RecordingRunner:
    def __init__(self, responses=None):
        self.calls = []
        self.cwds = []
        self.environments = []
        self.line_sinks = []
        self.responses = list(responses or [])

    def run(self, argv, timeout=None, foreground=False, secrets=(), cwd=None, on_line=None, env=None):
        self.calls.append((argv, timeout, foreground, secrets))
        self.cwds.append(cwd)
        self.environments.append(env)
        self.line_sinks.append(on_line)
        if self.responses:
            return self.responses.pop(0)
        return ProcessResult(argv=argv, exit_status=0)


def result(argv=(), exit_status=0, stdout="", stderr=""):
    return ProcessResult(argv=list(argv), exit_status=exit_status, stdout=stdout, stderr=stderr)


def test_process_runner_records_argv_and_bounds_redacted_diagnostics():
    secret = "never-log-this"
    completed = ProcessRunner(diagnostics_limit=128).run(
        [sys.executable, "-c", f"print('{secret}' * 100)"], secrets=(secret,)
    )
    assert completed.argv[0] == sys.executable
    assert completed.exit_status == 0
    assert secret not in completed.diagnostics
    assert "<redacted>" in completed.diagnostics
    assert len(completed.diagnostics) <= 128


def test_process_runner_reports_timeout():
    completed = ProcessRunner().run([sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.01)
    assert completed.exit_status == 124
    assert completed.timed_out is True
    assert "timed out" in completed.diagnostics


def test_process_runner_decodes_external_output_without_locale_failures():
    completed = ProcessRunner().run(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'valid\\x90\\xff\\n')"]
    )
    assert completed.exit_status == 0
    assert "valid" in completed.stdout
    assert "�" in completed.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process-group cancellation")
def test_process_runner_terminates_child_on_ctrl_c(monkeypatch):
    class InterruptedProcess:
        returncode = -15
        pid = 4242

        def __init__(self):
            self.communications = 0
            self.terminated = False

        def communicate(self, timeout=None):
            self.communications += 1
            if self.communications == 1:
                raise KeyboardInterrupt
            return ("", "")

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return self.returncode

    process = InterruptedProcess()
    popen_options = {}

    def fake_popen(*args, **kwargs):
        popen_options.update(kwargs)
        return process

    signals = []
    monkeypatch.setattr("jat.process.subprocess.Popen", fake_popen)
    monkeypatch.setattr("jat.process.os.killpg", lambda pid, signum: signals.append((pid, signum)))
    with pytest.raises(KeyboardInterrupt):
        ProcessRunner().run(["hauler", "store", "serve"], foreground=True)
    assert popen_options["start_new_session"] is True
    assert signals == [
        (process.pid, __import__("signal").SIGTERM),
        (process.pid, __import__("signal").SIGKILL),
    ]


def test_archive_resolves_gtar_then_capable_path_tar():
    runner = RecordingRunner([result(exit_status=0)])
    adapter = ArchiveAdapter(runner, which=lambda name: "/tools/gtar" if name == "gtar" else None)
    assert adapter.executable == "/tools/gtar"
    assert runner.calls[0][0] == ["/tools/gtar", "--zstd", "--version"]

    runner = RecordingRunner([result(exit_status=1), result(exit_status=0)])
    locations = {"gtar": "/bad/gtar", "tar": "/usr/bin/tar"}
    adapter = ArchiveAdapter(runner, which=locations.get)
    assert adapter.executable == "/usr/bin/tar"


def test_archive_does_not_resolve_linuxbrew_keg_only_tar():
    runner = RecordingRunner(
        [
            result(["brew", "--prefix", "gnu-tar"], stdout="/home/linuxbrew/.linuxbrew/opt/gnu-tar\n"),
            result(exit_status=0),
        ]
    )
    with pytest.raises(RuntimeError, match="GNU tar with --zstd is unavailable"):
        ArchiveAdapter(runner, which=lambda name: "/tools/brew" if name == "brew" else None)
    assert all(call[0][0] != "/tools/brew" for call in runner.calls)


def test_archive_uses_exact_create_extract_and_list_argv(tmp_path):
    runner = RecordingRunner(
        [
            result(exit_status=0),
            result(exit_status=0),
            result(
                stdout=(
                    "drwxr-xr-x 1000/1000 0 2026-01-01 00:00:00 'project'\n"
                    "-rw-r--r-- 1000/1000 4 2026-01-01 00:00:00 'project/file name'\n"
                )
            ),
        ]
    )
    adapter = ArchiveAdapter(runner, executable="/usr/bin/tar")
    source = tmp_path / "project"
    source.mkdir()
    archive = tmp_path / "workspace.tar.zst"
    destination = tmp_path / "restore"
    adapter.create(source, archive)
    adapter.extract(archive, destination)
    members = adapter.members(archive)
    assert runner.calls[0][0] == [
        "/usr/bin/tar",
        "--zstd",
        "-cpf",
        str(archive),
        "-C",
        str(tmp_path),
        "--",
        "project",
    ]
    assert runner.calls[1][0] == ["/usr/bin/tar", "--zstd", "-xpf", str(archive), "-C", str(destination)]
    assert [(member.name, member.kind) for member in members] == [
        ("project", "directory"),
        ("project/file name", "file"),
    ]


def test_verbose_listing_exposes_links_for_fail_closed_validation():
    members = parse_verbose_listing(
        "lrwxrwxrwx 0/0 0 2026-01-01 00:00:00 'root/link name' -> '../target name'\n"
        "hrw-r--r-- 0/0 0 2026-01-01 00:00:00 'root/hard' link to 'root/file'\n"
    )
    assert [member.kind for member in members] == ["symlink", "hardlink"]
    assert members[0].name == "root/link name"
    assert members[0].target == "../target name"


def test_real_gnu_tar_round_trip_and_member_contract(tmp_path):
    source = tmp_path / "project"
    source.mkdir()
    original = source / "file name.txt"
    original.write_text("synthetic\n")
    original.chmod(0o640)
    link = source / "current.txt"
    link.symlink_to(original.name)
    archive = tmp_path / "workspace.tar.zst"
    restored = tmp_path / "restored"
    restored.mkdir()

    adapter = ArchiveAdapter(ProcessRunner())
    adapter.create(source, archive)
    validate_archive_members(adapter.members(archive))
    adapter.extract(archive, restored)

    restored_file = restored / "project" / "file name.txt"
    assert restored_file.read_bytes() == original.read_bytes()
    assert restored_file.stat().st_mode & 0o777 == 0o640
    restored_link = restored / "project" / "current.txt"
    assert restored_link.is_symlink()
    assert restored_link.read_text() == original.read_text()
    assert restored_link.readlink().as_posix() == original.name


def test_real_gnu_tar_round_trips_a_safe_symlink_chain(tmp_path):
    source = tmp_path / "project"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "file.txt").write_text("synthetic\n")
    (source / "a").symlink_to("sub", target_is_directory=True)
    (source / "b").symlink_to("a/file.txt")
    archive = tmp_path / "workspace.tar.zst"
    restored = tmp_path / "restored"
    restored.mkdir()

    adapter = ArchiveAdapter(ProcessRunner())
    adapter.create(source, archive)
    members = adapter.members(archive)
    validate_archive_members(members)
    adapter.extract(archive, restored)

    restored_link = restored / "project" / "b"
    assert restored_link.is_symlink()
    assert restored_link.read_text() == "synthetic\n"


def test_real_gnu_tar_round_trips_a_path_scoped_symlink_revisit(tmp_path):
    source = tmp_path / "project"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "file.txt").write_text("synthetic\n")
    (source / "a").symlink_to("sub", target_is_directory=True)
    (source / "link").symlink_to("a/../a", target_is_directory=True)
    archive = tmp_path / "workspace.tar.zst"
    restored = tmp_path / "restored"
    restored.mkdir()

    adapter = ArchiveAdapter(ProcessRunner())
    adapter.create(source, archive)
    validate_archive_members(adapter.members(archive))
    adapter.extract(archive, restored)

    restored_link = restored / "project" / "link"
    assert restored_link.is_symlink()
    assert restored_link.resolve() == (restored / "project" / "sub").resolve()


def test_real_gnu_tar_round_trips_trailing_directory_symlink_target(tmp_path):
    source = tmp_path / "project"
    (source / "sub").mkdir(parents=True)
    (source / "link").symlink_to("sub/")
    archive = tmp_path / "workspace.tar.zst"
    restored = tmp_path / "restored"
    restored.mkdir()

    adapter = ArchiveAdapter(ProcessRunner())
    adapter.create(source, archive)
    validate_archive_members(adapter.members(archive))
    adapter.extract(archive, restored)

    restored_link = restored / "project" / "link"
    assert restored_link.is_symlink()
    assert restored_link.resolve() == (restored / "project" / "sub").resolve()


@pytest.mark.parametrize("target", ["file/", "file/.."])
def test_real_gnu_tar_rejects_posix_non_directory_symlink_targets(tmp_path, target):
    source = tmp_path / "project"
    source.mkdir()
    (source / "file").write_text("synthetic\n")
    (source / "link").symlink_to(target)
    archive = tmp_path / "workspace.tar.zst"

    adapter = ArchiveAdapter(ProcessRunner())
    adapter.create(source, archive)
    with pytest.raises(ValueError, match="project/link.*(directory|non-directory)"):
        validate_archive_members(adapter.members(archive))


def test_windows_archive_backend_stays_fail_closed_for_symlinks(tmp_path):
    zstandard = pytest.importorskip("zstandard")
    archive = tmp_path / "symlink.tar.zst"
    with archive.open("wb") as raw:
        with zstandard.ZstdCompressor(level=3).stream_writer(raw, closefd=False) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|") as tar:
                root = tarfile.TarInfo("project")
                root.type = tarfile.DIRTYPE
                tar.addfile(root)
                payload = tarfile.TarInfo("project/file.txt")
                payload.size = 0
                tar.addfile(payload, io.BytesIO())
                member = tarfile.TarInfo("project/link")
                member.type = tarfile.SYMTYPE
                member.linkname = "file.txt"
                tar.addfile(member)
    destination = tmp_path / "restored"
    destination.mkdir()

    adapter = ArchiveAdapter(RecordingRunner(), platform_name="windows")
    with pytest.raises(ValueError, match="project/link.*Windows.*symbolic link"):
        adapter.extract(archive, destination)
    assert not (destination / "project").exists()


def test_windows_archive_backend_is_contained_deterministic_and_round_trips(tmp_path):
    pytest.importorskip("zstandard")
    source = tmp_path / "project"
    source.mkdir()
    (source / "nested").mkdir()
    (source / "nested" / "file.txt").write_text("synthetic\n")
    first = tmp_path / "first.tar.zst"
    second = tmp_path / "second.tar.zst"
    restored = tmp_path / "restored"
    restored.mkdir()
    stripped = tmp_path / "stripped"
    stripped.mkdir()

    adapter = ArchiveAdapter(RecordingRunner(), platform_name="windows")
    adapter.create(source, first)
    adapter.create(source, second)

    assert first.read_bytes() == second.read_bytes()
    validate_archive_members(adapter.members(first))
    adapter.extract(first, restored)
    assert (restored / "project" / "nested" / "file.txt").read_text() == "synthetic\n"
    adapter.extract(first, stripped, strip_components=1)
    assert (stripped / "nested" / "file.txt").read_text() == "synthetic\n"


def test_windows_archive_backend_rejects_traversal_before_extraction(tmp_path):
    zstandard = pytest.importorskip("zstandard")
    archive = tmp_path / "unsafe.tar.zst"
    with archive.open("wb") as raw:
        with zstandard.ZstdCompressor(level=3).stream_writer(raw, closefd=False) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|") as tar:
                member = tarfile.TarInfo("../outside.txt")
                payload = b"outside"
                member.size = len(payload)
                tar.addfile(member, io.BytesIO(payload))
    destination = tmp_path / "restored"
    destination.mkdir()

    adapter = ArchiveAdapter(RecordingRunner(), platform_name="windows")
    with pytest.raises(ValueError, match="unsafe path"):
        adapter.extract(archive, destination)
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.parametrize("selected_paths", [None, [".", "first.txt", "second.txt"]])
def test_windows_archive_creation_preserves_each_hardlinked_path(tmp_path, selected_paths):
    pytest.importorskip("zstandard")
    source = tmp_path / "project"
    source.mkdir()
    (source / "first.txt").write_bytes(b"shared file contents")
    os.link(source / "first.txt", source / "second.txt")
    archive = tmp_path / "hardlinks.tar.zst"
    adapter = ArchiveAdapter(RecordingRunner(), platform_name="windows")

    adapter.create(source, archive, selected_paths=selected_paths)

    members = adapter.members(archive)
    validate_archive_members(members)
    assert {(member.name, member.kind) for member in members} == {
        ("project", "directory"), ("project/first.txt", "file"), ("project/second.txt", "file"),
    }
    destination = tmp_path / "restored"
    adapter.extract(archive, destination)
    assert (destination / "project/first.txt").read_bytes() == b"shared file contents"
    assert (destination / "project/second.txt").read_bytes() == b"shared file contents"


@pytest.mark.parametrize("names,strip_components", [
    (("project/A.txt", "project/a.txt"), 0),
    (("project/Dir/first.txt", "project/dir/second.txt"), 1),
    (("project/one/A.txt", "project/two/a.txt"), 2),
    (("project/file.txt", "project/file.txt."), 0),
    (("project/file.txt", "project/file.txt "), 0),
    (("project/file.txt:stream",), 0),
    (("project/NUL.txt",), 0),
])
def test_windows_archive_rejects_aliased_output_names_before_writing(tmp_path, names, strip_components):
    zstandard = pytest.importorskip("zstandard")
    archive = tmp_path / "aliases.tar.zst"
    with (
        archive.open("wb") as raw,
        zstandard.ZstdCompressor().stream_writer(raw, closefd=False) as compressed,
        tarfile.open(fileobj=compressed, mode="w|") as tar,
    ):
        root = tarfile.TarInfo("project")
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for index, name in enumerate(names):
            content = f"payload {index}".encode()
            member = tarfile.TarInfo(name)
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    adapter = ArchiveAdapter(RecordingRunner(), platform_name="windows")
    destination = tmp_path / "restored"

    with pytest.raises(ValueError, match="Windows"):
        adapter.extract(archive, destination, strip_components=strip_components)

    assert not destination.exists()


def test_hauler_adapter_owns_exact_argv(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler", timeout=42)
    store = tmp_path / "store"
    temp = tmp_path / "temp"
    manifest = tmp_path / "manifest.yaml"
    haul = tmp_path / "haul.tar.zst"
    output = tmp_path / "extracted"

    adapter.sync(store, temp, manifest)
    adapter.save(store, temp, haul)
    adapter.load(store, temp, haul)
    adapter.info(store, temp)
    runner.responses.append(result(stdout="[]"))
    adapter.inventory(store, temp)
    runner.responses.append(result(stdout="  -f, --force[=true|false]   Extract without confirmation"))
    adapter.extract("hauler/workspace:latest", store, temp, output)
    adapter.serve(store, temp, tmp_path / "registry", tmp_path / "registry.yaml")

    assert [call[0] for call in runner.calls] == [
        ["/tools/hauler", "store", "sync", "--store", str(store), "--tempdir", str(temp), "--filename", str(manifest)],
        ["/tools/hauler", "store", "save", "--store", str(store), "--tempdir", str(temp), "--filename", str(haul)],
        ["/tools/hauler", "store", "load", "--store", str(store), "--tempdir", str(temp), "--filename", str(haul)],
        ["/tools/hauler", "store", "info", "--store", str(store), "--tempdir", str(temp)],
        [
            "/tools/hauler",
            "store",
            "info",
            "--store",
            str(store),
            "--tempdir",
            str(temp),
            "--output",
            "json",
        ],
        ["/tools/hauler", "store", "extract", "--help"],
        [
            "/tools/hauler",
            "store",
            "extract",
            "--force",
            "--store",
            str(store),
            "--tempdir",
            str(temp),
            "--output",
            str(output),
            "--",
            "hauler/workspace:latest",
        ],
        [
            "/tools/hauler",
            "store",
            "serve",
            "registry",
            "--store",
            str(store),
            "--tempdir",
            str(temp),
            "--directory",
            str(tmp_path / "registry"),
            "--config",
            str(tmp_path / "registry.yaml"),
        ],
    ]
    assert runner.calls[-1][2] is True


def test_standalone_hauler_without_confirmation_flag_probes_only_once(tmp_path):
    runner = RecordingRunner([result(stdout="extract --output string")])
    adapter = HaulerAdapter(runner)
    for name in ("one", "two"):
        adapter.extract(name, tmp_path / "store", tmp_path / "temp", tmp_path / name)
    probe, first, second = [call[0] for call in runner.calls]
    assert probe == ["hauler", "store", "extract", "--help"]
    assert all("--force" not in cmd for cmd in (first, second))
    assert first[-2:] == ["--", "one"] and second[-2:] == ["--", "two"]


def test_hauler_serve_debug_level_is_forwarded_without_shell_framing(tmp_path, monkeypatch):
    monkeypatch.setenv("JAT_HAULER_LOG_LEVEL", "debug")
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    adapter.serve(tmp_path / "store", tmp_path / "temp", tmp_path / "registry", tmp_path / "registry.yaml")
    assert runner.calls[-1][0][:3] == ["/tools/hauler", "--log-level", "debug"]
    assert runner.calls[-1][2] is True


def test_hauler_serve_files_uses_exact_fileserver_argv(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler.exe")
    adapter.serve_files(tmp_path / "store", tmp_path / "temp", tmp_path / "files", port=8080)
    assert runner.calls[-1][0] == [
        "/tools/hauler.exe",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "store",
        "serve",
        "fileserver",
        "--directory",
        str(tmp_path / "files"),
        "--port",
        "8080",
    ]
    assert runner.calls[-1][2] is True


def test_windows_hauler_adapter_adds_local_files_without_files_manifest(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler.exe", platform_name="windows")
    store = tmp_path / "store"
    temp = tmp_path / "temp"
    workspace = tmp_path / "workspace file.tar.zst"
    workspace.write_bytes(b"workspace")
    adapter.sync_files(store, temp, [(workspace, "workspace file.tar.zst")], ["example/image:latest"])

    assert [call[0] for call in runner.calls] == [
        [
            "/tools/hauler.exe",
            "--store",
            str(store),
            "--tempdir",
            str(temp),
            "store",
            "add",
            "file",
            workspace.name,
            "--name",
            "workspace file.tar.zst",
        ],
        [
            "/tools/hauler.exe",
            "--store",
            str(store),
            "--tempdir",
            str(temp),
            "store",
            "add",
            "image",
            "example/image:latest",
            "--local",
        ],
    ]
    assert runner.cwds[0] == workspace.parent


def test_windows_hauler_adapter_rejects_unsafe_relative_payload_names(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler.exe", platform_name="windows")
    store = tmp_path / "store"
    temp = tmp_path / "temp"
    for name in ("bad:name", r"bad\name", "CON", "payload."):
        payload = tmp_path / name
        with pytest.raises(ValueError, match="unsafe Windows payload filename"):
            adapter.sync_files(store, temp, [(payload, "payload")])
    assert runner.calls == []


def test_hauler_sync_accepts_multiple_manifests_with_retries_and_slim_policy(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    adapter.sync(tmp_path / "store", tmp_path / "temp", "base.yaml", "https://example.test/product.yaml", retries=2, exclude_extras=True)
    assert runner.calls[0][0] == [
        "/tools/hauler",
        "store",
        "sync",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "--exclude-extras",
        "--filename",
        "base.yaml",
        "--filename",
        "https://example.test/product.yaml",
        "--retries",
        "2",
    ]


def test_hauler_sync_image_txt_delegates_native_ingestion(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    adapter.sync_image_txt(tmp_path / "store", tmp_path / "temp", ["./images.txt", "https://example.test/images.txt"], retries=4)
    assert runner.calls[0][0] == [
        "/tools/hauler",
        "store",
        "sync",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "--image-txt",
        "./images.txt",
        "--image-txt",
        "https://example.test/images.txt",
        "--retries",
        "4",
    ]
    adapter.sync_image_txt(tmp_path / "store", tmp_path / "temp", [])
    assert len(runner.calls) == 1


def test_hauler_save_chunk_size_and_containerd_are_exact_and_exclusive(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    adapter.save(tmp_path / "store", tmp_path / "temp", tmp_path / "haul.tar.zst", chunk_size="500MB")
    assert runner.calls[0][0] == [
        "/tools/hauler",
        "store",
        "save",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "--filename",
        str(tmp_path / "haul.tar.zst"),
        "--chunk-size",
        "500MB",
    ]
    adapter.save(tmp_path / "store", tmp_path / "temp", tmp_path / "images.tar", containerd=True)
    assert runner.calls[1][0][-1] == "--containerd"
    with pytest.raises(ValueError, match="mutually exclusive"):
        adapter.save(tmp_path / "store", tmp_path / "temp", tmp_path / "x.tar.zst", chunk_size="1G", containerd=True)
    assert len(runner.calls) == 2


def test_hauler_copy_targets_are_passed_through_with_transport_flags(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    adapter.copy(tmp_path / "store", tmp_path / "temp", "registry://registry.example.test", retries=5)
    adapter.copy(tmp_path / "store", tmp_path / "temp", "dir:///tmp/exported", plain_http=True, insecure=True)
    assert [call[0][-1] for call in runner.calls] == [
        "registry://registry.example.test",
        "dir:///tmp/exported",
    ]
    assert runner.calls[0][0][-3:] == ["--retries", "5", "registry://registry.example.test"]
    assert "--plain-http" in runner.calls[1][0] and "--insecure" in runner.calls[1][0]


def test_hauler_windows_image_adds_forward_slim_policy(tmp_path):
    runner = RecordingRunner()
    adapter = HaulerAdapter(runner, executable="/tools/hauler.exe", platform_name="windows")
    adapter.sync_files(tmp_path / "store", tmp_path / "temp", [], ["example/image:latest"], retries=2, exclude_extras=True)
    assert runner.calls[0][0] == [
        "/tools/hauler.exe",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "store",
        "add",
        "image",
        "example/image:latest",
        "--local",
        "--exclude-extras",
        "--retries",
        "2",
    ]


def test_hauler_serve_commands_include_executable_and_optional_log_level(tmp_path, monkeypatch):
    monkeypatch.delenv("JAT_HAULER_LOG_LEVEL", raising=False)
    adapter = HaulerAdapter(RecordingRunner(), executable="/tools/hauler")
    fileserver = adapter.serve_fileserver_command(tmp_path / "store", tmp_path / "temp", tmp_path / "files", 8080)
    registry = adapter.serve_registry_command(
        tmp_path / "store", tmp_path / "temp", tmp_path / "registry", tmp_path / "registry.yaml"
    )
    assert fileserver == [
        "/tools/hauler",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "store",
        "serve",
        "fileserver",
        "--directory",
        str(tmp_path / "files"),
        "--port",
        "8080",
    ]
    assert registry == [
        "/tools/hauler",
        "store",
        "serve",
        "registry",
        "--store",
        str(tmp_path / "store"),
        "--tempdir",
        str(tmp_path / "temp"),
        "--directory",
        str(tmp_path / "registry"),
        "--config",
        str(tmp_path / "registry.yaml"),
    ]
    monkeypatch.setenv("JAT_HAULER_LOG_LEVEL", "debug")
    assert adapter.serve_registry_command(
        tmp_path / "store", tmp_path / "temp", tmp_path / "registry", tmp_path / "registry.yaml"
    )[:3] == ["/tools/hauler", "--log-level", "debug"]


def test_hauler_long_operations_stream_progress_when_a_sink_is_attached(tmp_path):
    class StreamingRunner(RecordingRunner):
        def run(self, argv, timeout=None, foreground=False, secrets=(), cwd=None, on_line=None, env=None):
            self.calls.append((argv, timeout, foreground, secrets))
            self.environments.append(env)
            if on_line is not None:
                on_line("transferring blob 1/2")
            return result(argv=argv)

    sink_lines = []
    adapter = HaulerAdapter(StreamingRunner(), executable="/tools/hauler", progress=sink_lines.append)
    adapter.sync(tmp_path / "store", tmp_path / "temp", "manifest.yaml")
    assert sink_lines == ["transferring blob 1/2"]

    quiet = HaulerAdapter(RecordingRunner(), executable="/tools/hauler")
    quiet.sync(tmp_path / "store", tmp_path / "temp", "manifest.yaml")
    assert all(sink is None for sink in quiet.runner.line_sinks)

def test_hauler_v21_inventory_manifest_policy_and_hostile_environment(tmp_path, monkeypatch):
    digest = "sha256:" + "a" * 64
    runner = RecordingRunner(
        [
            result(
                stdout=(
                    f'{{"store-id":"store-123","artifacts":[{{"reference":"ghcr.io/acme/api:v1",'
                    f'"type":"image","platform":"linux/amd64","digest":"{digest}","layers":7,"size":23}}]}}'
                )
            )
        ]
    )
    monkeypatch.setenv("HAULER_IGNORE_ERRORS", "true")
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    store, temp, output = tmp_path / "store", tmp_path / "temp", tmp_path / "hauler-manifest.yaml"
    assert adapter.inventory(store, temp) == [
        {
            "Reference": "ghcr.io/acme/api:v1",
            "Type": "image",
            "Platform": "linux/amd64",
            "Digest": digest,
            "Layers": 7,
            "Size": 23,
        }
    ]
    assert adapter.store_id == "store-123"
    adapter.create_manifest(store, temp, output)
    adapter.sync_image_txt(
        store,
        temp,
        ["./images.txt"],
        retries=4,
        concurrency=8,
        ca_file=tmp_path / "ca.pem",
        platform="linux/amd64",
    )
    assert runner.calls[1][0] == [
        "/tools/hauler",
        "store",
        "create",
        "manifest",
        "--store",
        str(store),
        "--tempdir",
        str(temp),
        "--output",
        str(output),
    ]
    assert runner.calls[2][0][-10:] == [
        "--platform",
        "linux/amd64",
        "--image-txt",
        "./images.txt",
        "--retries",
        "4",
        "--concurrency",
        "8",
        "--ca-file",
        str(tmp_path / "ca.pem"),
    ]
    assert all("HAULER_IGNORE_ERRORS" not in environment for environment in runner.environments)


def test_hauler_inventory_check_and_tls_policy_are_fail_closed(tmp_path):
    runner = RecordingRunner([result(stdout='{"store-id":"store-456","artifacts":[]}'), result()])
    adapter = HaulerAdapter(runner, executable="/tools/hauler")
    adapter.inventory(tmp_path / "store", tmp_path / "temp", check=True)
    assert "--check" in runner.calls[0][0]
    adapter.sync_image_txt(
        tmp_path / "store",
        tmp_path / "temp",
        ["./images.txt"],
        insecure_skip_tls_verify=True,
    )
    assert "--insecure-skip-tls-verify" in runner.calls[1][0]
    with pytest.raises(ValueError, match="mutually exclusive"):
        adapter.sync_image_txt(
            tmp_path / "store",
            tmp_path / "temp",
            ["./images.txt"],
            ca_file=tmp_path / "ca.pem",
            insecure_skip_tls_verify=True,
        )


def test_hauler_inventory_accepts_legacy_v20_array_shape(tmp_path):
    digest = "sha256:" + "a" * 64
    runner = RecordingRunner(
        [result(stdout=f'[{{"Reference":"ghcr.io/acme/api:v1","Type":"image","Digest":"{digest}"}}]')]
    )
    adapter = HaulerAdapter(runner, executable="/tools/hauler")

    inventory = adapter.inventory(tmp_path / "store", tmp_path / "temp")

    assert inventory == [{"Reference": "ghcr.io/acme/api:v1", "Type": "image", "Digest": digest}]
    assert adapter.store_id is None


@pytest.mark.parametrize("endpoint", ["registry", "files"])
def test_foreground_hauler_server_outlives_acquisition_timeout(tmp_path, endpoint):
    class SleepingProcessRunner(ProcessRunner):
        def run(self, argv, **options):
            return super().run([sys.executable, "-c", "import time; time.sleep(0.1)"], **options)

    adapter = HaulerAdapter(SleepingProcessRunner(), timeout=0.01)
    if endpoint == "registry":
        completed = adapter.serve(tmp_path / "store", tmp_path / "temp", tmp_path / "directory", tmp_path / "config")
    else:
        completed = adapter.serve_files(tmp_path / "store", tmp_path / "temp", tmp_path / "directory")
    assert completed.success
    assert not completed.timed_out
    with pytest.raises(RuntimeError, match="timed out"):
        adapter.load(tmp_path / "store", tmp_path / "temp", tmp_path / "haul")
