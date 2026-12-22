#!/bin/sh
# Run once at the first boot of the installed Proxmox Backup Server (answer file [first-boot], TASK-066). Shows the SSH
# host key fingerprints on the console's login screen, the out-of-band channel the lead compares with `ssh-keygen -lf`
# of what ssh-keyscan returns before the key is pinned in known_hosts. The VM has no display (#753): the console is the
# serial port (TrueNAS: the VM's Serial Shell), which gets a login here; the role pbs keeps it enabled.
# The fingerprints first, then the login: its first prompt already shows them, and a failure to start it cannot stop
# the script before they are written. --no-block: this unit runs inside the boot transaction (ordered after
# network-online), and a start that waited for its job could wait on a job ordered after this unit.
set -eu
mkdir -p /etc/issue.d
{
  echo "SSH host keys of $(hostname -f) (first boot, $(date -u +%Y-%m-%dT%H:%MZ)):"
  for key in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$key"; done
  echo
} > /etc/issue.d/ssh-host-keys.issue
systemctl enable serial-getty@ttyS0.service
systemctl restart --no-block serial-getty@ttyS0.service
