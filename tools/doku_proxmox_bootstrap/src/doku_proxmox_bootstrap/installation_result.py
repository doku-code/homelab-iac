"""The installation result (doku.installation-result/1): what the first boot recorded and the post-installation
verification found, bound to the plan that was installed (#1152).

build() is the producer: from the authorized plan, its deployment input, what the verification read over SSH (the
first-boot report /root/doku-install-report among it, report_of) and the installation's checks, it makes the result and
checks it against the schema before returning it. The report the first boot wrote onto the stick (read_report) never
enters a result: it is compared with what SSH shows (claim_check, a check of the verification), nothing more. A fact the report does not give in its expected form is null, never guessed, and fails the check that
reads it: a passed result has no null fact. The status is passed only when every check passed. read() is a consumer's
entry: the schema first (another major refused), then the duties the schema cannot state (CONSUMER_DUTIES).
"""
import datetime
import json
import re

from . import Refused, __version__, contracts, validation
from . import identity as machine
from .collector import identity_value, uuid_value
from .deployment_input import digest as input_digest
from .observation import printable
from .plan import CLOCK_SKEW, STAMP, bound as plan_bound, plan_digest

SCHEMA_ID = "doku.installation-result/1"
# The verification's checks every result carries (those of the installed system over SSH with the pinned key, #1107):
# a result without one of them would claim a verification that did not happen.
REQUIRED_CHECKS = ("installed.release", "installed.hostname", "installed.address", "installed.first_boot",
                   "installed.standalone", "installed.root_login", "installed.secrets", "installed.identity")
# What a consumer checks beyond the schema (read() does): the schema cannot say them, a copy of it alone accepts their
# violation (tests/fixtures/installation-result-contradictory.json is schema-valid and refused by read()).
CONSUMER_DUTIES = ("every check of REQUIRED_CHECKS is listed", "status is passed exactly when every listed check is ok",
                   "a passed result has no null fact (installed.hostname, installed.proxmox_ve, installed.cluster, "
                   "first_boot.finished) and lists at least one host key and one first-boot fact")
DETAIL_MAX = 200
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
DISKS_UDEV = ('for d in /sys/class/block/*; do [ -e "$d/device" ] || continue; udevadm info --query=property '
              '--path="$d"; echo "DOKU_REMOVABLE=$(cat "$d/removable")"; echo; done')
VERIFY_COMMANDS = {"hostname": "hostname -f", "pveversion": "pveversion -v", "addresses": "ip -j address", "sshd": "sshd -T",
                   "corosync": "test -e /etc/pve/corosync.conf && echo present || echo absent",
                   "status": f"cat {REPORT}/status", "done": f"cat {REPORT}/done", "cluster": f"cat {REPORT}/cluster",
                   "host_keys": f"cat {REPORT}/host-keys", "report_hostname": f"cat {REPORT}/hostname",
                   "report_pveversion": f"cat {REPORT}/pveversion",
                   # The firmware's identity, as the collector reads it (/sys/class/dmi/id, root only for the serial).
                   "system_uuid": "cat /sys/class/dmi/id/product_uuid", "system_serial": "cat /sys/class/dmi/id/product_serial",
                   # A machine identified by its components (identity.py, #1294): its memory modules, and each whole
                   # disk's udev properties with its removable flag, read as the collector reads them (review 5612, 4).
                   "memory": "dmidecode -t 17", "disks_udev": DISKS_UDEV}


def finished_at(done):
    """The first boot's `done` mark as a UTC time, or None when it is not one: the pattern alone lets an impossible date
    through (review 2, minor 1), so it is parsed too, here only, for the check and for build."""
    if not STAMP_RE.fullmatch(done or ""):
        return None
    try:
        return datetime.datetime.strptime(done, STAMP).replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def memory_serials(dmidecode_text):
    """The memory modules' serials in `dmidecode -t 17`, as the collector reads them (placeholders left out)."""
    return {s for s in (machine.plain(m.group(1)) for m in re.finditer(r"^\s*Serial Number:\s*(.*?)\s*$", dmidecode_text or "", re.M)) if s}


def disk_serials(udev_text):
    """The fixed disks' serials in DISKS_UDEV's output (blocks of KEY=value, one per whole disk): not removable, not on
    USB, the serial by identity.disk_serial, as the observation has it."""
    found = set()
    for block in (udev_text or "").split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if props.get("DOKU_REMOVABLE") == "0" and props.get("ID_BUS") != "usb" and machine.disk_serial(props):
            found.add(machine.disk_serial(props))
    return found


