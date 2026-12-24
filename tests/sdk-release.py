#!/usr/bin/env python3
"""Offline checks of the SDK release upload from the workstation (TASK-113): scripts/sdk_release_check.py and
scripts/sdk-release-upload.py against a fake Forgejo (API, git over dumb HTTP, run artifacts, package registry) on
the loopback interface and a fake twine; the Make target's guards; requirements-sdk-upload.txt hash-locked.

The credential is a sentinel: it must reach the fake twine through its environment only, the registry only in the
upload's Authorization header, and never any output, argument, Forgejo API request or error message.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import tomllib
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPLOADER = ROOT / "scripts" / "sdk-release-upload.py"
# An upload goes to FORGEJO only, never to a URL from the environment (#823): the tests' uploads load the script and set
# FORGEJO to their loopback server in-process, then run its main as the command line does.
INJECTED = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('sdk_release_upload', sys.argv[1]); "
            "module = sys.modules[spec.name] = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); "
            "module.FORGEJO = sys.argv[2]; "
            "sys.exit(module.main(sys.argv[3:]))")


def uploader_argv(forgejo, inject):
    return [sys.executable, "-I"] + (["-c", INJECTED, str(UPLOADER), forgejo] if inject else [str(UPLOADER)])
spec = importlib.util.spec_from_file_location("sdk_release_check", ROOT / "scripts" / "sdk_release_check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

REPOSITORY, DISTRIBUTION, MODULE = "doku-netbox-sdk", "doku-netbox", "doku_netbox"
USER, TOKEN = "release-bot", "sentinel-UPLOAD-TOKEN-7f3a9c"
PYPROJECT = """[build-system]
requires = ["hatchling==1.27.0"]
build-backend = "hatchling.build"

[project]
name = "doku-netbox"
dynamic = ["version"]
dependencies = ["PyYAML>=6.0"]

[project.optional-dependencies]
test = ["pytest==9.2.0", "ruff==0.17.6"]

