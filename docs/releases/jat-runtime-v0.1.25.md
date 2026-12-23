# JAT runtime v0.1.25

This release builds a single shared RCC Environment Artifact for each of
Linux amd64, Linux arm64 and Windows amd64 with Josh RCC v18.20.2. JAT
owns the recipe, native freezes and runtime proofs. Josh Room continues
to ship its own controller code. The standalone JAT CLI keeps RCC optional.

The acquired environment includes Hauler v2.2.0-dev.5, age v1.3.1, Restic
0.19.1, the scoped reader and Python dependencies for both clients.
Linux uses scoped append and checked imports. Windows uses the standard
Restic writer. Check the platform receipt, checksum manifest, provenance and
fresh execution before adopting a pin. The prior v0.1.24 artifacts remain
available with their original v18.20.0 receipts for matching older clients.
