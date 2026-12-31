#!/bin/sh
# Run once at the first boot of the installed Proxmox VE ([first-boot] of the answer file, doku_proxmox_bootstrap).
# 1. The SSH host key fingerprints on the console's login screen: the out-of-band channel the controller's
#    ssh-keyscan is compared with before the key is trusted (host keys are generated on the installed system).
# 2. A read-only report for the post-installation verification, one file per fact under /root/doku-install-report:
#    versions, disks, addresses, whether the host is in a cluster.
# 3. One setting: root logs in over SSH with a key only (#1107, review 2, decision 3). Nothing else is configured,
#    joined or sent from here; the console and the web interface keep the password.
# The fingerprints come first and the report steps may fail one by one: a missing tool never hides the fingerprints.
set -u
# A drop-in sshd reads before sshd_config's own PermitRootLogin (Debian includes sshd_config.d first, and the first
# value of a keyword wins), checked with `sshd -t` before ssh reloads; removed again when the check fails.
root_key_only() {
  dir=$1
  dropin="$dir/10-doku-root-key-only.conf"
  mkdir -p "$dir" || return 1
  printf '%s\n' "# doku_proxmox_bootstrap first boot: root logs in with a key only" \
    "PermitRootLogin prohibit-password" > "$dropin" || return 1
  if ! sshd -t; then
    rm -f "$dropin"
    echo "sshd -t refused the configuration with the drop-in: removed, nothing reloaded"
    return 1
  fi
  systemctl reload ssh
}
mkdir -p /etc/issue.d
{
  echo "SSH host keys of $(hostname -f) (first boot, $(date -u +%Y-%m-%dT%H:%MZ)):"
  for key in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$key"; done
  echo
} > /etc/issue.d/ssh-host-keys.issue
report=/root/doku-install-report
umask 077
mkdir -p "$report"
fact() {
  name=$1
  shift
  "$@" > "$report/$name" 2> "$report/$name.err"
  echo "$name $?" >> "$report/status"
}
: > "$report/status"
fact hostname hostname -f
fact pveversion pveversion -v
fact disks lsblk -J -o NAME,TYPE,SIZE,SERIAL,WWN,MODEL,FSTYPE,MOUNTPOINTS
fact addresses ip -j address
fact host-keys sh -c 'for key in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$key"; done'
fact root-login root_key_only /etc/ssh/sshd_config.d
if [ -e /etc/pve/corosync.conf ]; then echo member > "$report/cluster"; else echo standalone > "$report/cluster"; fi
date -u +%Y-%m-%dT%H:%M:%SZ > "$report/done"
