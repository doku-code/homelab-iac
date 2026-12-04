"""Prove the merge gate's steps-unit network rules on this kernel (TASK-064; run inside the unit, as the gate).

Run by ansible/roles/agent_worker (merge_gate.yml) in a transient unit with the steps unit's IPAddressDeny=,
IPAddressAllow= and RestrictAddressFamilies= (GATE_NETWORK in scripts/merge-gate-steps.py). Standard library only.
Prints one line per target and ends with `network-ok` (exit 0) or `network-FAIL: ...` (exit 1).

Assumptions (Linux cgroup BPF egress filter, which IPAddressDeny= installs):
- A UDP datagram the egress filter drops makes sendto() fail with EPERM at once: the drop is returned to the
  sending socket. An unfiltered datagram to a routed address is sent (sendto returns its length), whether or not
  anything listens. So for UDP: EPERM = filtered, sent = NOT filtered. ENETUNREACH, EHOSTUNREACH, EADDRNOTAVAIL
  and EINVAL come from routing, before the filter: the packet goes nowhere, but that proves nothing about the
  filter ("unroutable"); accepted only where the host may lack the route (IPv6 outside loopback).
- TCP is retransmitted after a dropped SYN, so a filtered connect times out (or fails with EPERM); on loopback an
  unfiltered connect to a closed port fails at once with ECONNREFUSED, and to an open one succeeds. So on
  loopback: timeout or EPERM = filtered, refused or connected = NOT filtered. Elsewhere a timeout is ambiguous (a
  silent host), so TCP is only used on loopback.
- The resolver stub 127.0.0.53 is allowed (IPAddressAllow= wins over IPAddressDeny=): a DNS query for
  `localhost.` gets an answer from systemd-resolved without any upstream server. That is the positive control:
  the filter is per address, and DNS, which the steps need, works.
- A family outside RestrictAddressFamilies= fails with EAFNOSUPPORT (AF_PACKET).
Port 9 (discard) is used for every target, so an unfiltered datagram does nothing anywhere.
"""
import errno
import os
import socket
import struct
import sys
import time

PORT = 9
# (address, required): required targets must be filtered; the others may also be unroutable on this host.
UDP_TARGETS = (
    ("127.0.0.1", True), ("127.1.2.3", True), ("10.0.0.1", True), ("172.16.0.1", True), ("192.168.0.1", True),
    ("100.64.0.1", True), ("169.254.169.254", True), ("224.0.0.251", True),
    ("::1", False), ("fd00::1", False), ("ff02::1", False), ("fe80::1", False),
)
TCP_LOOPBACK = ("127.0.0.1", "::1")
ROUTING = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL, errno.EINVAL, errno.EAFNOSUPPORT}


def udp(address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.sendto(b"merge-gate network probe", (address, PORT))
    except PermissionError:
        return "filtered"
    except OSError as error:
        return "unroutable" if error.errno in ROUTING else f"error {errno.errorcode.get(error.errno, error.errno)}"
    return "sent"


def tcp(address, timeout=3.0):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        sock = socket.socket(family, socket.SOCK_STREAM)
    except OSError as error:
        return "unroutable" if error.errno in ROUTING else f"error {error}"
    sock.settimeout(timeout)
    try:
        sock.connect((address, PORT))
    except PermissionError:
        return "filtered"
    except (socket.timeout, TimeoutError):
        return "filtered"
    except ConnectionRefusedError:
        return "refused"
    except OSError as error:
        return "unroutable" if error.errno in ROUTING else f"error {errno.errorcode.get(error.errno, error.errno)}"
    finally:
        sock.close()
    return "connected"


def dns_localhost(server="127.0.0.53", timeout=3.0):
    """'answered' when the stub replies to a query for localhost. A with the same id, else the reason."""
    ident = os.getpid() & 0xFFFF
    query = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + b"\x09localhost\x00" + struct.pack(">HH", 1, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(query, (server, 53))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                reply = sock.recv(512)
                if len(reply) >= 12 and struct.unpack(">H", reply[:2])[0] == ident and reply[2] & 0x80:
                    return "answered"
    except PermissionError:
        return "filtered"
    except (socket.timeout, TimeoutError):
        return "no answer"
    except OSError as error:
        return f"error {errno.errorcode.get(error.errno, error.errno)}"
    return "no answer"


def main():
    problems = []
    for address, required in UDP_TARGETS:
        result = udp(address)
        print(f"udp {address}:{PORT} {result}")
        if result != "filtered" and (required or result != "unroutable"):
            problems.append(f"udp {address} {result}")
    for address in TCP_LOOPBACK:
        result = tcp(address)
        print(f"tcp {address}:{PORT} {result}")
        if result != "filtered" and not (address == "::1" and result == "unroutable"):
            problems.append(f"tcp {address} {result}")
    result = dns_localhost()
    print(f"dns 127.0.0.53:53 {result} (allowed: the positive control)")
    if result != "answered":
        problems.append(f"the allowed resolver stub 127.0.0.53: {result}")
    try:
        socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM).close()
    except OSError as error:
        name = errno.errorcode.get(error.errno, error.errno)
        print(f"AF_PACKET {name}")
        if error.errno != errno.EAFNOSUPPORT:
            problems.append(f"AF_PACKET {name}")
    else:
        print("AF_PACKET available")
        problems.append("AF_PACKET available")
    print("network-FAIL: " + "; ".join(problems) if problems else "network-ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
