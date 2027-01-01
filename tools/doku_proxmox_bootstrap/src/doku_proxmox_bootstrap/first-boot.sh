#!/bin/sh
# Run once at the first boot of the installed Proxmox VE ([first-boot] of the answer file, doku_proxmox_bootstrap).
# 1. The SSH host key fingerprints on the console's login screen: the out-of-band channel the controller's
#    ssh-keyscan is compared with before the key is trusted (host keys are generated on the installed system).
# 2. A read-only report for the post-installation verification, one file per fact under /root/doku-install-report:
#    versions, disks, addresses, whether the host is in a cluster.
# 3. One setting: root logs in over SSH with a key only (#1107, review 2, decision 3). Nothing else is configured,
#    joined or sent from here; the console and the web interface keep the password.
# 4. The report, as doku.first-boot-report/1, onto the provisioning stick when exactly one is attached (#1236,
#    comments 5488 and 5493): a claim for the controller, never a proof; the verification over SSH stays the proof.
#    Once, bounded in time, every error logged into the report's `stick` file and ignored; with no stick, nothing.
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
# doku-stick-result: begin
# Only a whole disk that is removable or on USB (the package's rule for a removable disk), with exactly one partition
# labelled PROVBOOT and exactly one labelled PROVDATA; two such disks: none is used. PROVDATA is mounted nosuid, nodev,
# noexec and nosymfollow only for the write, then unmounted. Read from it: only the stick's manifest (stick.json, its
# contract); nothing from it is executed. The file is created exclusively: an existing one is never overwritten.
stick_result() {
  sysblock=$1
  run=$2
  report=$3
  found=""
  for sys in "$sysblock"/*; do
    [ -e "$sys/device" ] || continue
    disk=${sys##*/}
    case "$disk" in *[!a-z0-9]*|"") continue ;; esac
    removable=$(cat "$sys/removable" 2>/dev/null)
    case "$(readlink -f "$sys")" in */usb[0-9]*/*) removable=1 ;; esac
    [ "$removable" = 1 ] || continue
    parts=$(timeout 20 lsblk -rn -o TYPE,NAME,LABEL "/dev/$disk" 2>/dev/null) || continue
    boot=$(printf '%s\n' "$parts" | awk '$1 == "part" && $3 == "PROVBOOT"' | wc -l)
    data=$(printf '%s\n' "$parts" | awk '$1 == "part" && $3 == "PROVDATA" { print $2 }')
    [ "$boot" -eq 1 ] && [ -n "$data" ] && [ "$(printf '%s\n' "$data" | wc -l)" -eq 1 ] || continue
    found="$found $data"
  done
  set -- $found
  if [ $# -eq 0 ]; then
    echo "no provisioning stick attached: nothing written"
    return 0
  fi
  if [ $# -gt 1 ]; then
    echo "$# provisioning sticks attached: none is used"
    return 0
  fi
  case "$1" in *[!a-z0-9]*) echo "unexpected partition name: not used"; return 0 ;; esac
  mnt=$(mktemp -d "$run/doku-stick.XXXXXX") || return 0
  if timeout 20 mount -t ext4 -o nosuid,nodev,noexec,nosymfollow "/dev/$1" "$mnt"; then
    timeout 20 perl - "$mnt" "$report" "$(hostname)" "$(date -u +%Y%m%dT%H%M%SZ)" <<'PERL'
use strict;
use warnings;
use Encode qw(decode);
use Fcntl qw(O_RDONLY O_WRONLY O_CREAT O_EXCL O_NOFOLLOW O_NONBLOCK);
use IO::Handle;
use JSON::PP;
my ($mnt, $report, $host, $stamp) = @ARGV;
my $limit = 65536;
# A regular file, not a link, at most $limit bytes; undef otherwise.
sub slurp {
    my ($path) = @_;
    return undef if -l $path || !-f _;
    sysopen(my $fh, $path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK) or return undef;
    my $text = '';
    while (length($text) <= $limit) {
        my $n = sysread($fh, $text, 8192, length $text);
        last unless $n;
    }
    close $fh;
    return length($text) > $limit ? undef : $text;
}
my $manifest = slurp("$mnt/stick.json");
die "no readable stick.json: not a provisioning stick\n" unless defined $manifest;
my $stick = eval { JSON::PP->new->decode($manifest) };
die "stick.json is not the manifest of doku.provisioning-stick/1: nothing written\n"
    unless ref $stick eq 'HASH' && ($stick->{contract} // '') eq 'doku.provisioning-stick/1';
die "host name not usable in a file name\n" unless $host =~ /\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\z/;
die "time stamp not usable\n" unless $stamp =~ /\A[0-9]{8}T[0-9]{6}Z\z/;
my %document = (schema => 'doku.first-boot-report/1');
for my $name (qw(status done cluster host-keys hostname pveversion)) {
    my $text = slurp("$report/$name");
    $document{$name} = defined $text ? decode('UTF-8', $text) : '';
}
my $out = JSON::PP->new->utf8->canonical->pretty->encode(\%document);
my $dir = "$mnt/results";
mkdir $dir, 0700 unless -e $dir || -l $dir;
die "results is not a directory: nothing written\n" if -l $dir || !-d $dir;
my $file = "$dir/$host-$stamp.json";
sysopen(my $fh, $file, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600)
    or die "results/$host-$stamp.json: $!: nothing written\n";
my $written = 0;
while ($written < length $out) {
    my $n = syswrite($fh, $out, length($out) - $written, $written);
    die "results/$host-$stamp.json: $!\n" unless defined $n;
    $written += $n;
}
$fh->sync or die "results/$host-$stamp.json: $!\n";
close $fh or die "results/$host-$stamp.json: $!\n";
print "written: results/$host-$stamp.json\n";
PERL
    echo "report onto the stick: exit $?"
    timeout 20 sync
    timeout 20 umount "$mnt" || timeout 20 umount -l "$mnt" || echo "the stick could not be unmounted"
  else
    echo "the stick's PROVDATA could not be mounted: nothing written"
  fi
  rmdir "$mnt" 2>/dev/null
  return 0
}
if [ ! -e "$report/stick" ]; then
  (stick_result /sys/block /run "$report") > "$report/stick" 2>&1 || true
fi
# doku-stick-result: end
