#!/usr/bin/python3
"""Local GeoIP databases of the firewall log pipeline (work package #399, docs/guides/firewall-log-pipeline.md).

Managed by Ansible (role alloy_agent), on the observability VM only. Alloy's stage.geoip opens
<directory>/city.mmdb and <directory>/asn.mmdb when it starts and refuses its whole configuration when one is
missing, so this program guarantees that both files always exist:

  ensure   writes an empty placeholder database (valid, answers nothing) for each file that is missing.
           Run before every start of Alloy (a drop-in of alloy.service) and by the role.
  update   downloads the configured source (sources.json: MaxMind GeoLite2 or DB-IP Lite), verifies it (MaxMind's
           SHA-256 file where there is one; always the database's own metadata: its type must be the expected one),
           replaces the file atomically and restarts Alloy when a file changed. With no source configured it
           replaces real databases by placeholders. When updates have failed for longer than max_age_days the real
           database is replaced by a placeholder (GeoLite2's licence: no copy older than 30 days after an update
           was due) and Alloy restarted: the events keep flowing, without GeoIP fields. Run by alloy-geoip.timer.

Nothing but the two databases' download URLs is ever contacted; no address seen in a log is sent anywhere. The
MaxMind credential is read from systemd's credential directory ($CREDENTIALS_DIRECTORY/maxmind,
"<account id>:<licence key>"), never from the command line or the environment, and is sent to MaxMind's host only
(not to the storage host its download redirects to). Standard library only.
"""
import base64
import datetime
import gzip
import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

CONFIG = os.environ.get("ALLOY_GEOIP_CONFIG", "/etc/alloy-geoip/sources.json")
KINDS = ("city", "asn")
# Types Alloy's GeoIP reader (geoip2-golang) accepts for a city and an ASN lookup, of the two sources.
EXPECTED_TYPES = {
    "city": ("GeoLite2-City", "DBIP-City-Lite"),
    "asn": ("GeoLite2-ASN", "DBIP-ASN-Lite", "DBIP-ASN-Lite (compat=GeoLite2-ASN)"),
}
PLACEHOLDER_TYPES = {"city": "GeoLite2-City", "asn": "GeoLite2-ASN"}
PLACEHOLDER_DESCRIPTION = "alloy-geoip placeholder: no data"
METADATA_MARKER = b"\xab\xcd\xefMaxMind.com"
TIMEOUT = 120
MAX_DOWNLOAD = 512 * 1024 * 1024


def log(message):
    print(f"alloy-geoip: {message}", flush=True)


# --- MaxMind DB format (https://maxmind.github.io/MaxMind-DB/): just enough to write an empty database and to read
# the metadata of a downloaded one.

def encode(value):
    if isinstance(value, str):
        data = value.encode()
        assert len(data) < 285
        if len(data) < 29:
            return bytes([(2 << 5) | len(data)]) + data
        return bytes([(2 << 5) | 29, len(data) - 29]) + data
    if isinstance(value, bool):
        raise TypeError("no booleans in the metadata written here")
    if isinstance(value, int):
        assert 0 <= value < 2**32
        data = value.to_bytes(4, "big").lstrip(b"\0")
        return bytes([(6 << 5) | len(data)]) + data
    if isinstance(value, dict):
        assert len(value) < 29
        return bytes([(7 << 5) | len(value)]) + b"".join(encode(k) + encode(v) for k, v in value.items())
    if isinstance(value, list):
        assert len(value) < 29
        return bytes([len(value), 11 - 7]) + b"".join(encode(v) for v in value)
    raise TypeError(type(value))


def placeholder(kind, build_epoch=None):
    """An IPv6 database with one node whose two records both mean "no data": every lookup answers nothing."""
    node_count, record_size = 1, 24
    tree = node_count.to_bytes(3, "big") * 2
    metadata = {
        "binary_format_major_version": 2,
        "binary_format_minor_version": 0,
        "build_epoch": int(time.time()) if build_epoch is None else build_epoch,
        "database_type": PLACEHOLDER_TYPES[kind],
        "description": {"en": PLACEHOLDER_DESCRIPTION},
        "ip_version": 6,
        "languages": ["en"],
        "node_count": node_count,
        "record_size": record_size,
    }
    return tree + b"\0" * 16 + METADATA_MARKER + encode(metadata)


