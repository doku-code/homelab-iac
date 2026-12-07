#!/usr/bin/env python3
"""Upload a DokuLab package release from the workstation, after checking it against the tagged source (TASK-113).

The packages released this way, and where (REPOSITORIES): the three SDKs, whose repository and registry are both
doku-automation's, and the engineering toolkit doku-engineering (TASK-110), whose repository is
doku-platform/doku-engineering and whose registry is doku-automation's, the one index every consumer reads.

No runner and no Forgejo secret holds the package upload credential: the lead runs this under
`scripts/secrets.py run /forgejo-packages -- make sdk-release-upload SDK=<repository> TAG=vX.Y.Z SDK_RELEASE_UPLOAD_APPROVED=yes`.
Without the approval it is a plan: every step but the upload, no credential needed.

  1. the tag on Forgejo (anonymous API read), its commit on the repository's default branch: checked in a bare,
     anonymous clone with no user or system git configuration (no credential helper);
  2. the successful `release.yml` run of that commit and tag, and its artifact `dist` (anonymous API reads:
     GET /repos/{owner}/{repo}/actions/runs?event=push&head_sha=…, …/runs/{run}/artifacts?name=dist,
     …/artifacts/{id}/zip, Forgejo 17.0.1);
  3. the two files checked with scripts/sdk_release_check.py against `git archive` of the tag: the archive is only
     read, nothing of the SDK repository is installed, built or run here;
  4. the registry must not hold the version yet; then twine from requirements-sdk-upload.txt (hash-locked) uploads
     both files, the credential passed through twine's environment only; the registry's files read back must have
     the sha256 that was checked.

The credential (PACKAGE_UPLOAD_USER, PACKAGE_UPLOAD_TOKEN) is read from the environment, never an argument, and
never printed: twine's output is shown with both values replaced.

    sdk-release-upload.py --repository doku-netbox-sdk --tag v0.2.2 [--upload --twine PATH]
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import html.parser
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = "doku-automation"  # the package registry every consumer installs from (requirements-doku.txt)


@dataclasses.dataclass(frozen=True)
class Repository:
    owner: str  # the Forgejo owner of the repository: its tag, its release run and its artifact are read there
    distribution: str
    registry: str  # the Forgejo owner whose package registry receives the upload


# Only these are released this way; anything else is refused before any read.
REPOSITORIES = {
    "doku-secrets-sdk": Repository("doku-automation", "doku-secrets", REGISTRY),
    "doku-netbox-sdk": Repository("doku-automation", "doku-netbox", REGISTRY),
    "doku-plane-sdk": Repository("doku-automation", "doku-plane", REGISTRY),
    "doku-engineering": Repository("doku-platform", "doku-engineering", REGISTRY),
}
WORKFLOW = "release.yml"
ARTIFACT = "dist"
CREDENTIAL = ("PACKAGE_UPLOAD_USER", "PACKAGE_UPLOAD_TOKEN")
MAX_BYTES = 64 * 1024 * 1024


def load_checker():
    spec = importlib.util.spec_from_file_location("sdk_release_check", ROOT / "scripts" / "sdk_release_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load_checker()


class Stop(Exception):
    pass


FORGEJO = "https://git.doku-lab.net"
LOOPBACK = ("127.0.0.1", "localhost")


def base_url(upload: bool) -> str:
    """Forgejo's URL. SDK_RELEASE_FORGEJO_URL may point a plan elsewhere; an upload, which hands the token to twine
    for this host, goes to Forgejo itself or to a loopback test server, never to a host a stale variable names."""
    url = os.environ.get("SDK_RELEASE_FORGEJO_URL", FORGEJO).rstrip("/")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" and parsed.hostname not in LOOPBACK:
        raise Stop(f"{url}: https only (plain http only for a loopback test server)")
    if upload and url != FORGEJO and parsed.hostname not in LOOPBACK:
        raise Stop(f"SDK_RELEASE_FORGEJO_URL={url}: an upload goes to {FORGEJO} only (unset the variable)")
    return url


class NoRedirectElsewhere(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to the same scheme, host and port (an artifact download may redirect)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc):
            raise Stop(f"redirect to another host refused: {new.scheme}://{new.netloc}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(NoRedirectElsewhere)


def get(url: str, *, missing_ok: bool = False) -> bytes | None:
    """An anonymous GET (no Authorization header, ever), bounded in size."""
    request = urllib.request.Request(url, headers={"Accept": "*/*", "User-Agent": "homelab-iac sdk-release-upload"})
    try:
        with OPENER.open(request, timeout=60) as response:
            data = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        if missing_ok and error.code == 404:
            return None
        raise Stop(f"GET {url}: HTTP {error.code}") from None
    except urllib.error.URLError as error:
        raise Stop(f"GET {url}: {error.reason}") from None
    if len(data) > MAX_BYTES:
        raise Stop(f"GET {url}: more than {MAX_BYTES} bytes")
    return data


def get_json(url: str):
    try:
        return json.loads(get(url))
    except json.JSONDecodeError:
        raise Stop(f"GET {url}: not JSON") from None


def git(*args: str, cwd: Path, capture: bool = True) -> bytes:
    environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "LC_ALL": "C"}
    result = subprocess.run(["git", "-c", "credential.helper=", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd,
                            env=environment, capture_output=True, check=False)
    if result.returncode != 0:
        raise Stop(f"git {args[0]}: {result.stderr.decode(errors='replace').strip()[-400:]}")
    return result.stdout


class Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.extend(value for key, value in attrs if key == "href" and value)


def registry_files(base: str, registry: str, distribution: str) -> dict[str, tuple[str, str]]:
    """{file name: (absolute URL, sha256 from the link)} of the package on the simple page; {} when absent."""
    page_url = f"{base}/api/packages/{registry}/pypi/simple/{distribution}/"
    page = get(page_url, missing_ok=True)
    if page is None:
        return {}
    parser = Links()
    parser.feed(page.decode("utf-8", errors="replace"))
    files = {}
    for link in parser.links:
        url = urllib.parse.urljoin(page_url, link)
        path, _, fragment = url.partition("#")
        name = urllib.parse.unquote(path.rstrip("/").rsplit("/", 1)[-1])
        digest = re.fullmatch(r"sha256=([0-9a-f]{64})", fragment)
        files[name] = (path, digest.group(1) if digest else "")
    return files


def of_version(files: dict, distribution: str, version: str) -> dict:
    module = re.escape(distribution.replace("-", "_"))
    pattern = re.compile(rf"({module}|{re.escape(distribution)})-{re.escape(version)}(-.*\.whl|\.tar\.gz|\.zip)", re.I)
    return {name: value for name, value in files.items() if pattern.fullmatch(name)}


def resolve(base: str, owner: str, repository: str, tag: str, work: Path) -> tuple[str, bytes, dict]:
    """The tag's commit (on the default branch), its tree as a tar, and the release run."""
    api = f"{base}/api/v1/repos/{owner}/{repository}"
    default = get_json(api).get("default_branch") or ""
    if default != "main":
        raise Stop(f"{repository}: the default branch is {default!r}, not main (the protected branch a release comes from)")
    if get(f"{api}/tags/{urllib.parse.quote(tag)}", missing_ok=True) is None:
        raise Stop(f"{repository}: tag {tag} not found")
    commit = (get_json(f"{api}/tags/{urllib.parse.quote(tag)}").get("commit") or {}).get("sha", "")
    head = (get_json(f"{api}/branches/{urllib.parse.quote(default, safe='')}").get("commit") or {}).get("id", "")
    if not (re.fullmatch(r"[0-9a-f]{40}", commit) and re.fullmatch(r"[0-9a-f]{40}", head)):
        raise Stop(f"{repository}: tag {tag} or branch {default} not found")
    clone = work / "source.git"
    git("clone", "--quiet", "--bare", "--no-local", f"{base}/{owner}/{repository}.git", str(clone), cwd=work)
    local_tag = git("rev-parse", "--verify", "--end-of-options", f"refs/tags/{tag}^{{commit}}", cwd=clone).decode().strip()
    local_head = git("rev-parse", "--verify", "--end-of-options", f"refs/heads/{default}", cwd=clone).decode().strip()
    if (local_tag, local_head) != (commit, head):
        raise Stop(f"{repository}: the clone's {tag} / {default} differ from the API's (moved meanwhile?)")
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", commit, head], cwd=clone, capture_output=True,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_CONFIG_NOSYSTEM": "1",
                                   "GIT_CONFIG_GLOBAL": os.devnull, "HOME": str(work)})
    if ancestor.returncode != 0:
        raise Stop(f"{repository}: {tag} ({commit[:12]}) is not on {default}")
    tree = git("archive", "--format=tar", commit, cwd=clone)

    runs = get_json(f"{api}/actions/runs?event=push&head_sha={commit}&limit=50").get("workflow_runs") or []
    candidates = [r for r in runs if r.get("workflow_id") == WORKFLOW and r.get("commit_sha") == commit
                  and r.get("prettyref") == tag and r.get("status") == "success" and not r.get("is_fork_pull_request")]
    if not candidates:
        raise Stop(f"{repository}: no successful {WORKFLOW} run of {tag} ({commit[:12]})")
    run = max(candidates, key=lambda r: r["id"])
    return commit, tree, run


