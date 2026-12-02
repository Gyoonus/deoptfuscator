# shellcheck shell=bash
# Shared helpers for the sandbox scripts. Not meant to be run directly.

SANDBOX_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC2034  # used by the scripts that source this file
REPO_ROOT="$(cd "${SANDBOX_DIR}/../.." && pwd)"

die() {
	echo "error: $*" >&2
	exit 1
}

log() {
	echo "[deopt-sandbox] $*"
}

require_root() {
	[ "$(id -u)" -eq 0 ] || die "run as root (sudo $0)"
}

# Load settings: $SANDBOX_CONF, else the installed copy, else the one in git.
load_config() {
	local conf="${SANDBOX_CONF:-}"
	if [ -z "${conf}" ]; then
		if [ -r /etc/deopt-sandbox/sandbox.conf ]; then
			conf=/etc/deopt-sandbox/sandbox.conf
		else
			conf="${SANDBOX_DIR}/sandbox.conf"
		fi
	fi
	[ -r "${conf}" ] || die "cannot read ${conf}"
	# shellcheck source=sandbox.conf
	. "${conf}"
	# shellcheck disable=SC2034  # used by the scripts that source this file
	SANDBOX_CONF_FILE="${conf}"
}

# render TEMPLATE DEST: replace @VAR@ placeholders with config values.
render() {
	local template="$1" dest="$2"
	sed \
		-e "s|@VM_NAME@|${VM_NAME}|g" \
		-e "s|@NET_NAME@|${NET_NAME}|g" \
		-e "s|@BRIDGE@|${BRIDGE}|g" \
		-e "s|@SUBNET_PREFIX@|${SUBNET_PREFIX}|g" \
		-e "s|@ALLOWED_HOST@|${ALLOWED_HOST}|g" \
		-e "s|@UPSTREAM_DNS@|${UPSTREAM_DNS}|g" \
		-e "s|@LOG_DIR@|${LOG_DIR}|g" \
		"${template}" >"${dest}"
	if grep -q '@[A-Z_]*@' "${dest}"; then
		die "unrendered placeholder in ${dest}"
	fi
}

firewall_loaded() {
	nft list set inet deopt_sandbox allow_v4 >/dev/null 2>&1
}