def decode(data, offset, base):
    """One value at offset; pointers are relative to base (the start of the section being read)."""
    control = data[offset]
    offset += 1
    kind = control >> 5
    if kind == 0:
        kind = 7 + data[offset]
        offset += 1
    size = control & 0x1F
    if kind == 1:
        length, high = ((size >> 3) & 3) + 1, size & 7
        raw = data[offset:offset + length]
        pointer = int.from_bytes(raw, "big")
        pointer = (pointer if length == 4 else (high << (8 * length)) | pointer) + (0, 2048, 526336, 0)[length - 1]
        value, _ = decode(data, base + pointer, base)
        return value, offset + length
    if size >= 29:
        extra = size - 28
        value = int.from_bytes(data[offset:offset + extra], "big")
        offset += extra
        size = {1: 29, 2: 285, 3: 65821}[extra] + value
    if kind == 2:
        return data[offset:offset + size].decode(), offset + size
    if kind == 3:
        return struct.unpack(">d", data[offset:offset + 8])[0], offset + 8
    if kind == 4:
        return data[offset:offset + size], offset + size
    if kind in (5, 6, 9, 10):
        return int.from_bytes(data[offset:offset + size], "big"), offset + size
    if kind == 8:
        return int.from_bytes(data[offset:offset + size], "big", signed=True), offset + size
    if kind == 7:
        result = {}
        for _ in range(size):
            key, offset = decode(data, offset, base)
            result[key], offset = decode(data, offset, base)
        return result, offset
    if kind == 11:
        items = []
        for _ in range(size):
            item, offset = decode(data, offset, base)
            items.append(item)
        return items, offset
    if kind == 14:
        return bool(size), offset
    if kind == 15:
        return struct.unpack(">f", data[offset:offset + 4])[0], offset + 4
    raise ValueError(f"unknown type {kind}")


def metadata(data):
    position = data.rfind(METADATA_MARKER, max(0, len(data) - 128 * 1024))
    if position < 0:
        raise ValueError("not a MaxMind DB file (no metadata marker)")
    start = position + len(METADATA_MARKER)
    value, _ = decode(data, start, start)
    if not isinstance(value, dict):
        raise ValueError("metadata is not a map")
    for key in ("node_count", "record_size", "ip_version", "database_type", "binary_format_major_version"):
        if key not in value:
            raise ValueError(f"metadata without {key}")
    if value["binary_format_major_version"] != 2 or value["record_size"] not in (24, 28, 32):
        raise ValueError("unsupported MaxMind DB format")
    tree = value["node_count"] * value["record_size"] // 4
    if tree + 16 > position:
        raise ValueError("search tree larger than the file")
    return value