def fetch_artifact(base: str, owner: str, repository: str, run: dict, distribution: str, version: str) -> dict[str, bytes]:
    api = f"{base}/api/v1/repos/{owner}/{repository}/actions"
    module = distribution.replace("-", "_")
    expected = {f"{module}-{version}-py3-none-any.whl", f"{module}-{version}.tar.gz"}
    artifacts = [a for a in get_json(f"{api}/runs/{int(run['id'])}/artifacts?name={ARTIFACT}") if a.get("name") == ARTIFACT]
    if len(artifacts) != 1 or artifacts[0].get("expired"):
        raise Stop(f"{repository}: run {run['id']} has no unexpired artifact {ARTIFACT!r} (kept one day: run the tag's release again)")
    archive = get(f"{api}/artifacts/{int(artifacts[0]['id'])}/zip")
    dist = {}
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            # Before anything is decompressed: exactly the two expected names, together at most MAX_BYTES.
            members = [m for m in bundle.infolist() if not m.is_dir()]
            names = sorted(m.filename for m in members)
            if names != sorted(expected):
                raise Stop(f"artifact: holds {names}, expected exactly {sorted(expected)}")
            if sum(m.file_size for m in members) > MAX_BYTES:
                raise Stop(f"artifact: more than {MAX_BYTES} bytes once decompressed")
            for member in members:
                name = member.filename
                if "/" in name or "\\" in name or name in ("", ".", "..") or not check.zip_member_is_file(member):
                    raise Stop(f"artifact: unexpected member {name!r}")
                if name in dist or member.file_size > MAX_BYTES:
                    raise Stop(f"artifact: {name!r} twice or too large")
                dist[name] = bundle.read(member)
    except zipfile.BadZipFile:
        raise Stop("artifact: not a zip archive") from None
    return dist


