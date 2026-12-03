#!/usr/bin/env bash
# One-time host setup for the Deoptfuscator analysis sandbox (Ubuntu host).
#
# Installs KVM/libvirt and the image tools, then sets up, in this order:
#   1. logging: /var/log/sandbox, rsyslog rule, logrotate (30 days), tmpfiles;
#   2. the egress firewall (nftables) and the allowlist refresh timer;
#   3. a libvirt hook that refuses to start the VM without that firewall;
#   4. the isolated libvirt network.
# Re-running it updates the installed files.
#
#   sudo scripts/sandbox/setup-host.sh
set -euo pipefail

# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
load_config
FILES="${SANDBOX_DIR}/files"

[ -e /dev/kvm ] || die "/dev/kvm is missing: enable hardware virtualization (or nested virtualization) first"

log "installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends \
	qemu-kvm qemu-utils libvirt-daemon-system libvirt-clients virtinst \
	libguestfs-tools nftables rsyslog logrotate util-linux curl ca-certificates

log "installing configuration to /etc/deopt-sandbox"
install -d -m 0755 /etc/deopt-sandbox /usr/local/lib/deopt-sandbox
if [ "${SANDBOX_CONF_FILE}" != /etc/deopt-sandbox/sandbox.conf ]; then
	install -m 0644 "${SANDBOX_CONF_FILE}" /etc/deopt-sandbox/sandbox.conf
fi
install -m 0644 "${SANDBOX_DIR}/lib.sh" /usr/local/lib/deopt-sandbox/lib.sh
install -d -m 0750 "${STATE_DIR}"

log "logging: ${LOG_DIR}"
# rsyslog drops privileges to "syslog" on Ubuntu, so it must own the directory.
install -d -o syslog -g adm -m 0750 "${LOG_DIR}"
install -d -o root -g adm -m 0750 "${LOG_DIR}/sessions"
render "${FILES}/rsyslog-sandbox.conf" /etc/rsyslog.d/30-deopt-sandbox.conf
render "${FILES}/logrotate-sandbox" /etc/logrotate.d/deopt-sandbox
render "${FILES}/tmpfiles-sandbox.conf" /etc/tmpfiles.d/deopt-sandbox.conf
systemctl restart rsyslog.service

log "egress firewall"
render "${FILES}/nftables-sandbox.nft" /etc/deopt-sandbox/nftables.nft
install -m 0755 "${SANDBOX_DIR}/refresh-allowlist.sh" /usr/local/sbin/deopt-sandbox-refresh-allowlist
install -m 0644 "${FILES}/deopt-sandbox-firewall.service" \
	"${FILES}/deopt-sandbox-allowlist.service" \
	"${FILES}/deopt-sandbox-allowlist.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable deopt-sandbox-firewall.service deopt-sandbox-allowlist.timer
systemctl restart deopt-sandbox-firewall.service
systemctl start deopt-sandbox-allowlist.timer
firewall_loaded || die "the firewall table did not load"

log "libvirt hook"
hook=/etc/libvirt/hooks/qemu
if [ -e "${hook}" ] && ! cmp -s "${hook}" "${FILES}/libvirt-qemu-hook"; then
	die "${hook} already exists and is not ours; merge ${FILES}/libvirt-qemu-hook into it by hand"
fi
install -d -m 0755 /etc/libvirt/hooks
install -m 0755 "${FILES}/libvirt-qemu-hook" "${hook}"
# libvirt only notices new hook scripts when it starts.
systemctl restart libvirtd.service

log "libvirt network ${NET_NAME}"
xml="$(mktemp)"
trap 'rm -f "${xml}"' EXIT
render "${FILES}/sandbox-net.xml" "${xml}"
if virsh net-info "${NET_NAME}" >/dev/null 2>&1; then
	virsh net-destroy "${NET_NAME}" >/dev/null 2>&1 || true
	virsh net-undefine "${NET_NAME}"
fi
virsh net-define "${xml}"
virsh net-autostart "${NET_NAME}"
virsh net-start "${NET_NAME}"

log "done. Next: scripts/sandbox/build-image.sh, then scripts/sandbox/create-vm.sh"
