"""The installation result (doku.installation-result/1): what the first boot recorded and the post-installation
verification found, bound to the plan that was installed (#1152).

build() is the producer: from the authorized plan, its deployment input, the first-boot report (/root/doku-install-report,
one text per file name) and the verification's checks, it makes the result and checks it against the schema before
returning it. A fact the report does not give in its expected form is null, never guessed; the status is passed only
when every check passed. read() is a consumer's entry: the schema first, another major refused.
"""
import datetime
import re

from . import Refused, __version__, contracts, validation
from .deployment_input import digest as input_digest
from .plan import STAMP, plan_digest

SCHEMA_ID = "doku.installation-result/1"
# The verification's checks every result carries (those of the installed system over SSH with the pinned key, #1107):
# a result without one of them would claim a verification that did not happen.
REQUIRED_CHECKS = ("installed.release", "installed.hostname", "installed.address", "installed.first_boot",
                   "installed.standalone", "installed.root_login", "installed.secrets")
FQDN = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
STAMP_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# ssh-keygen -l: "<bits> SHA256:<43> <comment> (<TYPE>)".
KEY_LINE = re.compile(r"([0-9]+) (SHA256:[A-Za-z0-9+/]{43}) .*\(([A-Z0-9-]{1,16})\)")
FACT_LINE = re.compile(r"([a-z0-9-]{1,32}) ([0-9]{1,3})")


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def first_line(text):
    lines = (text or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def facts(status_text):
    """The report's `status`: one "<fact> <exit status>" line each, in the order they ran."""
    return [{"name": m.group(1), "exit": int(m.group(2))}
            for m in (FACT_LINE.fullmatch(line.strip()) for line in (status_text or "").splitlines()) if m]


def host_keys(text):
    return [{"type": m.group(3), "bits": int(m.group(1)), "fingerprint": m.group(2)}
            for m in (KEY_LINE.fullmatch(line.strip()) for line in (text or "").splitlines()) if m]


def proxmox_ve(pveversion_text):
    found = re.search(r"^proxmox-ve: ([0-9]+\.[0-9]+\.[0-9]+)", pveversion_text or "", re.M)
    return found.group(1) if found else None


# What the verification reads on the installed system, as root over SSH with the pinned key: the system itself and its
# first-boot report. The two scans are validation.private_key_scan_command() and validation.password_scan_command().
REPORT = "/root/doku-install-report"
VERIFY_COMMANDS = {"hostname": "hostname -f", "pveversion": "pveversion -v", "addresses": "ip -j address", "sshd": "sshd -T",
                   "corosync": "test -e /etc/pve/corosync.conf && echo present || echo absent",
                   "status": f"cat {REPORT}/status", "done": f"cat {REPORT}/done", "cluster": f"cat {REPORT}/cluster",
                   "host_keys": f"cat {REPORT}/host-keys", "report_hostname": f"cat {REPORT}/hostname",
                   "report_pveversion": f"cat {REPORT}/pveversion"}


def verification(document, observed, pinned_key):
    """The post-installation checks of REQUIRED_CHECKS from what the installed system showed: `observed` holds the output
    of each VERIFY_COMMANDS entry and of the two scans ("keys", "passwords"); `pinned_key` is the host key pinned
    before the connection (it must be listed in the first-boot report)."""
    host = document["host"]
    return {
        "installed.release": validation.release_check(observed["pveversion"], document["os"]["release"]),
        "installed.hostname": validation.hostname_check(observed["hostname"], f"{host['hostname']}.{host['domain']}"),
        "installed.address": validation.address_check(observed["addresses"], document["network"]["address"]),
        "installed.first_boot": validation.first_boot_check(observed["status"], observed["done"], observed["host_keys"],
                                                            pinned_key),
        "installed.standalone": validation.standalone_check(observed["cluster"], observed["corosync"].strip() == "present"),
        "installed.root_login": validation.root_login_check(observed["sshd"]),
        "installed.secrets": validation.secrets_check(observed["keys"], observed["passwords"]),
    }


def report_of(observed):
    """The first-boot report {file name: text} as the verification read it."""
    return {"status": observed["status"], "done": observed["done"], "cluster": observed["cluster"],
            "host-keys": observed["host_keys"], "hostname": observed["report_hostname"],
            "pveversion": observed["report_pveversion"]}


def build(plan, document, report, checks, verified=None):
    """The result of installing `plan` (made from `document`): `report` the first-boot report {file name: text},
    `checks` the verification's {name: {"ok", "detail"}}. Refused when the plan is altered, the input is not the plan's
    or a required check is missing."""
    try:
        intact = isinstance(plan, dict) and plan.get("digest") == plan_digest(plan)
    except (KeyError, TypeError):
        intact = False
    if not intact:
        raise Refused("the plan is altered or incomplete: its digest does not match its content")
    if plan["digests"]["input"] != input_digest(document):
        raise Refused("the deployment input is not the one the plan was made from")
    missing = [name for name in REQUIRED_CHECKS if name not in checks]
    if missing:
        raise Refused(f"the verification is incomplete: no {', '.join(missing)}")
    bound = plan["bound"]
    hostname, cluster, done = (first_line(report.get(n)) for n in ("hostname", "cluster", "done"))
    listed = [{"name": name, "ok": checks[name]["ok"] is True, "detail": str(checks[name].get("detail", ""))}
              for name in sorted(checks)]
    result = {
        "schema": SCHEMA_ID,
        "generator": __version__,
        "plan_digest": plan["digest"],
        "device": {"netbox_device_id": bound["netbox_device_id"], "asset_tag": bound["asset_tag"],
                   "system_identity": dict(bound["system_identity"])},
        "installed": {
            "hostname": hostname if FQDN.fullmatch(hostname) else None,
            "release": document["os"]["release"],
            "proxmox_ve": proxmox_ve(report.get("pveversion")),
            "address": document["network"]["address"],
            "management_mac": bound["management_mac"],
            "host_keys": host_keys(report.get("host-keys")),
            "cluster": cluster if cluster in ("standalone", "member") else None,
        },
        "first_boot": {"finished": done if STAMP_RE.fullmatch(done) else None, "facts": facts(report.get("status"))},
        "checks": listed,
        "status": "passed" if all(c["ok"] for c in listed) else "failed",
        "verified": (verified or utcnow()).strftime(STAMP),
    }
    return contracts.check(result, SCHEMA_ID, "the installation result")


def read(document):
    """A result as a consumer takes it: the schema first (another major refused), then that it says what it claims."""
    contracts.check(document, SCHEMA_ID, "the installation result")
    claimed = "passed" if all(c["ok"] for c in document["checks"]) else "failed"
    if document["status"] != claimed:
        raise Refused(f"the installation result says {document['status']} where its checks say {claimed}")
    names = {c["name"] for c in document["checks"]}
    missing = [name for name in REQUIRED_CHECKS if name not in names]
    if missing:
        raise Refused(f"the installation result lacks the checks {', '.join(missing)}")
    return document


def summary(result):
    """The report's lines for a result (consumer: read() first)."""
    result = read(result)
    i, failed = result["installed"], [c["name"] for c in result["checks"] if not c["ok"]]
    return [f"Installation result ({SCHEMA_ID}): {result['status']}, verified {result['verified']}, plan "
            f"{result['plan_digest'][:16]}…",
            f"- device {result['device']['netbox_device_id']} ({result['device']['asset_tag']}): {i['hostname'] or 'no hostname'}"
            f", {i['address']}, Proxmox VE {i['release']} (proxmox-ve {i['proxmox_ve'] or 'unknown'}), {i['cluster'] or 'cluster unknown'}",
            f"- first boot finished {result['first_boot']['finished'] or 'never'}; "
            f"{len(i['host_keys'])} host key(s); " + (f"failed: {', '.join(failed)}" if failed else "every check passed")]