def upload(base: str, registry: str, twine: Path, files: dict[str, bytes], secrets: tuple[str, str], work: Path) -> None:
    directory = work / "upload"
    directory.mkdir()
    for name, data in files.items():
        (directory / name).write_bytes(data)
    environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work), "LC_ALL": "C.UTF-8",
                   "TWINE_USERNAME": secrets[0], "TWINE_PASSWORD": secrets[1], "TWINE_NON_INTERACTIVE": "1",
                   "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring", "NO_COLOR": "1"}
    result = subprocess.run([str(twine), "upload", "--non-interactive", "--disable-progress-bar", "--repository-url",
                             f"{base}/api/packages/{registry}/pypi", *sorted(str(directory / n) for n in files)],
                            env=environment, capture_output=True, text=True, check=False)
    output = redact(result.stdout + result.stderr, secrets)
    print(output.rstrip())
    if result.returncode != 0:
        raise Stop(f"twine upload failed (exit {result.returncode})")


def redact(text: str, secrets: tuple[str, ...]) -> str:
    for value in secrets:
        if value:
            text = text.replace(value, "[redacted]")
    return text


def run(args: argparse.Namespace) -> int:
    if args.repository not in REPOSITORIES:
        raise Stop(f"{args.repository!r} is not released this way: SDK is one of {', '.join(REPOSITORIES)}")
    if not check.TAG.fullmatch(args.tag):
        raise Stop(f"TAG {args.tag!r} is not vMAJOR.MINOR.PATCH")
    secrets = ("", "")
    if args.upload:
        if os.environ.get("SDK_RELEASE_UPLOAD_APPROVED") != "yes":
            raise Stop("--upload needs SDK_RELEASE_UPLOAD_APPROVED=yes in the environment (make sdk-release-upload passes it)")
        secrets = tuple(os.environ.get(name, "").strip() for name in CREDENTIAL)
        if not all(secrets):
            raise Stop(f"set {' and '.join(CREDENTIAL)} (store path /forgejo-packages: "
                       "scripts/secrets.py run /forgejo-packages -- make sdk-release-upload …)")
        if args.twine is None or not args.twine.is_file():
            raise Stop("--twine: the hash-locked twine (make sdk-release-upload installs it)")
    release, version = REPOSITORIES[args.repository], args.tag[1:]
    distribution, registry = release.distribution, release.registry
    base = base_url(args.upload)
    with tempfile.TemporaryDirectory(prefix="sdk-release-") as directory:
        work = Path(directory)
        commit, tree, release_run = resolve(base, release.owner, args.repository, args.tag, work)
        print(f"{release.owner}/{args.repository} {args.tag}: commit {commit} on the default branch; "
              f"run {release_run['id']} ({release_run.get('html_url', '')}) succeeded")
        dist = fetch_artifact(base, release.owner, args.repository, release_run, distribution, version)
        try:
            hashes = check.check(dist, check.Source.from_tar(tree), distribution, args.tag)
        except check.Refused as error:
            raise Stop(f"refused: {error}") from None
        for name, digest in sorted(hashes.items()):
            print(f"{digest}  {name}")
        print(f"{distribution} {version}: both files equal to the tagged source")
        present = of_version(registry_files(base, registry, distribution), distribution, version)
        if present:
            raise Stop(f"the registry already holds {distribution} {version}: {sorted(present)} (a version is never uploaded twice)")
        if not args.upload:
            print(f"plan: would upload {', '.join(sorted(hashes))} to {base}/api/packages/{registry}/pypi "
                  "(run again with SDK_RELEASE_UPLOAD_APPROVED=yes under /forgejo-packages)")
            return 0
        upload(base, registry, args.twine, dist, secrets, work)
        stored = of_version(registry_files(base, registry, distribution), distribution, version)
        if set(stored) != set(hashes):
            raise Stop(f"read back: the registry lists {sorted(stored)}, expected {sorted(hashes)}")
        for name, (url, listed) in sorted(stored.items()):
            if not url.startswith(base + "/"):
                raise Stop(f"read back: {name} is served from another host")
            if listed != hashes[name] or check.sha256(get(url)) != hashes[name]:
                raise Stop(f"read back: {name} in the registry is not the file that was checked")
        print(f"uploaded and read back: {distribution} {version}, both files with the checked sha256")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repository", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--upload", action="store_true", help="upload (needs the credential); otherwise a plan")
    parser.add_argument("--twine", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)
    secrets = tuple(os.environ.get(name, "") for name in CREDENTIAL)
    try:
        return run(args)
    except Stop as error:
        print(f"sdk-release-upload: {redact(str(error), secrets)}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - never let a traceback carry an environment value
        print(f"sdk-release-upload: unexpected {error.__class__.__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
