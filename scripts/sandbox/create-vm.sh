#!/usr/bin/env bash
# Define and start the analysis VM on the isolated network.
# Refuses to run when the egress firewall is not loaded (the libvirt hook
# installed by setup-host.sh enforces the same rule at every VM start).
#
#   sudo scripts/sandbox/create-vm.sh
set -euo pipefail

# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
load_config

disk="${STATE_DIR}/${VM_NAME}.qcow2"
[ -e "${disk}" ] || die "${disk} not found; run build-image.sh first"
firewall_loaded || die "egress firewall not loaded; run setup-host.sh"
virsh net-info "${NET_NAME}" 2>/dev/null | grep -q '^Active: *yes' ||
	die "libvirt network ${NET_NAME} is not active; run setup-host.sh"
! virsh dominfo "${VM_NAME}" >/dev/null 2>&1 || die "VM ${VM_NAME} already exists"

# No graphics, sound, USB redirection or shared folders: the console and
# SSH from the host are the only ways in, and files are copied with scp.
virt-install \
	--name "${VM_NAME}" \
	--memory "${VM_RAM_MB}" \
	--vcpus "${VM_VCPUS}" \
	--os-variant "${OS_VARIANT}" \
	--disk "path=${disk},format=qcow2,bus=virtio" \
	--network "network=${NET_NAME},model=virtio" \
	--import \
	--graphics none \
	--sound none \
	--controller usb,model=none \
	--noautoconsole

log "started ${VM_NAME}; connect with: sudo scripts/sandbox/sbx-shell"
