#!/bin/sh
# Run once at the first boot of the installed Proxmox Backup Server (answer file [first-boot], TASK-066). Shows the SSH
# host key fingerprints on the console's login screen, the out-of-band channel the lead compares with `ssh-keygen -lf`
# of what ssh-keyscan returns before the key is pinned in known_hosts. The VM has no display (#753): the console is the
# serial port (TrueNAS: the VM's Serial Shell), which gets a login here; the role pbs keeps it enabled.
set -eu
systemctl enable --now serial-getty@ttyS0.service
mkdir -p /etc/issue.d
{
  echo "SSH host keys of $(hostname -f) (first boot, $(date -u +%Y-%m-%dT%H:%MZ)):"
  for key in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$key"; done
  echo
} > /etc/issue.d/ssh-host-keys.issue
