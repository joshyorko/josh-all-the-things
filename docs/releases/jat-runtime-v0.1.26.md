# JAT runtime v0.1.26

This release updates Hauler to [v2.2.0](https://github.com/hauler-dev/hauler/releases/tag/v2.2.0)
on Linux amd64, Linux arm64 and Windows amd64. The new binary includes
Distribution v3.1.5 with the Windows filesystem upload correction for
[Hauler #916](https://github.com/hauler-dev/hauler/issues/916). Josh RCC
stays at v18.20.2. The same JAT recipe produces the shared runtime for
each platform. Standalone usage still works without RCC.

The Windows build now starts a private loopback Hauler registry through
the acquired artifact. It uploads the synthetic file probe and checks the
manifest, configuration and layer by digest and the payload byte for byte.
The consuming product separately verifies a full OCI image pull.

Hauler also asks for confirmation when extracting files. JAT checks for
the new option before extracting into its private stage, and refuses
ambiguous file names before build publication or restore. Existing output
and destination protections are unchanged. Older standalone Hauler
binaries continue to use their original extraction options.

For rollback, keep the previous runtime and its matching receipts together.
The v0.1.25 artifacts remain available with the earlier Hauler prerelease,
which can return HTTP 500 during native Windows registry uploads.
