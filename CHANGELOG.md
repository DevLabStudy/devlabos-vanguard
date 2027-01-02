# Changelog

## Unreleased

- Split `latest_version` (newest source/system state) from
  `latest_ota_version` (newest installable OTA patch). A missing OTA patch no
  longer prevents Debian package or dinstall updates.
- Added a hard 256 MiB download limit for OTA `.deb` packages.
- Added regression coverage for source-only newer releases and oversized OTA
  downloads.
- Validate the OTA manifest and report network or missing-patch errors instead of
  mistaking a source-only GitHub release for an installable OTA update.
- Validate the same manifest fields on the website and compare numeric versions
  against the published 1.0 ISO.
- Added ISO release publication to the GitHub Actions build workflow. The
  workflow uploads the generated ISO and `SHA256SUMS.txt` when dispatched or
  when a `v1.*` tag is pushed.

## v1.1

- Hardened OTA updates: a newer version requires a patch and a valid SHA256,
  with verification before installation and version changes only after success.
- Downloaded patches use a private temporary directory and are installed through
  APT with dependencies; failures in the optional dinstall update are reported.
- Fixed equivalent version comparisons and GUI error reporting. Added focused
  updater tests and pinned the existing ISO link to its actual v1.0.0 release.
- Published the v1.1 ISO and its `SHA256SUMS.txt` as GitHub Release assets. OTA
  patches remain a separate channel and no v1.1 OTA patch is published.
