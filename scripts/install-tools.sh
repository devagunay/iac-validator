#!/usr/bin/env bash
# Downloads the pinned CLI tools into .tools/ and verifies each file against the
# sha256 checksum published with the same GitHub release. A file whose checksum
# does not match is deleted and the script stops. Nothing is installed system-wide.
#
# Usage (Git Bash on Windows, or Linux with OS=linux):  bash scripts/install-tools.sh
set -euo pipefail

KIND_VERSION="v0.33.0"
HADOLINT_VERSION="v2.15.1"
KUBECONFORM_VERSION="v0.8.0"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS_DIR="${ROOT_DIR}/.tools"
OS="${OS_OVERRIDE:-windows}"
mkdir -p "${TOOLS_DIR}"
cd "${TOOLS_DIR}"

download() {
  curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 -o "$2" "$1"
}

verify() {
  local file="$1" checksum_file="$2"
  local expected actual
  expected="$(grep -E "[[:space:]]\*?${file}\$" "${checksum_file}" | awk '{print $1}')"
  actual="$(sha256sum "${file}" | awk '{print $1}')"
  if [[ -z "${expected}" || "${expected}" != "${actual}" ]]; then
    echo "Checksum verification of ${file} failed (expected: ${expected:-none}, actual: ${actual})." >&2
    rm -f "${file}"
    exit 1
  fi
  echo "Checksum of ${file} verified: ${actual}."
}

if [[ "${OS}" == "windows" ]]; then
  KIND_ASSET="kind-windows-amd64"
  HADOLINT_ASSET="hadolint-windows-x86_64.exe"
  KUBECONFORM_ASSET="kubeconform-windows-amd64.zip"
  EXE=".exe"
else
  KIND_ASSET="kind-linux-amd64"
  HADOLINT_ASSET="hadolint-linux-x86_64"
  KUBECONFORM_ASSET="kubeconform-linux-amd64.tar.gz"
  EXE=""
fi

KIND_URL="https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}"
download "${KIND_URL}/${KIND_ASSET}" "${KIND_ASSET}"
download "${KIND_URL}/${KIND_ASSET}.sha256sum" "${KIND_ASSET}.sha256sum"
verify "${KIND_ASSET}" "${KIND_ASSET}.sha256sum"
mv "${KIND_ASSET}" "kind${EXE}"

HADOLINT_URL="https://github.com/hadolint/hadolint/releases/download/${HADOLINT_VERSION}"
download "${HADOLINT_URL}/${HADOLINT_ASSET}" "${HADOLINT_ASSET}"
download "${HADOLINT_URL}/checksums.sha256" "hadolint-checksums.sha256"
verify "${HADOLINT_ASSET}" "hadolint-checksums.sha256"
mv "${HADOLINT_ASSET}" "hadolint${EXE}"

KUBECONFORM_URL="https://github.com/yannh/kubeconform/releases/download/${KUBECONFORM_VERSION}"
download "${KUBECONFORM_URL}/${KUBECONFORM_ASSET}" "${KUBECONFORM_ASSET}"
download "${KUBECONFORM_URL}/CHECKSUMS" "kubeconform-CHECKSUMS"
verify "${KUBECONFORM_ASSET}" "kubeconform-CHECKSUMS"
if [[ "${KUBECONFORM_ASSET}" == *.zip ]]; then
  if command -v unzip >/dev/null 2>&1; then
    unzip -o -q "${KUBECONFORM_ASSET}" "kubeconform${EXE}"
  else
    # Git Bash ships without unzip; fall back to Python's zipfile module
    python -I -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract(sys.argv[2])" \
      "${KUBECONFORM_ASSET}" "kubeconform${EXE}"
  fi
else
  tar -xzf "${KUBECONFORM_ASSET}" "kubeconform"
fi
rm -f "${KUBECONFORM_ASSET}"

chmod +x "kind${EXE}" "hadolint${EXE}" "kubeconform${EXE}"
rm -f ./*.sha256sum ./*.sha256 ./*CHECKSUMS
echo "Tools installed in ${TOOLS_DIR}."