def is_placeholder(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read(4096)
        return metadata(data).get("description", {}).get("en") == PLACEHOLDER_DESCRIPTION
    except (OSError, ValueError):
        return False


def install(directory, kind, data):
    """Write the file next to its final name, then rename: Alloy never sees half a database."""
    with tempfile.NamedTemporaryFile(dir=directory, prefix=f".{kind}.", suffix=".tmp", delete=False) as handle:
        handle.write(data)
        temporary = handle.name
    os.chmod(temporary, 0o644)
    os.replace(temporary, os.path.join(directory, f"{kind}.mmdb"))


# --- configuration and state

def load_config():
    with open(CONFIG, encoding="utf-8") as handle:
        config = json.load(handle)
    config.setdefault("directory", "/var/lib/alloy-geoip")
    config.setdefault("max_age_days", 30)
    config.setdefault("source", "")
    config.setdefault("sources", {})
    return config


def state_path(config):
    return os.path.join(config["directory"], "state.json")


def load_state(config):
    try:
        with open(state_path(config), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def save_state(config, state):
    path = state_path(config)
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    os.replace(path + ".tmp", path)


def ensure(config):
    directory = config["directory"]
    os.makedirs(directory, mode=0o755, exist_ok=True)
    written = []
    for kind in KINDS:
        if not os.path.exists(os.path.join(directory, f"{kind}.mmdb")):
            install(directory, kind, placeholder(kind))
            written.append(kind)
    if written:
        log(f"placeholder written for {', '.join(written)} (no database yet: events carry no GeoIP fields)")
    return written


# --- download

class NoCredentialRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect without the Authorization header (MaxMind redirects to its storage host)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            for name in list(new.headers):
                if name.lower() == "authorization":
                    del new.headers[name]
        return new


def credential(source):
    if not source.get("credential"):
        return None
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        raise RuntimeError("the source needs a credential and systemd passed none (LoadCredential=maxmind)")
    with open(os.path.join(directory, "maxmind"), encoding="utf-8") as handle:
        value = handle.read().strip()
    if ":" not in value:
        raise RuntimeError("the credential is not <account id>:<licence key>")
    return "Basic " + base64.b64encode(value.encode()).decode()


def fetch(url, authorization, if_modified_since=None):
    request = urllib.request.Request(url, headers={"User-Agent": "alloy-geoip"})
    if authorization:
        request.add_unredirected_header("Authorization", authorization)
    if if_modified_since:
        request.add_header("If-Modified-Since", if_modified_since)
    opener = urllib.request.build_opener(NoCredentialRedirect())
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_DOWNLOAD + 1)
            if len(data) > MAX_DOWNLOAD:
                raise RuntimeError(f"{redact(url)}: larger than {MAX_DOWNLOAD} bytes")
            return data, response.headers.get("Last-Modified")
    except urllib.error.HTTPError as error:
        if error.code == 304:
            return None, if_modified_since
        raise RuntimeError(f"{redact(url)}: HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise RuntimeError(f"{redact(url)}: {getattr(error, 'reason', error)}") from None


def redact(url):
    return url.split("?", 1)[0] + ("?…" if "?" in url else "")


def months(now):
    first = now.replace(day=1)
    previous = (first - datetime.timedelta(days=1)).replace(day=1)
    return [first.strftime("%Y-%m"), previous.strftime("%Y-%m")]


def extract(kind, data, packaging):
    if packaging == "tar.gz":
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            members = [m for m in archive.getmembers() if m.isfile() and m.name.endswith(".mmdb")]
            if len(members) != 1:
                raise RuntimeError(f"{kind}: {len(members)} .mmdb files in the archive")
            return archive.extractfile(members[0]).read()
    if packaging == "gz":
        return gzip.decompress(data)
    if packaging == "mmdb":
        return data
    raise RuntimeError(f"{kind}: unknown packaging {packaging}")


def download(kind, source, authorization, remembered):
    """The database of one kind, or None when the source has nothing newer than what remembered describes."""
    spec = source["databases"][kind]
    urls = [spec["url"].format(month=month) for month in months(datetime.datetime.now(datetime.timezone.utc))] \
        if "{month}" in spec["url"] else [spec["url"]]
    errors = []
    for url in urls:
        same = remembered.get("url") == url
        try:
            data, last_modified = fetch(url, authorization, remembered.get("last_modified") if same else None)
        except RuntimeError as error:
            errors.append(str(error))
            continue
        if data is None:
            return None, {"url": url, "last_modified": last_modified}
        if spec.get("sha256_url"):
            expected, _ = fetch(spec["sha256_url"], authorization)
            digest = expected.decode().split()[0].lower() if expected else ""
            if hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError(f"{kind}: SHA-256 differs from the published one")
        database = extract(kind, data, spec["packaging"])
        found = metadata(database)["database_type"]
        if found not in EXPECTED_TYPES[kind]:
            raise RuntimeError(f"{kind}: database type {found!r}, expected one of {EXPECTED_TYPES[kind]}")
        return database, {"url": url, "last_modified": last_modified}
    raise RuntimeError("; ".join(errors))


def restart_alloy():
    subprocess.run(["systemctl", "try-restart", "alloy.service"], check=True)
    log("Alloy restarted to load the databases")


def update(config):
    ensure(config)
    directory = config["directory"]
    state = load_state(config)
    now = time.time()
    changed, failed = [], []
    name = config["source"]
    if not name:
        for kind in KINDS:
            if not is_placeholder(os.path.join(directory, f"{kind}.mmdb")):
                install(directory, kind, placeholder(kind))
                changed.append(kind)
                log(f"{kind}: no source configured, database replaced by the placeholder")
        save_state(config, {})
    else:
        source = config["sources"][name]
        authorization = credential(source)
        for kind in KINDS:
            entry = state.get(kind, {})
            if entry.get("source") != name:
                entry = {}
            try:
                database, remembered = download(kind, source, authorization, entry)
            except (RuntimeError, ValueError, OSError, tarfile.TarError, EOFError) as error:
                failed.append(kind)
                log(f"{kind}: update failed: {error}")
                state[kind] = entry
                continue
            entry.update(remembered, source=name, checked=now)
            if database is not None:
                install(directory, kind, database)
                entry["installed"] = now
                changed.append(kind)
                log(f"{kind}: {name} database installed ({len(database)} bytes)")
            else:
                log(f"{kind}: {name} database unchanged")
            state[kind] = entry
        limit = config["max_age_days"] * 86400
        for kind in failed:
            path = os.path.join(directory, f"{kind}.mmdb")
            checked = state[kind].get("checked") or os.path.getmtime(path)
            if limit and now - checked > limit and not is_placeholder(path):
                install(directory, kind, placeholder(kind))
                state[kind] = {}
                changed.append(kind)
                log(f"{kind}: no successful update for {config['max_age_days']} days: database replaced by the placeholder")
        save_state(config, state)
    if changed:
        restart_alloy()
    return 1 if failed else 0


def main(argv):
    if len(argv) != 2 or argv[1] not in ("ensure", "update"):
        print("usage: alloy-geoip ensure|update", file=sys.stderr)
        return 2
    config = load_config()
    if argv[1] == "ensure":
        ensure(config)
        return 0
    return update(config)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
