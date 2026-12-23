#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
schema="$root/docs/environment-artifact-receipt.schema.json"
archive="$root/dist/jat-runtime.rcca"
receipt="$root/dist/jat-runtime.json"
repository="ghcr.io/joshyorko/josh-all-the-things-jat-runtime"
username="${GITHUB_ACTOR:-joshyorko}"
while (($#)); do
  case "$1" in
    --archive) archive=$(realpath -- "$2"); shift 2;;
    --receipt) receipt=$(realpath -- "$2"); shift 2;;
    --repository) repository=$2; shift 2;;
    --username) username=$2; shift 2;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2;;
  esac
done
: "${GITHUB_TOKEN:?GITHUB_TOKEN must be exported before publishing}"
command -v jq >/dev/null
command -v oras >/dev/null
[[ -f $archive && -f $receipt ]] || { printf 'Verified JAT artifact and receipt are required.\n' >&2; exit 2; }
[[ -f $schema ]] || { printf 'Receipt schema is required: %s\n' "$schema" >&2; exit 2; }
expected_rcc_version=$(jq -er '.properties.rcc_version.const' "$schema")
platform=$(jq -er '.platform' "$receipt")
rcc_source_repository=$(jq -er '.source.repository' "$root/runtime/rcc.json")
rcc_source_tag=$(jq -er '.source.tag' "$root/runtime/rcc.json")
rcc_source_commit=$(jq -er '.source.commit' "$root/runtime/rcc.json")
rcc_asset=$(jq -er --arg platform "$platform" '.platforms[$platform].asset' "$root/runtime/rcc.json")
rcc_sha256=$(jq -er --arg platform "$platform" '.platforms[$platform].sha256' "$root/runtime/rcc.json")
expected_hauler_version=$(jq -er '.hauler.version' "$root/runtime/hauler.json")
jat_source_sha=$(git -C "$root" rev-parse HEAD)
case "$platform" in
  linux_amd64|linux_arm64|windows_amd64) ;;
  *) printf 'Unsupported JAT artifact platform: %s\n' "$platform" >&2; exit 2;;
esac
archive_filename=$(basename -- "$archive")
receipt_filename=$(basename -- "$receipt")
[[ $archive_filename != "$receipt_filename" ]] || { printf 'Archive and receipt filenames must differ.\n' >&2; exit 2; }
hauler_launcher=$(jq -er '
  .properties.verified_hauler.properties.launcher.const
  | select(type == "array" and length == 4 and .[0] == "python" and .[1] == "-c" and (.[2] | type == "string"))
  | .[2]
' "$schema")
jq -e --arg hauler_launcher "$hauler_launcher" \
  --arg expected_rcc_version "$expected_rcc_version" --arg platform "$platform" --arg archive_filename "$archive_filename" \
  --arg expected_hauler_version "$expected_hauler_version" --arg jat_source_sha "$jat_source_sha" \
  --arg rcc_repository "$rcc_source_repository" --arg rcc_tag "$rcc_source_tag" --arg rcc_commit "$rcc_source_commit" \
  --arg rcc_asset "$rcc_asset" --arg rcc_sha256 "$rcc_sha256" '.format_version == 3 and .operation == "build" and .success == true and
  .jat_git_sha == $jat_source_sha and
  (.rcc_executable | type == "string" and length > 0) and
  .rcc_version == $expected_rcc_version and .hauler_version == $expected_hauler_version and .platform == $platform and
  .rcc_source.repository == $rcc_repository and .rcc_source.tag == $rcc_tag and
  .rcc_source.commit == $rcc_commit and .rcc_source.asset == $rcc_asset and .rcc_source.sha256 == $rcc_sha256 and
  .verified_acquire.fresh_home == true and .verified_acquire.no_build == true and
  .verified_no_build.fresh_home == true and .verified_no_build.no_build == true and
  .verified_exec.fresh_home == true and
  .verified_shared_runtime.protocol == 1 and
  .verified_shared_runtime.python == "3.13.11" and
  .verified_shared_runtime.boto3 == "1.43.82" and .verified_shared_runtime.zstandard == "0.25.0" and
  .verified_shared_runtime.age == "1.3.1" and .verified_shared_runtime.restic == "0.19.1" and
  (.verified_shared_runtime | [.restic_sha256,.reader_sha256,.age_sha256,.age_keygen_sha256] |
    all(type == "string" and test("^[a-f0-9]{64}$"))) and
  (if $platform == "windows_amd64" then .verified_shared_runtime.imports_sha256 == null and .verified_shared_runtime.verified_writer == "restic-backup"
    else .verified_shared_runtime.verified_writer == "room-append-v1" and (.verified_shared_runtime.imports_sha256 | test("^[a-f0-9]{64}$")) end) and
  .verified_warm_reuse.fresh_home == true and .verified_warm_reuse.no_build == true and .verified_warm_reuse.provider_unavailable == true and
  .verified_hauler.fresh_home == true and .verified_hauler.command == ["hauler", "version"] and
  .verified_hauler.launcher == ["python", "-c", $hauler_launcher, $expected_hauler_version] and
  .verified_hauler.resolved_under_conda_prefix == true and .verified_hauler.exit_code == 0 and
  (.artifact_digest | test("^sha256:[0-9a-f]{64}$")) and
  (.specification_digest | test("^sha256:[0-9a-f]{64}$")) and
  (.legacy_blueprint_key | type == "string" and length > 0) and
  .archive.filename == $archive_filename and
  (.archive.sha256 | test("^[0-9a-f]{64}$")) and
  (.archive.size | type == "number" and . > 0)' "$receipt" >/dev/null
[[ $(sha256sum "$archive" | cut -d' ' -f1) == "$(jq -r .archive.sha256 "$receipt")" ]] || { printf 'Artifact does not match its receipt.\n' >&2; exit 2; }
[[ $(stat --printf='%s' "$archive") == "$(jq -r .archive.size "$receipt")" ]] || { printf 'Artifact size does not match its receipt.\n' >&2; exit 2; }
artifact=$(jq -r .artifact_digest "$receipt")
# Update a platform-specific discovery alias; the returned manifest digest is immutable.
reference="$repository:$(jq -r .platform "$receipt")-${artifact#sha256:}"
printf '%s' "$GITHUB_TOKEN" | oras login ghcr.io --username "$username" --password-stdin >&2
publish_directory=$(mktemp -d)
trap 'rm -rf -- "$publish_directory"' EXIT
cp -- "$archive" "$publish_directory/$archive_filename"
cp -- "$receipt" "$publish_directory/$receipt_filename"
descriptor=$(cd "$publish_directory" && oras push "$reference" --artifact-type application/vnd.joshyorko.rcc-environment-artifact.v2 \
  "$archive_filename:application/vnd.joshyorko.rcc-environment-artifact.v2+rcca" \
  "$receipt_filename:application/vnd.joshyorko.rcc-environment-artifact-receipt.v3+json" --format json)
digest=$(jq -er '.digest | select(type == "string")' <<< "$descriptor")
[[ $digest =~ ^sha256:[0-9a-f]{64}$ ]] || { printf 'Registry did not return a valid manifest digest.\n' >&2; exit 2; }
printf '%s@%s\n' "$repository" "$digest"
