#!/usr/bin/env bash
set -euo pipefail

# Build script for DevLabOS 1.1 Vanguard (Debian 12 Bookworm, amd64)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="${REPO_ROOT}/dist"
PKG_DIR="${REPO_ROOT}/config/packages.chroot"

ISO_VERSION="1.1"
ISO_NAME="devlabos-${ISO_VERSION}-vanguard-amd64.iso"

DINSTALL_TAG="v2.1.2"
DINSTALL_DEB="dinstall_amd64.deb"
DINSTALL_BASE_URL="https://github.com/DevLabStudy/dinstall-cli/releases/download/${DINSTALL_TAG}"
DINSTALL_EXPECTED_SHA256="5a2be90c29c19aab44fd07aa3aa453195e2d77fd2d62111ddf86bdafe4efc040"

usage() {
    cat <<EOF
Usage: $(basename "$0") [--prepare-only]

Options:
  --prepare-only   Download and verify ${DINSTALL_DEB} (${DINSTALL_TAG}) and validate config without running lb build.
EOF
}

PREPARE_ONLY=0
for arg in "$@"; do
    case "$arg" in
        --prepare-only) PREPARE_ONLY=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; usage; exit 1 ;;
    esac
done

require_cmd() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Error: missing required command: $1" >&2
        exit 1
    fi
}

require_cmd curl
require_cmd sha256sum

mkdir -p "${PKG_DIR}" "${DIST_DIR}"

echo "[1/4] Downloading ${DINSTALL_DEB} and SHA256SUMS.txt (${DINSTALL_TAG})..."
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

curl -fsSL "${DINSTALL_BASE_URL}/${DINSTALL_DEB}" -o "${TMP_DIR}/${DINSTALL_DEB}"
curl -fsSL "${DINSTALL_BASE_URL}/SHA256SUMS.txt" -o "${TMP_DIR}/SHA256SUMS.txt"

echo "[2/4] Verifying ${DINSTALL_DEB} checksum..."
(cd "${TMP_DIR}" && grep "  ${DINSTALL_DEB}\$" SHA256SUMS.txt | sha256sum -c -)

ACTUAL_SHA256="$(sha256sum "${TMP_DIR}/${DINSTALL_DEB}" | awk '{print $1}')"
if [[ "${ACTUAL_SHA256}" != "${DINSTALL_EXPECTED_SHA256}" ]]; then
    echo "Error: SHA256 mismatch for ${DINSTALL_DEB}!" >&2
    echo "  expected: ${DINSTALL_EXPECTED_SHA256}" >&2
    echo "  actual:   ${ACTUAL_SHA256}" >&2
    exit 1
fi

rm -f "${PKG_DIR}"/dinstall*.deb
install -m 0644 "${TMP_DIR}/${DINSTALL_DEB}" "${PKG_DIR}/${DINSTALL_DEB}"
chmod 0755 "${REPO_ROOT}/auto/config" "${REPO_ROOT}/config/includes.chroot/usr/local/bin/devlabos-update"

echo "Prepared ${PKG_DIR}/${DINSTALL_DEB} (SHA256 OK)."

if [[ "${PREPARE_ONLY}" -eq 1 ]]; then
    echo "Done (--prepare-only)."
    exit 0
fi

require_cmd lb
if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: live-build (lb build) must be run as root (e.g. sudo ./scripts/build-iso.sh)." >&2
    exit 1
fi

echo "[3/4] Running live-build in ${REPO_ROOT}..."
cd "${REPO_ROOT}"
lb clean --purge
lb config
lb build

BUILT_ISO="${REPO_ROOT}/live-image-amd64.hybrid.iso"
if [[ ! -f "${BUILT_ISO}" ]]; then
    BUILT_ISO="$(find "${REPO_ROOT}" -maxdepth 1 -type f -name '*.iso' | head -n 1)"
fi
if [[ -z "${BUILT_ISO}" ]]; then
    echo "Error: no ISO file produced by lb build." >&2
    exit 1
fi

echo "[4/4] Moving ISO to ${DIST_DIR}/${ISO_NAME} and generating SHA256SUMS.txt..."
mv "${BUILT_ISO}" "${DIST_DIR}/${ISO_NAME}"
(cd "${DIST_DIR}" && sha256sum "${ISO_NAME}" > SHA256SUMS.txt)

echo "Build complete:"
ls -lh "${DIST_DIR}/${ISO_NAME}" "${DIST_DIR}/SHA256SUMS.txt"
cat "${DIST_DIR}/SHA256SUMS.txt"
