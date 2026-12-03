#!/usr/bin/env bash
# Resolve ALLOWED_HOST on the host and load its addresses into the sandbox
# firewall's allow sets. Installed as /usr/local/sbin/deopt-sandbox-refresh-allowlist
# and run every 5 minutes by deopt-sandbox-allowlist.timer.
#
# CDN-backed names change addresses over time, while the VM may still use an
# address it resolved a little earlier. Every address seen in the last
# ALLOWLIST_KEEP_SECONDS therefore stays allowed (state in STATE_DIR).
# The sets are replaced in one nft transaction, so there is no window in
# which they are empty while addresses are known.
# TODO: if Anthropic publishes fixed address ranges for api.anthropic.com,
#       consider pinning those instead of following DNS.
set -euo pipefail

# shellcheck source=lib.sh
. "$(dirname "$(readlink -f "$0")")/lib.sh" 2>/dev/null || . /usr/local/lib/deopt-sandbox/lib.sh
load_config
require_root
firewall_loaded || die "firewall table inet deopt_sandbox is not loaded"

state="${STATE_DIR}/allowlist.state"
install -d -m 0750 "${STATE_DIR}"
touch "${state}"
now=$(date +%s)

mapfile -t v4 < <(getent ahostsv4 "${ALLOWED_HOST}" | awk '{print $1}' | sort -u)
mapfile -t v6 < <(getent ahostsv6 "${ALLOWED_HOST}" | awk '{print $1}' |
	grep -v '^::ffff:' | sort -u || true)

if [ "${#v4[@]}" -eq 0 ] && [ "${#v6[@]}" -eq 0 ]; then
	logger -t deopt-sandbox "could not resolve ${ALLOWED_HOST}; keeping the previous allowlist"
	exit 1
fi

# Merge with addresses seen recently: lines are "<address> <last-seen-epoch>".
tmp="$(mktemp)"
trap 'rm -f "${tmp}"' EXIT
{
	cat "${state}"
	for a in "${v4[@]}" "${v6[@]}"; do
		echo "${a} ${now}"
	done
} | awk -v now="${now}" -v keep="${ALLOWLIST_KEEP_SECONDS}" '
	{ if (!($1 in seen) || $2 > seen[$1]) seen[$1] = $2 }
	END { for (a in seen) if (now - seen[a] <= keep) print a, seen[a] }
' | sort >"${tmp}"
install -m 0640 "${tmp}" "${state}"

keep4=$(awk '$1 !~ /:/ {print $1}' "${state}" | paste -sd, -)
keep6=$(awk '$1 ~ /:/ {print $1}' "${state}" | paste -sd, -)
{
	echo "flush set inet deopt_sandbox allow_v4"
	[ -n "${keep4}" ] && echo "add element inet deopt_sandbox allow_v4 { ${keep4} }"
	echo "flush set inet deopt_sandbox allow_v6"
	[ -n "${keep6}" ] && echo "add element inet deopt_sandbox allow_v6 { ${keep6} }"
} | nft -f -

logger -t deopt-sandbox "allowlist for ${ALLOWED_HOST}: v4=[${keep4}] v6=[${keep6}]"
