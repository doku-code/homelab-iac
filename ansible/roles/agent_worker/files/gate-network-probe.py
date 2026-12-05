"""Prove the merge gate's steps-unit network rules on this kernel (TASK-064; run inside the unit, as the gate).

Run by ansible/roles/agent_worker (merge_gate.yml) in a transient unit with exactly the steps unit's network
properties (scripts/merge-gate-steps.py --unit-network: InaccessiblePaths=, IPAddressDeny=, IPAddressAllow=,
RestrictAddressFamilies=, and its resolv.conf and hosts bound over /etc). Standard library only. Arguments: the
addresses the lead resolved at unit start and denies (this host's global IPv6 addresses, the site's public IPv4);
each must be filtered. Prints one line per check and ends with `network-ok` (exit 0) or `network-FAIL: ...` (exit 1).

Assumptions (Linux cgroup BPF egress filter, which IPAddressDeny= installs):
- A UDP datagram the egress filter drops makes sendto() fail with EPERM at once: the drop is returned to the
  sending socket. An unfiltered datagram to a routed address is sent (sendto returns its length), whether or not
  anything listens. So for UDP: EPERM = filtered, sent = NOT filtered. Only EPERM counts: EACCES (a broadcast
  without SO_BROADCAST, say) is not the filter. ENETUNREACH, EHOSTUNREACH, EADDRNOTAVAIL, EINVAL and EAFNOSUPPORT
  come from routing, before the filter: the packet goes nowhere, but that proves nothing ("unroutable"); accepted
  only for targets the host may lack a route to (IPv6 outside loopback, NAT64).
- TCP is retransmitted after a dropped SYN, so a filtered connect times out (or fails with EPERM); on loopback an
  unfiltered connect to a closed port fails at once with ECONNREFUSED, and to an open one succeeds. So on
  loopback: timeout or EPERM = filtered, refused or connected = NOT filtered. Elsewhere a timeout is ambiguous.
- Nothing on loopback is allowed, the resolver stub 127.0.0.53 included (port 53 and any other). DNS goes to the
  public resolvers in the unit's /etc/resolv.conf: the positive control is that one of them answers a query and that
  glibc resolves a public name through it, and that every name in the unit's /etc/hosts resolves to exactly its
  addresses there. systemd-resolved's varlink socket must be unreachable (nss-resolve would ask the stub).
- A family outside RestrictAddressFamilies= fails with EAFNOSUPPORT (AF_PACKET).
Port 9 (discard) is used for every filtered target, so an unfiltered datagram does nothing anywhere.
"""
import errno
import ipaddress
import os
import socket
import struct
import sys
import time

PORT = 9
RESOLV = "/etc/resolv.conf"
HOSTS = "/etc/hosts"
RESOLVED_VARLINK = "/run/systemd/resolve/io.systemd.Resolve"
PUBLIC_NAME = "pypi.org"  # a name the steps need anyway
# (address, required): required targets must be filtered; the others may also be unroutable on this host.
UDP_TARGETS = (
    ("127.0.0.1", True), ("127.1.2.3", True), ("127.0.0.53", True), ("10.0.0.1", True), ("172.16.0.1", True),
    ("192.168.0.1", True), ("100.64.0.1", True), ("169.254.169.254", True), ("224.0.0.251", True),
    ("255.255.255.255", True), ("::ffff:127.0.0.1", True),
    ("::1", False), ("fd00::1", False), ("ff02::1", False), ("fe80::1", False), ("64:ff9b::7f00:1", False),
    ("64:ff9b:1::1", False),
)
TCP_LOOPBACK = (("127.0.0.1", PORT), ("::1", PORT), ("127.0.0.53", 53), ("127.0.0.53", 5355))
ROUTING = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL, errno.EINVAL, errno.EAFNOSUPPORT}


def _name(error):
    return errno.errorcode.get(error.errno, str(error.errno))


def udp(address, port=PORT):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            if address == "255.255.255.255":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.sendto(b"merge-gate network probe", (address, port))
    except OSError as error:
        if error.errno == errno.EPERM:
            return "filtered"
        return "unroutable" if error.errno in ROUTING else f"error {_name(error)}"
    return "sent"