[project.scripts]
doku-netbox = "doku_netbox.cli:main"
"""


def pyproject(distribution: str = DISTRIBUTION) -> str:
    return PYPROJECT.replace("doku-netbox", distribution).replace("doku_netbox", distribution.replace("-", "_"))


def source_tree(version: str, distribution: str = DISTRIBUTION) -> dict[str, bytes]:
    module = distribution.replace("-", "_")
    return {
        "pyproject.toml": pyproject(distribution).encode(),
        "LICENSE": b"MIT License\n",
        "README.md": f"# {distribution}\n".encode(),
        f"src/{module}/__init__.py": f'"""{distribution}."""\n\n__version__ = "{version}"\n'.encode(),
        f"src/{module}/cli.py": b"def main():\n    return 0\n",
        f"src/{module}/py.typed": b"",
    }


def metadata(version: str, requires=None, extras=("test",), distribution: str = DISTRIBUTION) -> str:
    project = tomllib.loads(pyproject(distribution))["project"]
    lines = ["Metadata-Version: 2.4", f"Name: {distribution}", f"Version: {version}", "License-File: LICENSE"]
    if requires is None:
        requires = list(project["dependencies"])
        for extra, items in project["optional-dependencies"].items():
            requires += [f"{r}; extra == '{extra}'" for r in items]
    lines += [f"Requires-Dist: {r}" for r in requires] + [f"Provides-Extra: {e}" for e in extras]
    return "\n".join(lines) + f"\n\n# {distribution}\n"


def record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def build(tree: dict[str, bytes], version: str, *, wheel_members=None, metadata_text=None, entry_points=None,
          record=None, symlink=None, sdist_extra=None, distribution: str = DISTRIBUTION) -> dict[str, bytes]:
    """The wheel and the sdist hatchling would build from TREE, with optional tampering."""
    MODULE = distribution.replace("-", "_")  # noqa: N806 - the module of this distribution
    info = f"{MODULE}-{version}.dist-info"
    members = {name.removeprefix("src/"): data for name, data in tree.items() if name.startswith(f"src/{MODULE}/")}
    members[f"{info}/METADATA"] = (metadata_text or metadata(version, distribution=distribution)).encode()
    members[f"{info}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: hatchling 1.27.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    members[f"{info}/entry_points.txt"] = (entry_points or f"[console_scripts]\n{distribution} = {MODULE}.cli:main\n").encode()
    members[f"{info}/licenses/LICENSE"] = tree["LICENSE"]
    members.update(wheel_members or {})
    rows = [f"{name},{record_hash(data)},{len(data)}" for name, data in members.items()] + [f"{info}/RECORD,,"]
    members[f"{info}/RECORD"] = (record or "\n".join(rows) + "\n").encode()
    wheel = io.BytesIO()
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in members.items():
            entry = zipfile.ZipInfo(name)
            entry.external_attr = (0o100644 if not name.startswith(info) else 0o644) << 16
            if name == symlink:
                entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(entry, data)
    sdist = io.BytesIO()
    top = f"{MODULE}-{version}"
    with tarfile.open(fileobj=sdist, mode="w:gz") as archive:
        files = dict(tree)
        files["PKG-INFO"] = (metadata_text or metadata(version, distribution=distribution)).encode()
        files.update(sdist_extra or {})
        for name, data in files.items():
            entry = tarfile.TarInfo(f"{top}/{name}")
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return {f"{MODULE}-{version}-py3-none-any.whl": wheel.getvalue(), f"{MODULE}-{version}.tar.gz": sdist.getvalue()}


def refused(dist, tree, tag, needle):
    try:
        check.check(dist, check.Source(tree, set()), DISTRIBUTION, tag)
    except check.Refused as error:
        assert needle in str(error), (needle, str(error))
        return
    raise AssertionError(f"accepted although {needle}")


def checker_cases():
    tree = source_tree("0.2.1")
    good = build(tree, "0.2.1")
    hashes = check.check(good, check.Source(tree, set()), DISTRIBUTION, "v0.2.1")
    assert hashes == {name: hashlib.sha256(data).hexdigest() for name, data in good.items()}
    wheel = f"{MODULE}-0.2.1-py3-none-any.whl"
    info = f"{MODULE}-0.2.1.dist-info"
    cases = [
        (build(tree, "0.2.1"), "v0.2.2", "__version__ is ['0.2.1'], the tag says 0.2.2"),
        (build(tree, "0.2.1"), "0.2.1", "not vMAJOR.MINOR.PATCH"),
        ({**good, "extra.txt": b""}, "v0.2.1", "expected exactly"),
        (build({**tree, f"src/{MODULE}/cli.py": b"import os\n"}, "0.2.1"), "v0.2.1", "differs from the tagged source"),
        (build(tree, "0.2.1", wheel_members={f"{MODULE}/evil.py": b"x"}), "v0.2.1", "is not a regular file of the tagged source"),
        (build(tree, "0.2.1", wheel_members={"evil.pth": b"import os"}), "v0.2.1", "a .pth file"),
        (build(tree, "0.2.1", wheel_members={f"{MODULE}-0.2.1.data/scripts/x": b"x"}), "v0.2.1", "a .data directory"),
        (build(tree, "0.2.1", wheel_members={"../escape.py": b"x"}), "v0.2.1", "unsafe member"),
        (build(tree, "0.2.1", wheel_members={"/abs.py": b"x"}), "v0.2.1", "unsafe member"),
        (build(tree, "0.2.1", symlink=f"{MODULE}/cli.py"), "v0.2.1", "is not a regular file"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1", requires=["PyYAML>=6.0", "requests>=2"])), "v0.2.1", "Requires-Dist"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1", requires=["PyYAML>=5.0"])), "v0.2.1", "Requires-Dist"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1", requires=["PyYAML @ https://evil.example/p.whl"])), "v0.2.1", "direct reference"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1", extras=("test", "evil"))), "v0.2.1", "Provides-Extra"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1").replace("Name: doku-netbox", "Name: doku-other")), "v0.2.1", "names doku-other"),
        (build(tree, "0.2.1", entry_points="[console_scripts]\npip = doku_netbox.cli:main\n"), "v0.2.1", "entry points"),
        (build(tree, "0.2.1", entry_points="[console_scripts]\ndoku-netbox = doku_netbox.cli:main\n[gui_scripts]\nx = doku_netbox.cli:main\n"),
         "v0.2.1", "entry points"),
        (build(tree, "0.2.1", record=f"{MODULE}/__init__.py,sha256=AAAA,1\n{info}/RECORD,,\n"), "v0.2.1", "RECORD"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1").replace("Version: 0.2.1\n", "Version: 0.2.1\nVersion: 9.9.9\n", 1)),
         "v0.2.1", "Version must appear exactly once"),
        (build(tree, "0.2.1", metadata_text=metadata("0.2.1").replace("Name: doku-netbox\n", "Name: doku-netbox\nName: doku-other\n")),
         "v0.2.1", "Name must appear exactly once"),
        (build(tree, "0.2.1", metadata_text="Metadata-Version: 2.1\n" + metadata("0.2.1")), "v0.2.1",
         "Metadata-Version must appear exactly once"),
        (build(tree, "0.2.1", entry_points="[DEFAULT]\npip = os:system\n[console_scripts]\ndoku-netbox = doku_netbox.cli:main\n"),
         "v0.2.1", "a [DEFAULT] section"),
        (build(tree, "0.2.1", sdist_extra={"setup.py": b"import os\n"}), "v0.2.1", "is not a regular file of the tagged source"),
        (build(tree, "0.2.1", sdist_extra={"README.md": b"changed\n"}), "v0.2.1", "README.md differs"),
    ]
    for dist, tag, needle in cases:
        refused(dist, tree, tag, needle)
    # A file the package lacks, a link in the source, an sdist member outside its directory.
    without = dict(good)
    smaller = {**tree, f"src/{MODULE}/extra.py": b"x = 1\n"}
    refused(without, smaller, "v0.2.1", "package files missing")
    try:
        check.check(good, check.Source(tree, {f"src/{MODULE}/cli.py"}), DISTRIBUTION, "v0.2.1")
        raise AssertionError("a link in the source accepted")
    except check.Refused as error:
        assert "is not a regular file of the tagged source" in str(error)
    outside = io.BytesIO()
    with tarfile.open(fileobj=outside, mode="w:gz") as archive:
        entry = tarfile.TarInfo("elsewhere/x")
        archive.addfile(entry, io.BytesIO(b""))
    refused({wheel: good[wheel], f"{MODULE}-0.2.1.tar.gz": outside.getvalue()}, tree, "v0.2.1", "member outside")
    print(f"PASS: the release check accepts what hatchling builds from the tagged source and refuses {len(cases) + 3} "
          "tamperings (version, extra file, changed bytes, .pth, .data, traversal, links, dependencies, URL "
          "dependency, extras, name, entry points, RECORD, sdist files)")


# ── the fake Forgejo ─────────────────────────────────────────────────────────────────────────────────────────────


class Forgejo(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, state):
        super().__init__(("127.0.0.1", 0), Handler)
        self.state = state


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, value):
        self.reply(200, json.dumps(value).encode())

    def do_GET(self):  # noqa: N802
        state = self.server.state
        state["requests"].append((self.path, self.headers.get("Authorization")))
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path, urllib.parse.parse_qs(url.query)
        owner, repository, distribution = state["owner"], state["repository"], state["distribution"]
        api = f"/api/v1/repos/{owner}/{repository}"
        git_prefix = f"/{owner}/{repository}.git/"
        if state.get("deny") and (path.startswith(git_prefix) if state["deny"] == "git" else path.startswith(api)):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="fake"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        if path.startswith(git_prefix):
            target = (state["bare"] / path.removeprefix(git_prefix)).resolve()
            if state["bare"] in target.parents and target.is_file():
                return self.reply(200, target.read_bytes(), "application/octet-stream")
            return self.reply(404)
        if path == api:
            return self.json({"default_branch": state.get("default", "main")})
        if path.startswith(f"{api}/tags/"):
            tag = urllib.parse.unquote(path.rsplit("/", 1)[1])
            sha = state["tags"].get(tag)
            return self.json({"name": tag, "commit": {"sha": sha}}) if sha else self.reply(404)
        if path == f"{api}/branches/main":
            return self.json({"name": "main", "commit": {"id": state["main"]}})
        if path == f"{api}/actions/runs":
            sha = query.get("head_sha", [""])[0]
            return self.json({"workflow_runs": [r for r in state["runs"] if r["commit_sha"] == sha]})
        match = re.fullmatch(rf"{api}/actions/runs/(\d+)/artifacts", path)
        if match:
            return self.json([a for a in state["artifacts"] if a["run_id"] == int(match.group(1))])
        match = re.fullmatch(rf"{api}/actions/artifacts/(\d+)/zip", path)
        if match:
            data = state["zips"].get(int(match.group(1)))
            return self.reply(200, data, "application/zip") if data is not None else self.reply(404)
        simple = f"/api/packages/doku-automation/pypi/simple/{distribution}/"
        if path == simple:
            if not state["registry"]:
                return self.reply(404)
            links = "".join(f'<a href="/api/packages/doku-automation/pypi/files/{distribution}/x/{n}#sha256='
                            f'{hashlib.sha256(d).hexdigest()}">{n}</a>' for n, d in state["registry"].items())
            return self.reply(200, f"<html><body>{links}</body></html>".encode(), "text/html")
        match = re.fullmatch(rf"/api/packages/doku-automation/pypi/files/{distribution}/x/([^/]+)", path)
        if match and match.group(1) in state["registry"]:
            return self.reply(200, state["registry"][match.group(1)], "application/octet-stream")
        return self.reply(404)

    def do_POST(self):  # noqa: N802
        state = self.server.state
        auth = self.headers.get("Authorization")
        state["requests"].append((self.path, "upload-auth" if auth else None))
        data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        match = re.fullmatch(r"/api/packages/doku-automation/pypi/upload/([^/]+)", self.path)
        if not match:
            return self.reply(404)
        if auth != "Basic " + base64.b64encode(f"{USER}:{TOKEN}".encode()).decode():
            state["bad_auth"] = True
            return self.reply(401)
        state["registry"][match.group(1)] = data + (b"tampered" if state.get("tamper") else b"")
        return self.reply(201)


FAKE_TWINE = """#!{python}
import base64, json, os, sys, urllib.request
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
password = os.environ.get("TWINE_PASSWORD", "")
(here / "twine-call.json").write_text(json.dumps({{"argv": args, "user": os.environ.get("TWINE_USERNAME"),
    "password_ok": password == {token!r}, "env": sorted(os.environ)}}))
