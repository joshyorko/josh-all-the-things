# JAT runtime v0.1.23

The Linux x64, Linux ARM64, and Windows x64 runtime producers use RCC
v18.20.0 and a guarded schema-v1 Rattler and pip provider plan. The
candidate workflow regenerates native freezes and verifies each artifact
in a fresh RCC home. The Rattler layer disables Conda link scripts.
The Hauler v2.2.0-dev.5 post-install and runtime checks still apply.
Earlier runtime releases retain their original source and artifact identities.