def identity_check(addresses_json, uuid_text, serial_text, bound, memory_text=None, disks_text=None):
    """installed.identity: the installed system is the machine the plan was bound to. The management card's MAC is on
    one of its interfaces (`ip -j address`), and the identity the plan names is the installed system's: every system
    identity (UUID, serial) the one its firmware reports, read and normalized as the collector does; or, for a machine
    identified by its components (identity.py), every wired card's address on one of its interfaces and a memory
    module's serial (a fixed disk's, from udev, when the plan names no module). The detail names no MAC, UUID or serial (the report
    prints every detail: review 2, minor 2); the values stay in the result's own fields."""
    try:
        cards = json.loads(addresses_json)
    except (TypeError, ValueError):
        cards = None
    macs = {str(c.get("address", "")).lower() for c in cards if isinstance(c, dict)} if isinstance(cards, list) else set()
    wanted = bound["system_identity"]
    card = bound["management_mac"] in macs
    if machine.form(wanted) == "components":
        found = sum(m in macs for m in wanted["wired_macs"])
        kind, serials, read = (("memory module", wanted["memory_serials"], memory_serials(memory_text)) if wanted["memory_serials"]
                               else ("fixed disk", wanted["disk_serials"], disk_serials(disks_text)))
        component = bool(set(serials) & read)
        return validation.check(card and found == len(wanted["wired_macs"]) and component,
                                f"management card {'found' if card else 'NOT found'}; identified by its cards and component "
                                f"serials: {found} of {len(wanted['wired_macs'])} wired cards found, a {kind} serial "
                                + ("matches" if component else "does NOT match"))
    seen = {"system_uuid": uuid_value(uuid_text), "system_serial": identity_value(first_line(serial_text) or None)}
    differs = sorted(k for k, v in wanted.items() if seen.get(k) != v)
    return validation.check(card and not differs and bool(wanted),
                            f"management card {'found' if card else 'NOT found'}; "
                            + ", ".join(f"{k.replace('system_', 'system ')} {'differs' if k in differs else 'matches'}"
                                        for k in sorted(wanted)))


def agreeing(found, ok, why):
    """A check that also needs the first-boot report to say what the live system says (review 1, finding 3)."""
    if found["ok"] and not ok:
        return validation.check(False, f"{found['detail']}; {why}")
    return found


def verification(document, observed, pinned_key, claimed=None):
    """The post-installation checks of REQUIRED_CHECKS from what the installed system showed: `observed` holds the output
    of each VERIFY_COMMANDS entry and of the two scans ("keys", "passwords"); `pinned_key` is the host key pinned
    before the connection (it must be listed in the first-boot report). `claimed`: the report the stick carried
    (read_report), when there is one: one more check, stick.report_agrees, failed on any difference (#1236 review 2,
    finding 5)."""
    host = document["host"]
    live_name, told_name = first_line(observed["hostname"]), first_line(observed["report_hostname"])
    live_pve, told_pve = proxmox_ve(observed["pveversion"]), proxmox_ve(observed["report_pveversion"])
    done = first_line(observed["done"])
    listed = {k["fingerprint"] for k in host_keys(observed["host_keys"])}
    checks = {
        "installed.release": agreeing(validation.release_check(observed["pveversion"], document["os"]["release"]),
                                      told_pve is not None and told_pve == live_pve,
                                      f"the first-boot report says proxmox-ve {told_pve or 'nothing usable'}"),
        "installed.hostname": agreeing(validation.hostname_check(observed["hostname"], f"{host['hostname']}.{host['domain']}"),
                                       bool(FQDN.fullmatch(told_name)) and told_name == live_name,
                                       f"the first-boot report says {printable(told_name)[:80]!r}"),
        "installed.address": validation.address_check(observed["addresses"], document["network"]["address"]),
        "installed.first_boot": agreeing(
            validation.first_boot_check(observed["status"], observed["done"], observed["host_keys"], pinned_key),
            finished_at(done) is not None and validation.fingerprint(pinned_key) in listed,
            "its done mark is not a UTC time" if finished_at(done) is None else "the pinned key's line is not readable"),
        "installed.identity": identity_check(observed["addresses"], observed.get("system_uuid"),
                                             observed.get("system_serial"), plan_bound(document),
                                             observed.get("memory"), observed.get("disks_udev")),
        "installed.standalone": validation.standalone_check(observed["cluster"], observed["corosync"].strip() == "present"),
        "installed.root_login": validation.root_login_check(observed["sshd"]),
        "installed.secrets": validation.secrets_check(observed["keys"], observed["passwords"]),
    }
    if claimed is not None:
        checks["stick.report_agrees"] = claim_check(claimed, observed, pinned_key)
    return checks


def report_of(observed):
    """The first-boot report {file name: text} as the verification read it."""
    return {"status": observed["status"], "done": observed["done"], "cluster": observed["cluster"],
            "host-keys": observed["host_keys"], "hostname": observed["report_hostname"],
            "pveversion": observed["report_pveversion"]}


FIRST_BOOT_REPORT = "doku.first-boot-report/1"
REPORT_ENTRIES = ("status", "done", "cluster", "host-keys", "hostname", "pveversion")
# The largest file first-boot.sh can write: six entries of at most 65536 characters, each escaped at most sixfold
# (\u00XX for a control character), and the JSON around them.
REPORT_FILE_MAX = 6 * 65536 * 6 + 4096