if (here / "twine-mode").read_text().strip() == "fail-echo":
    print("HTTPError: 403 Forbidden for user", os.environ.get("TWINE_USERNAME"), "token", password, file=sys.stderr)
    sys.exit(1)
url = args[args.index("--repository-url") + 1]
auth = "Basic " + base64.b64encode(f"{{os.environ['TWINE_USERNAME']}}:{{password}}".encode()).decode()
for name in [a for a in args if a.endswith((".whl", ".tar.gz"))]:
    request = urllib.request.Request(f"{{url}}/upload/{{Path(name).name}}", data=Path(name).read_bytes(),
                                     headers={{"Authorization": auth}}, method="POST")
    urllib.request.urlopen(request).read()
    print("Uploading", Path(name).name)
"""


def git(*args, cwd):
    environment = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                   "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    return subprocess.run(["git", *args], cwd=cwd, env=environment, check=True, capture_output=True, text=True).stdout.strip()


def commit_tree(repo: Path, tree: dict[str, bytes], message: str) -> str:
    for name, data in tree.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", message, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


def artifact_zip(files: dict[str, bytes], extra: dict[str, bytes] | None = None) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in {**files, **(extra or {})}.items():
            archive.writestr(name, content)
    return data.getvalue()


def uploader_cases():
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED sdk-release-upload against the fake Forgejo: no loopback in the merge gate's steps unit (CI runs it)")
        return
    with tempfile.TemporaryDirectory(prefix="sdk-release-test-") as directory:
        base = Path(directory)
        repo = base / "work"
        repo.mkdir()
        git("init", "-q", "-b", "main", cwd=repo)
        good_tree = source_tree("0.2.1")
        good = commit_tree(repo, good_tree, "release 0.2.1")
        git("tag", "-a", "v0.2.1", "-m", "doku-netbox 0.2.1", cwd=repo)
        git("tag", "-a", "v0.2.9", "-m", "version not bumped", cwd=repo)
        git("checkout", "-q", "-b", "side", cwd=repo)
        side_tree = source_tree("0.3.0")
        side = commit_tree(repo, side_tree, "not reviewed")
        git("tag", "-a", "v0.3.0", "-m", "off main", cwd=repo)
        git("checkout", "-q", "main", cwd=repo)
        bare = base / "bare.git"
        git("clone", "-q", "--bare", str(repo), str(bare), cwd=base)
        git("update-server-info", cwd=bare)

        twine_dir = base / "twine"
        twine_dir.mkdir()
        twine = twine_dir / "twine"
        twine.write_text(FAKE_TWINE.format(python=sys.executable, token=TOKEN))
        twine.chmod(0o755)
        mode = twine_dir / "twine-mode"

        dist = build(good_tree, "0.2.1")
        state = {"owner": "doku-automation", "repository": REPOSITORY, "distribution": DISTRIBUTION,
                 "bare": bare.resolve(), "tags": {"v0.2.1": good, "v0.2.9": good, "v0.3.0": side}, "main": good,
                 "registry": {}, "requests": [],
                 "runs": [{"id": 11, "workflow_id": "release.yml", "commit_sha": good, "prettyref": "v0.2.1", "status": "success",
                           "is_fork_pull_request": False, "html_url": "http://x/run/11"},
                          {"id": 12, "workflow_id": "release.yml", "commit_sha": side, "prettyref": "v0.3.0", "status": "success",
                           "is_fork_pull_request": False},
                          {"id": 13, "workflow_id": "release.yml", "commit_sha": good, "prettyref": "v0.2.9", "status": "success",
                           "is_fork_pull_request": False}],
                 "artifacts": [{"id": 101, "run_id": 11, "name": "dist", "expired": False},
                               {"id": 102, "run_id": 12, "name": "dist", "expired": False},
                               {"id": 103, "run_id": 13, "name": "dist", "expired": False}],
                 "zips": {101: artifact_zip(dist), 102: artifact_zip(build(side_tree, "0.3.0")),
                          103: artifact_zip(build(good_tree, "0.2.9"))}}
        server = Forgejo(state)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        clean = {k: v for k, v in os.environ.items() if k not in ("PACKAGE_UPLOAD_USER", "PACKAGE_UPLOAD_TOKEN", "SDK_RELEASE_UPLOAD_APPROVED")}

        def upload(tag="v0.2.1", approved=False, credential=True, repository=REPOSITORY, forgejo=url, twine_mode="ok",
                   approval="yes", inject=None):
            mode.write_text(twine_mode)
            environment = {**clean, "SDK_RELEASE_FORGEJO_URL": forgejo}
            inject = approved if inject is None else inject
            argv = uploader_argv(url, inject) + ["--repository", repository, "--tag", tag]
            if approved:
                if approval:
                    environment["SDK_RELEASE_UPLOAD_APPROVED"] = approval
                argv += ["--upload", "--twine", str(twine)]
                if credential:
                    environment.update({"PACKAGE_UPLOAD_USER": USER, "PACKAGE_UPLOAD_TOKEN": TOKEN})
            result = subprocess.run(argv, capture_output=True, text=True, env=environment, timeout=120)
            output = result.stdout + result.stderr
            assert TOKEN not in output and "Traceback" not in output, output
            assert TOKEN not in " ".join(argv)
            return result.returncode, output

        try:
            # The plan: everything but the upload, anonymous, no credential, nothing written to the registry.
            code, output = upload()
            assert code == 0, output
            assert f"commit {good} on the default branch" in output and "run 11" in output, output
            for name, data in dist.items():
                assert f"{hashlib.sha256(data).hexdigest()}  {name}" in output, output
            assert "plan: would upload" in output and state["registry"] == {} and not (twine_dir / "twine-call.json").exists()
            assert all(auth is None for _, auth in state["requests"]), "every read is anonymous"
            assert any(p.startswith(f"/doku-automation/{REPOSITORY}.git/") for p, _ in state["requests"]), "the tag's tree from git"

            # Refusals before any upload.
            refusals = [
                (dict(tag="v0.3.0"), "is not on main"),
                (dict(tag="v0.2.9"), "__version__ is ['0.2.1'], the tag says 0.2.9"),
                (dict(tag="v0.4.0"), "not found"),
                (dict(tag="0.2.1"), "is not vMAJOR.MINOR.PATCH"),
                (dict(repository="doku-ansible-collection"), "'doku-ansible-collection' is not released this way"),
                (dict(forgejo="http://git.example.invalid"), "https only"),
                (dict(forgejo="https://git.example.invalid", approved=True, inject=False),
                 "an upload goes to https://git.doku-lab.net only"),
                # #823: a loopback URL from the environment is a plan's only; an upload there is refused
                (dict(approved=True, inject=False), f"SDK_RELEASE_FORGEJO_URL={url}: an upload goes to https://git.doku-lab.net only"),
                (dict(approved=True, credential=False), "set PACKAGE_UPLOAD_USER and PACKAGE_UPLOAD_TOKEN"),
                (dict(approved=True, approval=""), "--upload needs SDK_RELEASE_UPLOAD_APPROVED=yes"),
                (dict(approved=True, approval="true"), "--upload needs SDK_RELEASE_UPLOAD_APPROVED=yes"),
            ]
            for arguments, needle in refusals:
                state["requests"].clear()
                code, output = upload(**arguments)
                assert code == 1 and needle in output, (arguments, output)
                if "repository" in arguments:
                    assert state["requests"] == [], "a repository not in the table is refused before any read"
            # The artifact: expired, an extra file, a member in a directory, bytes that are not the tagged source.
            original = state["zips"][101]
            state["artifacts"][0]["expired"] = True
            code, output = upload()
            assert code == 1 and "no unexpired artifact" in output, output
            state["artifacts"][0]["expired"] = False
            bomb = io.BytesIO()
            with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, content in dist.items():
                    archive.writestr(name, content)
                archive.writestr("padding.bin", b"\0" * (65 * 1024 * 1024))
            oversized = io.BytesIO()
            with zipfile.ZipFile(oversized, "w", zipfile.ZIP_DEFLATED) as archive:
                wheel_name, sdist_name = sorted(dist)  # "-py3-none-any.whl" sorts before ".tar.gz"
                archive.writestr(wheel_name, dist[wheel_name] + b"\0" * (65 * 1024 * 1024))
                archive.writestr(sdist_name, dist[sdist_name])
            for zipped, needle in ((artifact_zip(dist, {"evil.pth": b"x"}), "expected exactly"),
                                   (bomb.getvalue(), "expected exactly"),
                                   (oversized.getvalue(), "once decompressed"),
                                   (artifact_zip(dist, {"sub/x": b"x"}), "expected exactly"),
                                   (artifact_zip(build({**good_tree, f"src/{MODULE}/cli.py": b"import os\n"}, "0.2.1")),
                                    "differs from the tagged source"),
                                   (b"not a zip", "not a zip archive")):
                state["zips"][101] = zipped
                code, output = upload(approved=True)
                assert code == 1 and needle in output, (needle, output)
            state["zips"][101] = original
            # Forgejo asks for credentials (401 with a Basic challenge), on git and on the API: the run fails and
            # nothing answers the challenge (no credential helper, no askpass, no urllib auth handler).
            for denied, needle in (("git", "git clone"), ("api", "HTTP 401")):
                state["requests"].clear()
                state["deny"] = denied
                code, output = upload(approved=True)
                assert code == 1 and needle in output, (denied, output)
                assert state["requests"] and all(auth is None for _, auth in state["requests"]), state["requests"]
            del state["deny"]
            # A default branch other than main (a renamed or unprotected one): refused.
            state["default"] = "develop"
            code, output = upload()
            assert code == 1 and "the default branch is 'develop', not main" in output, output
            del state["default"]
            # No successful run of the tag.
            state["runs"][0]["status"] = "failure"
            code, output = upload()
            assert code == 1 and "no successful release.yml run" in output, output
            state["runs"][0]["status"] = "success"
            # The default branch moved between the API read and the clone.
            state["main"] = side
            code, output = upload()
            assert code == 1 and ("is not on main" in output or "differ from the API's" in output), output
            state["main"] = good
            assert not (twine_dir / "twine-call.json").exists() and state["registry"] == {}

            # twine fails and prints the token: shown redacted, refused.
            code, output = upload(approved=True, twine_mode="fail-echo")
            assert code == 1 and "twine upload failed" in output and "[redacted]" in output, output
            call = json.loads((twine_dir / "twine-call.json").read_text())
            assert call["password_ok"] and TOKEN not in json.dumps(call["argv"]), "the token reaches twine by its environment only"
            (twine_dir / "twine-call.json").unlink()

            # The upload: twine gets the credential in its environment, the registry reads back the checked files.
            code, output = upload(approved=True)
            assert code == 0, output
            call = json.loads((twine_dir / "twine-call.json").read_text())
            assert call["password_ok"] and call["user"] == USER and TOKEN not in json.dumps(call["argv"])
            assert call["argv"][:5] == ["upload", "--non-interactive", "--disable-progress-bar", "--repository-url",
                                        f"{url}/api/packages/doku-automation/pypi"], call["argv"]
            assert sorted(Path(a).name for a in call["argv"][5:]) == sorted(dist)
            assert not {"PACKAGE_UPLOAD_TOKEN", "PACKAGE_UPLOAD_USER", "SDK_RELEASE_FORGEJO_URL"} & set(call["env"]), call["env"]
            assert state["registry"] == dist and "uploaded and read back" in output, output
            assert not state.get("bad_auth")
            assert all(auth is None for path, auth in state["requests"] if not path.endswith((".whl", ".tar.gz")) or "/upload/" not in path)

            # Once uploaded, never again.
            code, output = upload(approved=True)
            assert code == 1 and "already holds doku-netbox 0.2.1" in output, output

            # A registry that stores other bytes than it received: the read back refuses.
            state["registry"].clear()
            state["tamper"] = True
            code, output = upload(approved=True)
            assert code == 1 and "is not the file that was checked" in output, output
        finally:
            server.shutdown()
    print("PASS: sdk-release-upload: plan without credential (anonymous reads only), tag on the default branch, the "
          "release run's artifact checked against git archive of the tag, refusals (tag off main, version not the "
          "tag's, unknown tag or SDK, http, expired or extra artifact files, changed bytes, failed run, moved branch, "
          "existing version, tampered read back), the token only in twine's environment and never in any output")


def load_uploader():
    spec = importlib.util.spec_from_file_location("sdk_release_upload", UPLOADER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclass resolves its annotations through the module
    spec.loader.exec_module(module)
    return module

def toolkit_cases():
    """The toolkit (TASK-110): its repository is doku-platform/doku-engineering, its registry doku-automation's. Every
    read of the tag, the run and the artifact goes to doku-platform; the registry's page and the upload to
    doku-automation; nothing to a doku-automation/doku-engineering repository or a doku-platform registry."""
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":
        print("SKIPPED the toolkit's upload against the fake Forgejo: no loopback in the merge gate's steps unit (CI runs it)")
        return
    uploader = load_uploader()
    rows = {name: (r.owner, r.distribution, r.registry) for name, r in uploader.REPOSITORIES.items()}
    assert rows == {"doku-secrets-sdk": ("doku-automation", "doku-secrets", "doku-automation"),
                    "doku-netbox-sdk": ("doku-automation", "doku-netbox", "doku-automation"),
                    "doku-engineering": ("doku-platform", "doku-engineering", "doku-automation")}, rows
    name = "doku-engineering"
    with tempfile.TemporaryDirectory(prefix="sdk-release-toolkit-") as directory:
        base = Path(directory)
        repo = base / "work"
        repo.mkdir()
        git("init", "-q", "-b", "main", cwd=repo)
        tree = source_tree("0.1.0", name)
        commit = commit_tree(repo, tree, "release 0.1.0")
        git("tag", "-a", "v0.1.0", "-m", "doku-engineering 0.1.0", cwd=repo)
        bare = base / "bare.git"
        git("clone", "-q", "--bare", str(repo), str(bare), cwd=base)
        git("update-server-info", cwd=bare)
        twine = base / "twine"
        twine.write_text(FAKE_TWINE.format(python=sys.executable, token=TOKEN))
        twine.chmod(0o755)
        (base / "twine-mode").write_text("ok")
        dist = build(tree, "0.1.0", distribution=name)
        state = {"owner": "doku-platform", "repository": name, "distribution": name, "bare": bare.resolve(),
                 "tags": {"v0.1.0": commit}, "main": commit, "registry": {}, "requests": [],
                 "runs": [{"id": 21, "workflow_id": "release.yml", "commit_sha": commit, "prettyref": "v0.1.0",
                           "status": "success", "is_fork_pull_request": False}],
                 "artifacts": [{"id": 201, "run_id": 21, "name": "dist", "expired": False}],
                 "zips": {201: artifact_zip(dist)}}
        server = Forgejo(state)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        clean = {k: v for k, v in os.environ.items() if k not in ("PACKAGE_UPLOAD_USER", "PACKAGE_UPLOAD_TOKEN", "SDK_RELEASE_UPLOAD_APPROVED")}

        def upload(approved=False):
            environment = {**clean, "SDK_RELEASE_FORGEJO_URL": url}
            argv = uploader_argv(url, approved) + ["--repository", name, "--tag", "v0.1.0"]
            if approved:
                environment.update({"SDK_RELEASE_UPLOAD_APPROVED": "yes", "PACKAGE_UPLOAD_USER": USER, "PACKAGE_UPLOAD_TOKEN": TOKEN})
                argv += ["--upload", "--twine", str(twine)]
            result = subprocess.run(argv, capture_output=True, text=True, env=environment, timeout=120)
            output = result.stdout + result.stderr
            assert TOKEN not in output and "Traceback" not in output, output
            return result.returncode, output

        try:
            code, output = upload()
            assert code == 0 and f"doku-platform/{name} v0.1.0: commit {commit}" in output, output
            assert f"to {url}/api/packages/doku-automation/pypi" in output and state["registry"] == {}, output
            code, output = upload(approved=True)
            assert code == 0 and "uploaded and read back: doku-engineering 0.1.0" in output, output
            assert state["registry"] == dist
            paths = [path for path, _ in state["requests"]]
            assert any(p.startswith(f"/api/v1/repos/doku-platform/{name}") for p in paths)
            assert any(p.startswith(f"/doku-platform/{name}.git/") for p in paths)
            assert any(p.startswith(f"/api/packages/doku-automation/pypi/simple/{name}/") for p in paths)
            assert any(p == f"/api/packages/doku-automation/pypi/upload/{n}" for p in paths for n in dist)
            assert not [p for p in paths if "doku-automation/doku-engineering" in p or "/packages/doku-platform/" in p], paths
            code, output = upload(approved=True)
            assert code == 1 and "already holds doku-engineering 0.1.0" in output, output
        finally:
            server.shutdown()
    print("PASS: the repository table (three SDKs on doku-automation; doku-engineering from doku-platform into "
          "doku-automation's registry): the toolkit's tag, run and artifact read from doku-platform, its files checked, "
          "uploaded to and read back from doku-automation, never twice")


def make_cases():
    makefile = (ROOT / "Makefile").read_text()
    target = makefile[makefile.index("\nsdk-release-upload:"):].split("\n\n", 1)[0]
    assert "--isolated --require-hashes --only-binary :all: --no-deps -r requirements-sdk-upload.txt" in target
    assert 'python3 -m venv --clear "$(SDK_UPLOAD_VENV)"' in target, "a fresh venv per upload: nothing of an earlier lock stays"
    assert re.search(r"^SDK_RELEASE_CREDENTIAL := PACKAGE_UPLOAD_USER PACKAGE_UPLOAD_TOKEN$", makefile, re.M)
    assert "PACKAGE_UPLOAD" not in target.replace("$(SDK_RELEASE_CREDENTIAL)", ""), "the credential is never an argument"
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("PACKAGE_UPLOAD", "SDK"))}
    uploader = load_uploader()
    listed = re.search(r'case "\$\(SDK\)" in ([a-z|-]+)\)', target).group(1).split("|")
    assert listed == list(uploader.REPOSITORIES), (listed, "the Makefile's list is the uploader's table")
    for variables, needle in ((["SDK=doku-other", "TAG=v1.0.0"], "Set SDK="), (["SDK=doku-automation", "TAG=v1.0.0"], "Set SDK="), (["SDK=doku-netbox-sdk", "TAG=1.0"], "Set TAG="),
                              (["SDK=doku-netbox-sdk", "TAG=v1.0.0", "SDK_RELEASE_UPLOAD_APPROVED=true"], "is yes or unset"),
                              (["SDK=doku-netbox-sdk", "TAG=v1.0.0", "SDK_RELEASE_UPLOAD_APPROVED=yes"], "Set PACKAGE_UPLOAD_USER")):
        result = subprocess.run(["make", "--no-print-directory", "sdk-release-upload", *variables], cwd=ROOT,
                                capture_output=True, text=True, env=environment)
        assert result.returncode != 0 and needle in result.stderr, (variables, result.stderr)
    # The lock names one Python minor version (no markers): an approved run on another one stops before pip.
    lock = re.search(r"--python-version (\d+\.\d+)", (ROOT / "requirements-sdk-upload.txt").read_text()).group(1)
    have = subprocess.run(["python3", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], capture_output=True,
                          text=True, check=True).stdout.strip()
    if have != lock:
        result = subprocess.run(["make", "--no-print-directory", "sdk-release-upload", "SDK=doku-netbox-sdk", "TAG=v1.0.0",
                                 "SDK_RELEASE_UPLOAD_APPROVED=yes"], cwd=ROOT, capture_output=True, text=True,
                                env={**environment, "PACKAGE_UPLOAD_USER": USER, "PACKAGE_UPLOAD_TOKEN": TOKEN})
        assert result.returncode != 0 and f"locked for Python {lock}, python3 is {have}" in result.stderr, result.stderr
        assert TOKEN not in result.stdout + result.stderr
    else:
        print(f"SKIPPED the Python-version refusal: python3 is {lock}, the lock's version")
    requirements = (ROOT / "requirements-sdk-upload.txt").read_text()
    pins = re.findall(r"^([A-Za-z0-9_.-]+)==(\S+) \\$", requirements, re.M)
    assert ("twine", "7.0.0") in pins and len(pins) > 10
    for block in re.split(r"\n(?=[A-Za-z0-9_.-]+==)", requirements.split("\n\n")[0])[1:]:
        assert "--hash=sha256:" in block, block[:60]
    assert "--index-url" not in requirements and "extra-index" not in requirements
    print("PASS: make sdk-release-upload refuses an unknown SDK, a malformed tag, an approval other than yes and an "
          "approved run without the credential; twine only from the hash-locked requirements-sdk-upload.txt")


def main():
    checker_cases()
    uploader_cases()
    toolkit_cases()
    make_cases()


if __name__ == "__main__":
    main()
