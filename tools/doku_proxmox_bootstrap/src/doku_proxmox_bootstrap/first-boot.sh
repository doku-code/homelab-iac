#!/bin/sh
# Run once at the first boot of the installed Proxmox VE ([first-boot] of the answer file, doku_proxmox_bootstrap).
# 1. The SSH host key fingerprints on the console's login screen: the out-of-band channel the controller's
#    ssh-keyscan is compared with before the key is trusted (host keys are generated on the installed system).
# 2. A read-only report for the post-installation verification, one file per fact under /root/doku-install-report:
#    versions, disks, addresses, whether the host is in a cluster. Nothing is configured, joined or sent from here.
# The fingerprints come first and the report steps may fail one by one: a missing tool never hides the fingerprints.
set -u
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
if [ -e /etc/pve/corosync.conf ]; then echo member > "$report/cluster"; else echo standalone > "$report/cluster"; fi
date -u +%Y-%m-%dT%H:%M:%SZ > "$report/done"