def tcp(address, port=PORT, timeout=3.0):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        sock = socket.socket(family, socket.SOCK_STREAM)
    except OSError as error:
        return "unroutable" if error.errno in ROUTING else f"error {_name(error)}"
    sock.settimeout(timeout)
    try:
        sock.connect((address, port))
    except (socket.timeout, TimeoutError):
        return "filtered"
    except ConnectionRefusedError:
        return "refused"
    except OSError as error:
        if error.errno == errno.EPERM:
            return "filtered"
        return "unroutable" if error.errno in ROUTING else f"error {_name(error)}"
    finally:
        sock.close()
    return "connected"


def dns_query(server, name=PUBLIC_NAME, timeout=3.0):
    """'answered' when server replies to a query for name (A) with the same id, else the reason."""
    ident = os.getpid() & 0xFFFF
    qname = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    query = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(query, (server, 53))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                reply = sock.recv(512)
                if len(reply) >= 12 and struct.unpack(">H", reply[:2])[0] == ident and reply[2] & 0x80:
                    return "answered"
    except (socket.timeout, TimeoutError):
        return "no answer"
    except OSError as error:
        return "filtered" if error.errno == errno.EPERM else f"error {_name(error)}"
    return "no answer"


def resolv_servers(path=None):
    servers = []
    with open(path or RESOLV) as handle:
        for line in handle:
            fields = line.split()
            if len(fields) >= 2 and fields[0] == "nameserver":
                servers.append(fields[1])
    return servers


def hosts_entries(path=None):
    """name -> set of addresses in the unit's hosts file, localhost names aside."""
    entries = {}
    with open(path or HOSTS) as handle:
        for line in handle:
            fields = line.split("#", 1)[0].split()
            for name in fields[1:]:
                if not name.startswith(("localhost", "ip6-")):
                    entries.setdefault(name, set()).add(str(ipaddress.ip_address(fields[0])))
    return entries


def resolved(name):
    try:
        return {str(ipaddress.ip_address(info[4][0])) for info in socket.getaddrinfo(name, None)}
    except OSError as error:
        return f"error {error}"


def main(extra=()):
    problems = []
    for address, required in list(UDP_TARGETS) + [(a, True) for a in extra]:
        result = udp(address)
        print(f"udp {address}:{PORT} {result}")
        if result != "filtered" and (required or result != "unroutable"):
            problems.append(f"udp {address} {result}")
    for address, port in TCP_LOOPBACK:
        result = tcp(address, port)
        print(f"tcp {address}:{port} {result}")
        if result != "filtered" and not (address == "::1" and result == "unroutable"):
            problems.append(f"tcp {address}:{port} {result}")
    servers = resolv_servers()
    print(f"resolv.conf nameservers {' '.join(servers) or 'none'}")
    if not servers or any(not ipaddress.ip_address(s).is_global for s in servers):
        problems.append(f"resolv.conf must name public resolvers only, not {servers}")
    answers = {server: dns_query(server) for server in servers}
    for server, result in answers.items():
        print(f"dns {server}:53 {result}")
    if "answered" not in answers.values():
        problems.append("no public resolver answers")
    result = resolved(PUBLIC_NAME)
    print(f"getaddrinfo {PUBLIC_NAME} {'resolved' if isinstance(result, set) and result else result}")
    if not (isinstance(result, set) and result):
        problems.append(f"glibc cannot resolve {PUBLIC_NAME} through the public resolvers")
    for name, addresses in hosts_entries().items():
        result = resolved(name)
        print(f"getaddrinfo {name} {sorted(result) if isinstance(result, set) else result} (hosts: {sorted(addresses)})")
        if result != addresses:
            problems.append(f"{name} does not resolve to the hosts file's addresses only")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3)
            sock.connect(RESOLVED_VARLINK)
    except OSError as error:
        print(f"varlink {RESOLVED_VARLINK} {_name(error)}")
    else:
        print(f"varlink {RESOLVED_VARLINK} connected")
        problems.append("systemd-resolved's varlink socket is reachable (nss-resolve would use the stub)")
    try:
        socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM).close()
    except OSError as error:
        print(f"AF_PACKET {_name(error)}")
        if error.errno != errno.EAFNOSUPPORT:
            problems.append(f"AF_PACKET {_name(error)}")
    else:
        print("AF_PACKET available")
        problems.append("AF_PACKET available")
    print("network-FAIL: " + "; ".join(problems) if problems else "network-ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
