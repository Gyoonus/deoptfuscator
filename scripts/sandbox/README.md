# Analysis sandbox

Scripts that set up one isolated KVM virtual machine on an Ubuntu host for
static analysis work with Deoptfuscator, including (per
[CLAUDE.md](../../CLAUDE.md)) static analysis of publicly available malware
samples. Nothing in this directory has been run yet; see [TODO](#todo).

## What you get

```
 host (Ubuntu)                                   VM "deopt-sandbox"
 ┌───────────────────────────────────────┐       ┌──────────────────────────┐
 │ nftables table inet deopt_sandbox     │       │ JDK, apktool, jadx       │
 │   VM → api.anthropic.com:443  accept  │◀─────▶│ Deoptfuscator + Redex    │
 │   VM → anything else          drop+log│ sbx-  │   sources, build deps    │
 │ dnsmasq: resolves only                │ br0   │ user "analyst", SSH keys │
 │   api.anthropic.com                   │       │ no GUI/USB/shared dirs   │
 │ /var/log/sandbox/                     │       └──────────────────────────┘
 │   firewall.log  sessions.log (30 d)   │
 └───────────────────────────────────────┘
```

- **One VM** (KVM via libvirt), built from the Ubuntu 24.04 cloud image. The
  tools are installed on the host while the image is built
  (`virt-customize`), so the VM itself never needs broad network access:
  - a JDK (`default-jdk-headless`), apktool and jadx;
  - the Deoptfuscator build environment, with this repository in
    `/opt/deoptfuscator` and the Redex source at `REDEX_COMMIT` in
    `/opt/deoptfuscator/build/redex-src`.
- **Egress firewall** (nftables, on the host):
  - from the VM, only new TCP connections to port 443 of the addresses of
    `api.anthropic.com` are forwarded;
  - everything else is dropped and logged with the prefix `sbx-drop`;
  - into the VM, only replies are forwarded;
  - the host can still SSH into the VM.
- **DNS:** libvirt's dnsmasq resolves only `api.anthropic.com`; every other
  name fails.
- **Fail closed:**
  - the allowlist starts empty and is filled by a timer;
  - a libvirt hook refuses to start the VM while the firewall table is
    missing.
- **Logs**, kept 30 days by logrotate:
  - `/var/log/sandbox/firewall.log`: drops, via rsyslog;
  - `/var/log/sandbox/sessions.log`: every terminal session opened with
    `sbx-shell`, recorded by `script(1)`.

## Usage

Prerequisites: an Ubuntu 22.04/24.04 host with hardware virtualization
(`/dev/kvm`), root access, and an SSH key pair for the operator.

```sh
# 0. Review scripts/sandbox/sandbox.conf; fill in the TODOs (jadx version and
#    SHA-256, SSH_PUBKEY, IMAGE_ROOT_PARTITION).
sudo scripts/sandbox/setup-host.sh     # packages, logging, firewall, hook, network
sudo scripts/sandbox/build-image.sh    # downloads + customizes the VM image
sudo scripts/sandbox/create-vm.sh      # defines and starts the VM
sudo scripts/sandbox/sbx-shell         # recorded SSH session into the VM
```

Inside the VM, the first time:

```sh
cd /opt/deoptfuscator
scripts/build_redex.sh build/redex-src build/redex-build   # offline, ~1 h
export REDEX=$PWD/build/redex-build/redex-all
python3 tests/test_golden.py
```

Moving files: copy samples **in** with `scp` from the host (the VM cannot
fetch anything). Copy only reports and analysis results **out**; samples stay
in the VM.

Tear down: `sudo scripts/sandbox/destroy.sh --yes` removes the VM and its
disk. Add `--all` to also remove the network and the firewall. Logs are kept.

## Rules for this VM

- Static analysis only. Do not execute APKs, including inside the VM; there
  is no emulator in the image on purpose.
- Malware samples are handled only inside this VM. Do not copy them back to
  the host or anywhere else.
- Do not add shared folders, clipboard, USB or extra network interfaces to
  the VM.
- Do not widen the firewall to reach other hosts from the VM. Install
  additional tools by rebuilding the image instead.

## Checking the isolation

After `create-vm.sh`, from a `sbx-shell` session:

```sh
getent hosts example.com               # expect: no answer
curl -m 5 https://example.com          # expect: fails; a "sbx-drop out" line appears
curl -m 5 -o /dev/null -w '%{http_code}\n' https://api.anthropic.com/v1/messages
                                       # expect: an HTTP status (e.g. 401/405), i.e. reachable
```

On the host:

```sh
sudo nft list table inet deopt_sandbox     # rules and the current allowlist
sudo tail /var/log/sandbox/firewall.log    # the blocked attempt above
systemctl list-timers deopt-sandbox-allowlist.timer
```

## Files

| File | Installed to | Purpose |
|---|---|---|
| `sandbox.conf` | `/etc/deopt-sandbox/sandbox.conf` | All settings |
| `lib.sh` | `/usr/local/lib/deopt-sandbox/lib.sh` | Shared helpers |
| `setup-host.sh` | | One-time host setup |
| `build-image.sh` | | Builds the VM disk in `/var/lib/deopt-sandbox` |
| `create-vm.sh` | | Creates and starts the VM |
| `sbx-shell` | | Recorded SSH session |
| `destroy.sh` | | Removes the VM (and optionally the network and firewall) |
| `refresh-allowlist.sh` | `/usr/local/sbin/deopt-sandbox-refresh-allowlist` | Resolves `api.anthropic.com` into the allow sets |
| `files/nftables-sandbox.nft` | `/etc/deopt-sandbox/nftables.nft` | Egress firewall |
| `files/deopt-sandbox-firewall.service` | `/etc/systemd/system/` | Loads the firewall at boot, before libvirtd |
| `files/deopt-sandbox-allowlist.{service,timer}` | `/etc/systemd/system/` | Refreshes the allowlist every 5 min |
| `files/libvirt-qemu-hook` | `/etc/libvirt/hooks/qemu` | Refuses to start the VM without the firewall |
| `files/sandbox-net.xml` | libvirt network | Bridge `sbx-br0`, DHCP, DNS limited to the allowed host |
| `files/rsyslog-sandbox.conf` | `/etc/rsyslog.d/30-deopt-sandbox.conf` | `sbx-drop` lines → `firewall.log` |
| `files/logrotate-sandbox` | `/etc/logrotate.d/deopt-sandbox` | Daily rotation, 30 days |
| `files/tmpfiles-sandbox.conf` | `/etc/tmpfiles.d/deopt-sandbox.conf` | Removes stray session recordings after 30 days |

Why sessions go to one file: logrotate only expires files it rotates, so
per-session files would never expire. `sbx-shell` therefore records each
session to its own file and, when the session ends, appends it to
`sessions.log` (under a lock), which logrotate rotates daily and keeps 30
days.

## Known limitations

- **Address-based allowlist.** Filtering is by the IP addresses
  `api.anthropic.com` resolves to. Other services served from the same
  addresses would also be reachable on port 443. Closing this needs
  SNI-aware filtering or a proxy (not implemented).
- **DNS.** The allowlist follows DNS on the host. Addresses seen in the last
  hour (`ALLOWLIST_KEEP_SECONDS`) stay allowed, but a brand-new address can
  be blocked for up to 5 minutes, until the next refresh.
- **IPv4 only.** The VM network has no IPv6. The firewall has an IPv6 set
  for completeness.

## TODO

- Fill in `JADX_VERSION` and `JADX_SHA256` in `sandbox.conf`. No version is
  pinned here because none was verified.
- Confirm `IMAGE_ROOT_PARTITION` for the cloud image
  (`virt-filesystems -a <image> --long`).
- Verify `SHA256SUMS.gpg` with Ubuntu's cloud image key in `build-image.sh`.
- Confirm on the target host that `dnsmasq:options` (libvirt ≥ 5.6) is
  applied and that names other than `api.anthropic.com` do not resolve in the
  VM.
- Decide how Claude Code (or another API client) is installed in the image
  (version pinning, auth method), and whether its own session transcripts in
  the VM should also be collected into `sessions.log`. Its features that need
  other hosts will not work under this firewall.
- Consider pinning published address ranges for `api.anthropic.com` instead
  of following DNS, if they are published.
- Firecracker instead of KVM/libvirt was requested as an alternative. It is
  not implemented: it needs its own kernel and rootfs build, plus tap/bridge
  setup.
