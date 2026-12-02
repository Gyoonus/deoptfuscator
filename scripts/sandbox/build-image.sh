#!/usr/bin/env bash
# Build the analysis VM's disk image on the host, with the host's network.
# The VM itself never needs network access to get its tools.
#
# Downloads and verifies the Ubuntu cloud image and jadx, then uses
# virt-customize to install: a JDK, apktool, jadx, the Deoptfuscator build
# dependencies (the Dockerfile's list) and zipalign/apksigner/dexdump; and
# copies in this repository plus the Redex source at REDEX_COMMIT, so that
# scripts/build_redex.sh works offline inside the VM.
#
#   sudo scripts/sandbox/build-image.sh
set -euo pipefail

# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
load_config

if [ -z "${JADX_VERSION}" ] || [ -z "${JADX_SHA256}" ]; then
	die "set JADX_VERSION and JADX_SHA256 in ${SANDBOX_CONF_FILE} (see the TODO there)"
fi
[ -r "${SSH_PUBKEY}" ] || die "SSH_PUBKEY ${SSH_PUBKEY} is not readable"

work="${STATE_DIR}/build"
disk="${STATE_DIR}/${VM_NAME}.qcow2"
[ ! -e "${disk}" ] || die "${disk} exists; remove it (scripts/sandbox/destroy.sh) to rebuild"
install -d -m 0750 "${work}"

log "downloading the cloud image"
base="${work}/$(basename "${IMAGE_URL}")"
curl -fsSL -o "${work}/SHA256SUMS" "${IMAGE_SHA256SUMS_URL}"
# TODO: also verify SHA256SUMS.gpg against Ubuntu's cloud image signing key.
[ -e "${base}" ] || curl -fL -o "${base}" "${IMAGE_URL}"
(cd "${work}" && grep " \*\?$(basename "${IMAGE_URL}")\$" SHA256SUMS | sha256sum -c -)

log "downloading jadx ${JADX_VERSION}"
jadx_zip="${work}/jadx-${JADX_VERSION}.zip"
[ -e "${jadx_zip}" ] || curl -fL -o "${jadx_zip}" \
	"https://github.com/skylot/jadx/releases/download/v${JADX_VERSION}/jadx-${JADX_VERSION}.zip"
echo "${JADX_SHA256}  ${jadx_zip}" | sha256sum -c -

log "staging Deoptfuscator and Redex sources"
redex_commit="$(tr -d '[:space:]' <"${REPO_ROOT}/REDEX_COMMIT")"
git -C "${REPO_ROOT}" archive --format=tar -o "${work}/deoptfuscator.tar" HEAD
redex_src="${work}/redex-src"
if [ ! -d "${redex_src}/.git" ]; then
	git init -q "${redex_src}"
	git -C "${redex_src}" fetch -q --depth 1 https://github.com/facebook/redex.git "${redex_commit}"
	git -C "${redex_src}" checkout -q FETCH_HEAD
fi
# Keep .git so build_redex.sh sees an existing checkout and does not fetch.
tar -C "${work}" -cf "${work}/redex-src.tar" redex-src

log "creating a ${VM_DISK_GB}G disk"
qemu-img create -f qcow2 "${disk}" "${VM_DISK_GB}G"
virt-resize --expand "${IMAGE_ROOT_PARTITION}" "${base}" "${disk}"

pkgs=(
	# analysis tools
	default-jdk-headless apktool unzip zip git file
	# Deoptfuscator build and test (see the Dockerfile)
	cmake ninja-build g++ make python3 binutils-dev libiberty-dev
	libjemalloc-dev libjsoncpp-dev liblz4-dev liblzma-dev zlib1g-dev
	libprotobuf-dev protobuf-compiler libboost-filesystem-dev
	libboost-iostreams-dev libboost-program-options-dev libboost-regex-dev
	libboost-system-dev libboost-thread-dev zipalign apksigner dexdump
)
install_list="$(IFS=,; echo "${pkgs[*]}")"

# Small files uploaded into the image.
cat >"${work}/90-sandbox.conf" <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
CONF
cat >"${work}/01-sandbox.yaml" <<'CONF'
network:
  version: 2
  ethernets:
    all-en:
      match:
        name: "en*"
      dhcp4: true
CONF

customize=(
	-a "${disk}" --smp 4 --memsize 4096
	--hostname "${VM_NAME}" --timezone UTC
	--install "${install_list}"
	# jadx
	--copy-in "${jadx_zip}:/opt"
	--run-command "unzip -q /opt/jadx-${JADX_VERSION}.zip -d /opt/jadx && rm /opt/jadx-${JADX_VERSION}.zip && ln -sf /opt/jadx/bin/jadx /usr/local/bin/jadx"
	# Deoptfuscator + Redex sources
	--mkdir /opt/deoptfuscator
	--copy-in "${work}/deoptfuscator.tar:/opt"
	--run-command "tar -C /opt/deoptfuscator -xf /opt/deoptfuscator.tar && rm /opt/deoptfuscator.tar"
	--mkdir /opt/deoptfuscator/build
	--copy-in "${work}/redex-src.tar:/opt"
	--run-command "tar -C /opt/deoptfuscator/build -xf /opt/redex-src.tar && rm /opt/redex-src.tar"
	# analyst account, SSH with keys only
	--run-command "useradd -m -s /bin/bash ${VM_USER}"
	--ssh-inject "${VM_USER}:file:${SSH_PUBKEY}"
	--run-command "chown -R ${VM_USER}: /opt/deoptfuscator"
	--upload "${work}/90-sandbox.conf:/etc/ssh/sshd_config.d/90-sandbox.conf"
	# no cloud-init (no metadata service on this network); DHCP via netplan
	--run-command "touch /etc/cloud/cloud-init.disabled"
	--upload "${work}/01-sandbox.yaml:/etc/netplan/01-sandbox.yaml"
	--run-command "chmod 600 /etc/netplan/01-sandbox.yaml"
	# unique SSH host keys per VM
	--firstboot-command "ssh-keygen -A && systemctl restart ssh"
)
if [ "${BUILD_REDEX_IN_IMAGE}" = 1 ]; then
	customize+=(--run-command "cd /opt/deoptfuscator && su ${VM_USER} -c 'scripts/build_redex.sh build/redex-src build/redex-build'")
fi

log "customizing the image (this takes a while)"
virt-customize "${customize[@]}"

log "image ready: ${disk}"
