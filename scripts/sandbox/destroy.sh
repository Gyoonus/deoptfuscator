#!/usr/bin/env bash
# Remove the analysis VM and its disk. Logs, the firewall and the network are
# kept unless --all is given.
#
#   sudo scripts/sandbox/destroy.sh --yes [--all]
set -euo pipefail

# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
load_config

yes=0
all=0
for arg in "$@"; do
	case "${arg}" in
	--yes) yes=1 ;;
	--all) all=1 ;;
	*) die "unknown argument ${arg}" ;;
	esac
done
[ "${yes}" = 1 ] || die "this deletes the VM ${VM_NAME} and its disk; re-run with --yes"

if virsh dominfo "${VM_NAME}" >/dev/null 2>&1; then
	virsh destroy "${VM_NAME}" >/dev/null 2>&1 || true
	virsh undefine "${VM_NAME}"
fi
rm -f "${STATE_DIR}/${VM_NAME}.qcow2"
log "removed VM ${VM_NAME} and its disk"

if [ "${all}" = 1 ]; then
	virsh net-destroy "${NET_NAME}" >/dev/null 2>&1 || true
	virsh net-undefine "${NET_NAME}" >/dev/null 2>&1 || true
	systemctl disable --now deopt-sandbox-allowlist.timer deopt-sandbox-firewall.service || true
	log "removed network ${NET_NAME} and the firewall; logs in ${LOG_DIR} are kept"
fi