def read_report_file(path):
    """A doku.first-boot-report/1 from the stick's results/: a regular file, not a link, at most REPORT_FILE_MAX bytes,
    read without reading more (review 2, finding 5), then read_report."""
    import os
    import stat
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise Refused(f"{path}: not readable ({error.strerror})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Refused(f"{path}: not a regular file")
        data = b""
        while len(data) <= REPORT_FILE_MAX:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            data += chunk
    except OSError as error:
        raise Refused(f"{path}: not readable ({error.strerror})") from None
    finally:
        os.close(fd)
    if len(data) > REPORT_FILE_MAX:
        raise Refused(f"{path}: larger than {REPORT_FILE_MAX} bytes: not a first-boot report")
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused(f"{path}: not JSON") from None
    return read_report(document)


def read_report(document):
    """A doku.first-boot-report/1, as first boot wrote it onto the provisioning stick (#1236, comment 5493), in the
    shape build() and report_of() use {file name: text}. A claim, not a proof: anyone holding the stick can write one;
    nothing is marked installed from it alone (claim_check compares it with what SSH shows)."""
    contracts.check(document, FIRST_BOOT_REPORT, "the first-boot report from the stick")
    return {name: document[name] for name in REPORT_ENTRIES}


def claim_check(claimed, observed, pinned_key):
    """stick.report_agrees: the report the stick carries (read_report) is the one the verification read over SSH, entry
    by entry, and it lists the key SSH presented (pinned before the connection). An additional check beside
    REQUIRED_CHECKS, never one of them and never a reason to skip one."""
    seen = report_of(observed)
    differs = [name for name in REPORT_ENTRIES if claimed.get(name) != seen.get(name)]
    listed = validation.fingerprint(pinned_key) in {k["fingerprint"] for k in host_keys(claimed.get("host-keys"))}

    def both(name):  # the two values, each its first line, shortened: the detail is one line of at most DETAIL_MAX
        return (f"{name}: stick {printable(first_line(claimed.get(name)))[:40]!r}, "
                f"SSH {printable(first_line(seen.get(name)))[:40]!r}")
    return validation.check(not differs and listed,
                            ("the stick's report agrees with the installed system's" if not differs else
                             "the stick's report differs: " + "; ".join(both(name) for name in differs))
                            + ("; it lists the pinned key" if listed else "; it does NOT list the pinned key"))


def detail_text(value):
    """A check's detail as the result carries it: one printable line (text from the installed system can hold control
    characters or be long), at most DETAIL_MAX characters, never empty."""
    text = printable(" ".join(str(value or "").split()))
    return (text[:DETAIL_MAX - 1] + "…" if len(text) > DETAIL_MAX else text) or "(no detail)"


def null_facts(result):
    """The facts a passed result may not leave unknown (CONSUMER_DUTIES)."""
    i, boot = result["installed"], result["first_boot"]
    missing = [f"installed.{k}" for k in ("hostname", "proxmox_ve", "cluster") if i[k] is None]
    missing += ["first_boot.finished"] * (boot["finished"] is None)
    missing += ["installed.host_keys"] * (not i["host_keys"]) + ["first_boot.facts"] * (not boot["facts"])
    return missing


def build(plan, document, observed, checks, verified=None):
    """The result of installing `plan` (made from `document`): `observed` what the verification read over SSH (the
    first-boot report taken from it with report_of, never from the stick: #1236 review 2, finding 5), `checks` every
    check of the installation {name: {"ok", "detail"}} (the verification's REQUIRED_CHECKS among them).
    Refused when the plan is altered, the input is not the plan's, a required check is missing, the first boot finished
    before the plan was made (another plan's installation), or every check passed with a fact left unknown."""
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
    wanted = ("status", "done", "cluster", "host_keys", "report_hostname", "report_pveversion")
    if not isinstance(observed, dict) or any(not isinstance(observed.get(k), str) for k in wanted):
        raise Refused("the result is built from what the verification read over SSH, never from a report read off the "
                      "stick")
    report = report_of(observed)
    bound = plan["bound"]
    hostname, cluster, done = (first_line(report.get(n)) for n in ("hostname", "cluster", "done"))
    listed = [{"name": name, "ok": checks[name]["ok"] is True, "detail": detail_text(checks[name].get("detail"))}
              for name in sorted(checks)]
    finished = finished_at(done)
    if finished is not None:
        created = datetime.datetime.strptime(plan["created"], STAMP).replace(tzinfo=datetime.timezone.utc)
        if finished < created - CLOCK_SKEW:
            raise Refused(f"the first boot finished at {done}, before the plan was made ({plan['created']}): this is not "
                          "the installation of this plan")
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
        "first_boot": {"finished": done if finished is not None else None, "facts": facts(report.get("status"))},
        "checks": listed,
        "status": "passed" if all(c["ok"] for c in listed) else "failed",
        "verified": (verified or utcnow()).strftime(STAMP),
    }
    if result["status"] == "passed" and null_facts(result):
        raise Refused(f"every check passed but {', '.join(null_facts(result))} is unknown: a check that reads it is missing")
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
    if document["status"] == "passed" and null_facts(document):
        raise Refused(f"the installation result says passed with {', '.join(null_facts(document))} unknown")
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
