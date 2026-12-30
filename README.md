# JATT

JATT (Josh-All-The-Things)

Package a workspace and its dependencies into a portable **software capability
capsule**. The resulting archive, called a **haul**, can include container
images, Helm charts, files, a Homebrew recovery export, and the environment
your code needs to run. JATT uses
[Hauler](https://github.com/hauler-dev/hauler) v2.2.0 to store, transfer, and
serve the contents.

Run JATT as a standalone Python command (`jat`), as an [RCC](#why-rcc) robot,
or from a self-contained RCC bundle.

## Inspiration

Andy Clemenko ([@clemenko](https://github.com/clemenko)) inspired JATT with his
[Hauler video](https://youtu.be/Wu6oWNZmVK4) and
[`hauler_all_the_things.sh`](https://github.com/clemenko/rke_airgap_install/blob/main/hauler_all_the_things.sh)
script. His [Rancher air-gap guide](https://github.com/clemenko/rke_airgap_install)
shows how to pack the charts, images, and files for an entire install into one
haul. JATT extends that idea to a workspace and the runtime that runs it.

## How Josh Room uses JATT

When I switch machines mid-task, I want my uncommitted changes to come with me.
That's why [Josh Room](https://github.com/joshyorko/josh-room) uses JATT to
[pack and restore the workspace](https://github.com/joshyorko/josh-room/blob/main/src/josh_room/jat.py#L573-L630).
Josh Room handles encryption and storage for saved Rooms.

For a one-off copy, open **JAT Tools** in the Josh Room sidebar in VS Code.
Choose **Pack Folder into JAT**, copy the haul to the other machine and choose
**Restore Workspace** there. You don't need a storage account.

## Why RCC?

[RCC (Repeatable, Contained Code)](https://github.com/joshyorko/rcc) is a
single executable that runs automation without requiring a system Python
installation. You can use it in two ways with JATT.

- **Run JATT locally.** RCC reads [`robot.yaml`](robot.yaml) to find the task
  and its dependencies. It builds the environment once and caches it in
  Holotree so later runs can reuse it.
- **Move a robot to another machine.** Add `--rcc-environment required` to
  `jat build` to include the robot's environment as a platform-specific RCC
  Environment Artifact (`.rcca`). On a compatible machine with RCC installed,
  `jat restore` verifies that the robot can use the saved interpreter and
  packages without rebuilding the environment.

You can package and serve files, images, and charts without RCC.
See the [RCC quickstart](https://github.com/joshyorko/rcc/blob/main/docs/quickstart.md)
to run your first task or [JATT's artifact guide](docs/environment-artifact-lifecycle.md)
for details on verification.

## Upstream bug reports and fixes

JATT's agents use [the upstream-contribution skill](.agents/skills/upstream-contribution/SKILL.md)
when a reproducible defect belongs to Hauler, Josh's RCC fork, or another
dependency. The workflow routes evidence to the real upstream maintainer,
deduplicates issues, proposes a focused upstream fix when permitted, and tracks
the fix until JATT consumes and verifies it. JATT integration bugs stay in this
repository. This is an agent contribution workflow, **not** a background service
or new `jat` CLI command.

## What It Does

```text
Capture -> Inspect -> Project / Move

Project:
  Restore the workspace
  Extract one artifact
  Serve files, serve OCI, or serve both
  Export images for containerd

Move:
  Copy / seed a registry or directory
```

- `build`: capture a folder plus optional Homebrew recovery, local Docker
  images, native `images.txt` lists, and advanced Hauler manifests into one
  capsule (optionally chunked, with a bounded retry policy for retry-capable
  transfers).
- `inspect`: list everything inside a capsule — normalized inventory plus
  identified JATT anchors — without restoring anything.
- `extract`: pull one selected reference out of a capsule safely.
- `restore`: opinionated workspace reconstruction: rebuilds only the JATT-owned
  workspace / Brew / RCC anchors and ignores unrelated extra content.
- `serve`: expose capsule content as `auto` (compatible default), `files`,
  `registry`, or `both` concurrently.
- `export`: materialize the capsule's images as a containerd-compatible archive.
- `copy`: seed an external Hauler target (`registry://...`, `dir://...`).
- Interactive mode: run with no arguments and choose build, restore, or serve.

Every command accepts `--json` and emits a stable machine receipt
(`format_version` 1 for the classic build/restore/serve/doctor receipts; 2 when
structured multi-output details such as inventory, chunk sets, endpoints, or
transfer policy are present). Receipts never contain credentials.

The generated haul is the portable payload. The RCC bundle contains the tool and
its RCC-managed runtime; it is not the haul itself.

## Runtime platforms

JATT builds one shared environment per platform for the CLI and Josh Room.
Edit `conda.yaml` and run `rcc task script -r robot.yaml -- python scripts/sync_runtime.py`
to update the hook fingerprint and generated Windows input. Regenerate the
Linux x86-64 freeze after an input change. Native jobs generate the other
freezes. The RCC hooks install Hauler, age, Restic and its separate checked
reader/writer on Linux x86-64, Linux ARM64 (`aarch64`), and Windows x64.
Ordinary standalone JATT use still requires no RCC installation.
Linux ARM64 resolves the native dependencies in `conda.yaml` and selects the
[upstream Linux ARM64 Hauler archive](https://github.com/hauler-dev/hauler/releases/tag/v2.2.0).

The checksum-pinned RCC runtime and filtered candidate builders select native
RCC binaries for all three platforms. The hosted ARM64 lane generates a native
freeze from `conda.yaml` and builds the release artifact from that freeze.
The release verifier reads the immutable assets and runs the Linux ARM64
artifact on a native runner.

## Build a verified RCC Environment Artifact

Build the canonical JATT runtime artifact with the checksum-pinned Josh RCC
v18.20.2 release. The builder uses separate producer and fresh-verifier homes,
publishes and exports with RCC's Environment Artifact commands, makes the
producer unavailable, and proves fresh acquire, no-build resolution, env exec,
and a second warm execution. Its receipt binds the exact JATT commit and RCC
release source/asset/checksum to the artifact/specification identities and
archive hash/size. The Hauler check runs through the acquired environment's
Python and requires Hauler and Python below its `CONDA_PREFIX`, so host tools
cannot satisfy the proof. RCC lifecycle adoption, deferred capabilities, and
the official RCC v21.3.0 comparison are documented in
[`docs/environment-artifact-lifecycle.md`](docs/environment-artifact-lifecycle.md).

The Actions workflow builds candidate runtimes on relevant pushes and pull
requests without publishing them. Publication requires a manual dispatch from
`main` with the exact current `source_sha`; the workflow checks that both the
checkout and `origin/main` match that SHA before it publishes. The next runtime
targets `v0.1.26-jat-runtime` with Linux x86-64, Linux ARM64, and Windows x64
freeze, archive, receipt, provenance, and checksum assets.

```bash
scripts/build_environment_artifact.sh \
  --output dist/jat-runtime.rcca \
  --receipt dist/jat-runtime.json
```

Both outputs are create-only. The format-version 3 receipt binds RCC's artifact,
specification, and legacy blueprint identities to the exact JATT commit, RCC
source/binary checksum, Hauler release, platform, archive SHA-256/size, and
fresh-acquire/no-build/Hauler/warm-provider proofs. `verified_shared_runtime`
binds the acquired tool hashes, Python dependencies, Restic protocols and
Linux checked-import archive. `verified_hauler.command`
remains the logical `hauler version` operation; `verified_hauler.launcher`
records the Python boundary used to prove it without a host Hauler. The publisher
rejects v2 receipts and emits the v3 receipt media type; the `.rcca` identity
and RCC artifact archive format are unchanged.
RCC owns environment inventory and materialization; JATT does not export or
import raw Holotree state.

Publish the verified outputs with the token exported by your shell:

```bash
scripts/publish_environment_artifact.sh
```

The publisher validates the receipt and `.rcca`, derives a content-specific tag,
logs into GHCR through stdin, publishes both layers, reads the manifest back,
and prints the immutable `repository@sha256:...` reference. Override paths or
the target with `--archive`, `--receipt`, `--repository`, and `--username`.

## Build the RCC Bundle

Run this from the `josh-all-the-things` robot directory:

```bash
rcc robot bundle \
  --robot robot.yaml \
  --output ../josh-all-the-things-bundle.py
```

The output path must be outside this robot directory so a previous bundle is not
included in the next bundle.

## Run the RCC Bundle

Run the interactive wizard:

```bash
rcc robot run-from-bundle ../josh-all-the-things-bundle.py \
  --task JAT \
  --interactive \
  --silent
```

Run a non-interactive operation by passing arguments after the task command is
not supported by `run-from-bundle`. Use the interactive wizard, run the local
robot, or unpack the bundle and invoke the standalone script directly.

To inject environment variables from an RCC environment file:

```bash
rcc robot run-from-bundle ../josh-all-the-things-bundle.py \
  --task JAT \
  --environment "$PWD/env.json" \
  --interactive \
  --silent
```

## Unpack the RCC Bundle

Extract the robot source from the bundle:

```bash
rcc robot unpack \
  --bundle ./josh-all-the-things-bundle.py \
  --output ./josh-all-the-things-unpacked
```

Use `--force` only when intentionally overwriting an existing output directory:

```bash
rcc robot unpack \
  --bundle ./josh-all-the-things-bundle.py \
  --output ./josh-all-the-things-unpacked \
  --force
```

`unpack` extracts the robot code. Run the bundle with `run-from-bundle` when you
want RCC to recreate and manage the bundled environment.

## Run the Robot from Source

From the robot directory, first verify that RCC can resolve its environment:

```bash
ROBOCORP_HOME="$PWD/.rcc_home" rcc ht vars -r robot.yaml
```

Run the interactive task:

```bash
ROBOCORP_HOME="$PWD/.rcc_home" rcc run \
  -r robot.yaml \
  -t JAT \
  --interactive
```

With an environment file:

```bash
ROBOCORP_HOME="$PWD/.rcc_home" rcc run \
  -r robot.yaml \
  -t JAT \
  -e env.json \
  --interactive
```

## Use It Standalone

From the source tree or an unpacked bundle:

```bash
rcc task script -r robot.yaml -- ./jat
```

RCC provides the pinned Python runtime and runs the dependency bootstrap before
the command. The legacy Bash filename is retained only as a thin compatibility
shim that delegates to `jat`; it owns no orchestration.

Show the command summary:

```bash
rcc task script -r robot.yaml -- ./jat --help
```

### Build a Folder-Only Haul

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --brew /path/to/homebrew-recovery \
  --output ./folder-haul.tar.zst
```

The output file must not already exist and must be outside the workspace and
any Homebrew recovery directory being captured.

### Build with Selected Local Images

Each image must already exist in the local Docker daemon:

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --image ghcr.io/example/api:latest \
  --image docker.io/library/postgres:17 \
  --output ./folder-and-images-haul.tar.zst
```

### Build with All Tagged Local Images

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --all-images \
  --output ./everything-haul.tar.zst
```

`--all-images` cannot be combined with `--image`. If Docker is unavailable,
`--all-images` falls back to a folder-only haul; explicit `--image` requests
fail instead of silently omitting an image.

### Build with a Homebrew Recovery Directory

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --brew /path/to/homebrew-recovery \
  --output ./folder-and-brew-haul.tar.zst
```

`--brew` accepts a Homebrew recovery export directory, not an arbitrary
directory. It must contain a readable regular `Brewfile`, for example:

```bash
mkdir -p ./homebrew-recovery
brew bundle dump --force --file ./homebrew-recovery/Brewfile
```

The haul stores that export as a top-level `homebrew-recovery.tar.zst` artifact.

### Compose with Saved Recovery Components

When the workspace is already materialized and recovery components were saved
separately, reuse their exact archive files instead of capturing the current
Homebrew or RCC environment again:

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/materialized-workspace \
  --brew-archive /path/to/saved-homebrew-recovery.tar.zst \
  --rcc-archive /path/to/saved-environment.rcca \
  --rcc-metadata /path/to/saved-environment.json \
  --hauler-archive /path/to/saved-hauler-content.tar.zst \
  --output ./portable-haul.tar.zst
```

The RCC archive and its JSON metadata must be supplied together. JATT verifies
the archive size and SHA-256, then asks RCC to verify the saved artifact,
specification, and platform in a temporary private runtime home. This mode
requires RCC but does not publish or export a replacement artifact. The saved
robot path must exist in the materialized workspace. Saved Homebrew archives
must pass JATT archive safety checks and contain a readable `Brewfile`. `--brew`
and `--brew-archive` are mutually exclusive; saved RCC inputs cannot be
combined with RCC capture options. A saved Hauler archive is loaded into the
owned native Hauler store and its exact inventory identities must survive
composition. It cannot be combined with image or Hauler manifest inputs, and it
must not contain JATT-reserved workspace, Brew, or RCC anchors.
Each supplied archive has an 8 GiB input-copy limit, enforced before native
processing and while copying. RCCA acquisition additionally requires an archive
of at most 2 GiB and bounded canonical metadata; saved JSON metadata is limited
to 1 MiB.

### Restore the Folder

The destination must either not exist or be an empty directory:

```bash
rcc task script -r robot.yaml -- ./jat restore \
  --haul ./everything-haul.tar.zst \
  --destination ./restored
```

Restore uses separate reserved directories: workspace contents go below
`./restored/workspace/`, while a Homebrew recovery export goes below
`./restored/homebrew-recovery/`. This prevents a workspace directory named
`homebrew-recovery` from colliding with the recovery export.

### Serve Included Images

```bash
rcc task script -r robot.yaml -- ./jat serve \
  --haul ./everything-haul.tar.zst --mode registry --registry-port 5000
```

This foreground command serves a temporary, read-only OCI registry on port
`5000`. In another terminal:

```bash
curl http://127.0.0.1:5000/v2/_catalog
curl http://127.0.0.1:5000/v2/REPOSITORY/tags/list
docker pull 127.0.0.1:5000/REPOSITORY:TAG
```

The temporary store is deleted when the command exits.

### Build with an images.txt List

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --images-file ./images.txt \
  --output ./images-list-haul.tar.zst
```

`--images-file` is repeatable and accepts local paths or HTTP(S) URLs. The list
is consumed by Hauler's native `store sync --image-txt`; each listed image is
acquired through Hauler's normal remote pull path (with its retry and
signature/referrer behavior). Lines starting with `#` and blank lines are
Hauler's business, not JATT's: JATT never parses the list itself.

### Build with Hauler Manifests (Advanced Composition)

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --hauler-manifest ./airgap.yaml \
  --hauler-manifest https://example.test/product.yaml \
  --output ./composed-haul.tar.zst
```

Hauler manifests are the **advanced declarative composition boundary**. Simple
JATT flags cover common use; users and agents who need rich Hauler behavior
express it in Hauler's own manifest model instead of a parallel JATT DSL.

JATT commonly composes `Files`, `Images`, and `Charts` manifests. The pinned
Hauler v2.2.0 also supports additional native content kinds. Remote
manifests must use remote payload URLs; JATT does not enable Hauler's
`--trust-remote-manifests` escape hatch. (Hauler also has a separate product/collection
acquisition path via `store sync --products`; that is a different mechanism and
is not part of `--hauler-manifest`.)

JATT syncs your manifests into the same store as its core anchors. Your manifest
paths are passed to Hauler exactly as you provide them — Hauler resolves chart
`valuesFiles` relative to the manifest file, so JATT never relocates or rewrites
your manifests. JATT's anchors are reserved: if user-provided content replaces or
duplicates a reserved anchor reference (`joshs-all-the-things-workspace.tar.zst`,
`homebrew-recovery.tar.zst`, `rcc-environment.rcca`,
`rcc-environment-metadata.json`), the build fails instead of producing a capsule
that cannot restore the intended workspace.

### Bootstrap a Registry-Backed Hauler Manifest

Use `jat manifest` to create a Hauler-authored acquisition recipe before sealing
a capsule:

```bash
./jat manifest \
  --image ghcr.io/acme/api:v1.4.2 \
  --image ghcr.io/acme/worker:v1.4.2 \
  --concurrency 8 \
  --output ./hauler-manifest.yaml \
  --json
```

Images are acquired through Hauler's native registry sync (including its auth,
signature verification, extras/referrers, and concurrency behavior). The output
is create-only. The format-v2 receipt records its SHA-256, store identity when
available, and resolved inventory digests; those digests describe this run and
do not make mutable tags immutable. Use the generated manifest with
`jat build --folder ./project --hauler-manifest ./hauler-manifest.yaml
--output ./project-jat.tar.zst`.

For a local-only Docker image, publishing must be explicitly authorized and
requires a registry prefix:

```bash
./jat manifest --image api:dev --registry-prefix ghcr.io/acme \
  --publish-local --output ./hauler-manifest.yaml
```

JATT asks Hauler to add/rewrite and push through existing Docker/Hauler
credentials, then creates a **fresh store** and pulls the published remote ref
before generating the final manifest. Without `--publish-local`, JATT never
pushes local images. JATT does not accept credentials; configure Docker,
Podman/`REGISTRY_AUTH_FILE`, credential helpers, or `hauler login` directly.
The pinned Hauler supports `--plain-http` for registry copy, and automatically
uses HTTP for loopback registry pulls. Manifest operations with
`--plain-http` are therefore limited to loopback registry references; JATT
rejects non-loopback references and `--images-file` combinations before any
registry operation. The flag does not enable plain HTTP for arbitrary
non-loopback sync targets.
`--ca-file` supports remote acquisition only. JATT rejects it for local image
publication because the current JATT publication contract cannot apply a custom CA file to registry copy.
`--ca-file` and the visually explicit `--insecure-skip-tls-verify` are mutually
exclusive; `--check` requests Hauler's more expensive full store integrity
check. Receipts never contain CA contents or credentials.

### Slim Acquisition and Transfer Retries

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --images-file ./images.txt \
  --exclude-extras \
  --retries 2 \
  --output ./slim-haul.tar.zst
```

- By default remote image/chart acquisition keeps Hauler's associated extras:
  cosign signatures, attestations, SBOMs, and OCI referrers.
- `--exclude-extras` is an explicit opt-out for smaller/slimmer acquisition.
- `--retries` is an optional integer `>= 1`. When omitted, Hauler retains its
  manifest/environment/default retry precedence. An explicit JATT value wins.
  It describes transfer retries only and does not retry signature verification
  failures. JATT has no best-effort/ignore-errors mode; a failed transfer fails.

### Build a Chunked Haul

```bash
rcc task script -r robot.yaml -- ./jat build \
  --folder /path/to/folder \
  --chunk-size 500MB \
  --output ./chunked-haul.tar.zst
```

The pinned Hauler names new chunk files `<output>.001`, `<output>.002`, and so on
(`chunked-haul.tar.zst.001`, ...). JATT promotes all chunks atomically and reports
each path, size, and SHA-256. Existing v2.0.3 underscore chunk entrypoints
(`<base>_0<ext>`) remain discoverable for loading where Hauler supports them.
Chunked output must be a `.tar` or `.tar.zst` archive name, since Hauler cannot
reload other chunk containers. Hauler's binary size units are positive byte
counts with an optional `K`, `KB`, `M`, `MB`, `G`, `GB`, `T`, or `TB` suffix
(binary multiples; e.g. `500M`, `1G`, `500MB`, `1048576`). Chunking and
containerd export are mutually exclusive.

Hauler stores are ephemeral and JATT-owned. Do not hand a store containing
multiple digest entries for the same repository to an older Hauler and write it
back: that downgrade can lose inventory entries.

### Inspect a Capsule

```bash
rcc task script -r robot.yaml -- ./jat inspect \
  --haul ./everything-haul.tar.zst
rcc task script -r robot.yaml -- ./jat inspect --haul ./everything-haul.tar.zst --json
```

Inspect loads the haul into an owned temporary store and reports a normalized
content list (reference, type, platform, digest, size, plus bounded extra
metadata) and which known JATT anchors are present (workspace, Brew recovery,
RCC Environment Artifact + metadata). Arbitrary files, images, charts, and
referrers are visible, never rejected, and nothing is restored to disk.

### Extract One Reference

```bash
rcc task script -r robot.yaml -- ./jat extract \
  --haul ./everything-haul.tar.zst \
  --reference hauler/rcc-environment.rcca:latest \
  --destination ./out
```

Extract is the generic content projection: one selected reference, into a
create-only destination. Missing or ambiguous references are rejected with the
known references listed, and the JSON receipt records the outputs with path,
size, and SHA-256. `restore` remains the opinionated workspace reconstruction.

### Serve Modes

```bash
rcc task script -r robot.yaml -- ./jat serve --haul ./everything-haul.tar.zst --mode auto
rcc task script -r robot.yaml -- ./jat serve --haul ./everything-haul.tar.zst --mode files
rcc task script -r robot.yaml -- ./jat serve --haul ./everything-haul.tar.zst --mode registry
rcc task script -r robot.yaml -- ./jat serve --haul ./everything-haul.tar.zst --mode both
```

- `auto` (default) selects the fileserver for files-only capsules and the
  read-only registry otherwise. Ports default to automatic selection.
- `files` explicitly exposes file artifacts even when the capsule is mixed with
  OCI images/charts.
- `registry` explicitly exposes the OCI store.
- `both` runs the fileserver and registry concurrently from the same loaded
  capsule. JATT supervises both children: Ctrl-C/cancellation stops both, a
  failing child stops its sibling and fails the operation, and no Hauler
  processes are left behind.

Ports: `--fileserver-port` and `--registry-port` accept `0` (automatic, default)
or an explicit port (no fallback on conflict). Both connection URLs use
`127.0.0.1`, but the pinned Hauler fileserver listens on all interfaces; its
receipt reports `all-interfaces`. The registry binds loopback and reports
`loopback`. A localhost connection URL does not make the fileserver private.
JATT verifies each actual listener belongs to its Hauler child before readiness.

All modes work with unpatched Hauler v2.1.1. The proposed optional upstream
`--host` feature is independent of dynamic ports and is not required.
See the [binding contract](docs/serve-startup.md#hauler-binding-contract).

Use `--startup-file /existing/directory/ready.json` for an atomic JSON receipt
published while the foreground process is alive, after the actual endpoints
are ready. The path must not already exist. Consumers must watch both this
file and process exit. See the [startup contract](docs/serve-startup.md).

### Export Images for containerd

```bash
rcc task script -r robot.yaml -- ./jat export \
  --haul ./everything-haul.tar.zst \
  --format containerd \
  --output ./images.tar
```

This loads the capsule into an owned store and delegates to Hauler's
`store save --containerd`. No temporary registry is required. The output is
promoted atomically and the receipt records path, size, and SHA-256.

### Copy / Seed an External Target

```bash
rcc task script -r robot.yaml -- ./jat copy \
  --haul ./everything-haul.tar.zst \
  --to registry://registry.example.test
rcc task script -r robot.yaml -- ./jat copy \
  --haul ./everything-haul.tar.zst \
  --to "dir:///path/to/exported"
```

Registry targets (`registry://`, `reg://`, `oci://`) are remote artifact
transfers: Hauler retries each artifact push per `--retries`, and Hauler's
normal auth/config/environment contract (`hauler login`, `--plain-http`,
`--insecure`) applies. JATT never stores or prints credentials: targets that
embed credentials in their userinfo or query/fragment components are rejected,
and any credential echo is redacted from diagnostics. Remote capture sources
(`--images-file`, `--hauler-manifest` URLs) are held to the same standard.
Directory targets (`dir://`, `directory://`) are a local projection, not a
network transfer: the receipt reports `effective_retries: 1` for them (Hauler's
directory branch does not retry), and the projection is staged next to the
destination and promoted only after Hauler succeeds, so a failure never leaves
a partial target. Because Hauler replaces same-named artifacts inside the
target, the destination must be a create-only path or an empty directory (never
`/`), so an unrelated file can never be overwritten. Unsupported schemes are
rejected explicitly.

## Use Hauler Directly for Additional Operations

The wrapper covers the safe build, restore, and temporary-registry workflows.
Use Hauler directly when you need a persistent store, a LAN fileserver, custom
ports, or a permanent registry.

### Load a Haul into a Persistent Store

```bash
mkdir -p ./store ./hauler-tmp
hauler store load \
  --store ./store \
  --tempdir ./hauler-tmp \
  --filename ./everything-haul.tar.zst
```

Inspect it:

```bash
hauler store info --store ./store
hauler store info --store ./store --output json
hauler store info --store ./store --type image
hauler store info --store ./store --type file
```

### Serve File Artifacts on the LAN

```bash
hauler store serve fileserver \
  --store ./store \
  --directory ./fileserver \
  --port 8080
```

Hauler listens on all interfaces. From another device on the same network, open:

```text
http://BLUEFIN_IP:8080/
```

If Bluefin's firewall blocks the connection, open the port on the Bluefin host:

```bash
sudo firewall-cmd --add-port=8080/tcp
```

This serves Hauler `Files` artifacts. Use the registry server for container
images.

### Serve Images from a Persistent Store

```bash
hauler store serve registry \
  --store ./store \
  --directory ./registry \
  --port 5000 \
  --readonly
```

The registry is then reachable locally at `127.0.0.1:5000` and from the LAN at
`BLUEFIN_IP:5000`, subject to the host firewall and container networking.

### Extract the Workspace Artifact Manually

```bash
mkdir -p ./extracted
hauler store extract \
  hauler/joshs-all-the-things-workspace.tar.zst:latest \
  --store ./store \
  --output ./extracted
```

The extracted file is
`joshs-all-the-things-workspace.tar.zst`. The wrapper's `restore` command also
validates its paths and top-level layout before extraction, so prefer the wrapper
unless you specifically need the raw artifact.

### Copy Store Contents Elsewhere

Copy artifacts into a directory:

```bash
hauler store copy \
  --store ./store \
  directory://"$PWD/exported"
```

Push images to an OCI registry:

```bash
hauler store copy \
  --store ./store \
  registry://registry.example.com
```

Use Hauler's `--plain-http` or `--insecure` flags only when the destination
requires them and you understand the transport tradeoff.

## Working Directory and Temporary Data

- Temporary work is staged adjacent to the final output or restore destination
  so promotion remains on one filesystem.
- Temporary data is removed after a successful or failed command.
- Set `JAT_RUN_DIR=/path/to/workdir` when an RCC launcher cannot preserve the
  directory from which you invoked the task.
- Build and restore operations do not overwrite existing output files or
  non-empty destinations.

## Development Notes

- `src/jat/` is the shared Python service implementation.
- `tasks.py` contains thin typed `robocorp.tasks` entrypoints.
- `robot.yaml` exposes `Build`, `Restore`, `Serve`, `JAT`, and devTask `Doctor`.
- `conda.yaml` defines the contained runtime and installs the pinned official
  Hauler release through RCC's `rccPostInstall` hook before the environment is
  frozen. Homebrew is not part of normal JATT execution; `--brew` is only a
  data payload option.

### Explicit filtered workspace capture

JATT does not read `.gitignore` or `.josh-roomignore`. A caller can explicitly select
source-only capture without changing or copying its source tree:

```sh
jat build --folder ./project --output ../project.haul --capture-mode source-only \
  --workspace-exclude .venv --workspace-exclude 'build output' --dry-run --json
# Review the selection, then repeat without --dry-run to create the capsule.
```

`--workspace-exclude` is repeatable. Each rule is a **literal normalized relative
POSIX path**: an exact entry and all its descendants are omitted. Spaces and glob
characters are literal; no wildcard, negation, shell, or gitignore syntax is
interpreted. Absolute paths, backslashes, drive prefixes, control characters,
empty components, `.` and `..` components are rejected. Duplicate rules are
removed and sorted; all rules are additive, so their order has no effect.
There are at most 10,000 rules of at most 4,096 characters each.

The default `full-repository` mode retains the existing capture behavior.
`source-only` additionally excludes every entry named `.git` at every depth,
including worktree pointer files, without following or changing those pointers.
Other worktree directories are included unless explicitly excluded. Excluded
Git history, staging state, and worktree files **cannot be recovered** from the
capsule. JATT validates archive safety; it does not promise relocatable Git
worktrees even in full-repository mode.

Filtered capture preserves the selected file bytes and applies selection before
archiving. Retained unsafe links, links to excluded targets, unsupported entry
types, and invalid archive paths still fail. Its output must be outside the
selected workspace. Dry-run does not create an output or invoke Hauler; it reports
coverage separately from sample truncation, with at most 100 sample paths per
category. Cancellation, unreadable subtrees, and the one-million-entry or 30-second scan limit
produce an unsuccessful, explicitly incomplete result. Dry-run is a preview;
Build scans again rather than trusting a previous preview.

Filtered capsules include `jat-workspace-capture-policy.json` as an independently
inspectable Hauler file, recording version 1 policy, the complete literal rules,
policy digest, selection counts and bounded samples. Receipts contain a bounded
summary. Paths are relative to the selected workspace, never host absolute paths.
The canonical `BuildRequest` and RCC JSON task input use `workspace_exclusions`,
`capture_mode`, and `dry_run` with identical semantics. Integrators can check
`jat.models.WORKSPACE_CAPTURE_POLICY_VERSION == 1`; Room must expand its own
ignore matching into literal exclusion roots and cannot assume an older installed
JATT runtime supports this contract.

#### Self-contained review candidate

The `Filtered JAT source candidate` workflow runs only on pushes to the draft
feature branch and has read-only repository permissions. It does not publish a
release or update runtime pins. It derives a separate RCC environment from the
tracked platform contract, embeds the exact committed JATT source and thin task
bridge inside that environment, and records per-file source hashes.

`python scripts/build_filtered_candidate.py --rcc /path/to/pinned/rcc --output /new/candidate/directory`
produces `jat-filtered-candidate.rcca` and `candidate-receipt.json`. Qualification
acquires the export into a fresh RCC home, makes the producer and source snapshot
unavailable, clears external `PYTHONPATH`, verifies every embedded source hash,
and proves filtered capture and byte-exact restore from the artifact. The task
bridge is installed as `jat/candidate_tasks.py`; `_candidate.json` identifies the
source commit. These artifacts are review candidates, not release approval.
