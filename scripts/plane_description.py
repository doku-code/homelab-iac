"""What a work item's description is, and whether Plane still holds what the sync wrote (TASK-087,
docs/guides/plane.md "Work-item content").

The reconciliation writes the rendered task (plane_content) and doku-plane appends the metadata list
(`<h3>Metadata</h3><ul>…</ul>`, doku_plane.sync.render_description). The metadata carries `source: <path> @ <commit>`
and `content: sha256:<body>/<meta>`: two digests (16 hex each) of the canonical form doku-plane compares
(doku_plane.markdown.canonical_html): `body` of the description before the metadata, `meta` of the metadata list
without the `content` row. Plane holds what the sync wrote when both match and the metadata area holds nothing
else (`inspect`): text a person adds anywhere (in the body, inside or after the metadata list, a second `content`
row) is an edit. Empty paragraphs (no text, no element that carries content: `<p></p>`, `<p><br></p>`) are ignored
everywhere before comparing and digesting: Plane's editor may add one on a save that changes nothing. No other
difference of the editor's is assumed away (a live check, docs/guides/plane.md).

`verify` is what a worker's assignment says about its description: verified when Plane's description is the one
the sync wrote, its body equals the rendering of the task file **as it is now in the lead's checkout** (the working
tree's file; only its links point at the stored commit: the file is not read at that commit), and the metadata
equals what Git renders now. It fails safe: any change in Git since the write gives false. Otherwise the
description is information only (docs/guides/agent-worker-rules.md). The flag is computed by the lead's broker from
Plane and Git, never read from the description's text.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import plane_content  # noqa: E402

META_SPLIT = "<h3>Metadata</h3>"
_CONTENT_ROW = re.compile(r"<li><p><strong>content</strong>: ([^<]*)</p></li>")
_CONTENT = re.compile(r"^sha256:([0-9a-f]{16})(?:/([0-9a-f]{16}))?$")
_COMMIT = re.compile(r"<strong>source</strong>: \S+ @ ([0-9a-f]{40})</p>")
# The metadata list as doku-plane renders it, canonical: rows of `key: value` (a value is text or one link).
# (canonical_html writes an href unquoted and collapses the space before a link)
_META_SHAPE = re.compile(r"^<h3>Metadata</h3><ul>(<li><p><strong>[a-z_]+</strong>:(?:[^<]|<a href=[^<>]*>[^<]*</a>)*</p></li>)+</ul>$")
SHA = re.compile(r"^[0-9a-f]{40}$")
# A paragraph without text and without an element that carries content (doku-plane's canonical form keeps both).
_EMPTY_PARAGRAPH = re.compile(r"<p>(?:\s|<br\s*/?>)*</p>")
# The metadata the sync writes for a task (plane-sync.py item_of): its program block's keys, then `source`.
METADATA_KEYS = ("repo", "stage", "agent", "branch", "pr", "ci", "artifacts", "blockers", "authorization")
METADATA_DEFAULTS = {"stage": "planned", "ci": "none", "artifacts": [], "blockers": []}


def _sdk_markdown():
    import plane_api

    return plane_api.sdk().markdown


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def canonical(html_text: str) -> str:
    """doku-plane's canonical form, without empty paragraphs."""
    return _EMPTY_PARAGRAPH.sub("", _sdk_markdown().canonical_html(html_text or ""))


def body_digest(markdown: str) -> str:
    """The digest of a description body: doku-plane's rendering of the Markdown, canonical."""
    return _sha16(canonical(_sdk_markdown().to_html(markdown)))


def _value(value):
    """A program-block value as JSON text: lists stay lists of strings, None is empty."""
    if isinstance(value, (list, tuple)):
        return [_value(v) for v in value]
    return "" if value is None else str(value)


def git_metadata(task: dict, path: str | None = None, commit: str | None = None) -> dict:
    """The metadata the sync writes for a task, without `content`: the program block's keys (defaults filled in),
    and `source: <path> @ <commit|main>` when `path` is given."""
    program = task.get("program") if isinstance(task.get("program"), dict) else {}
    metadata = {key: _value(program.get(key, METADATA_DEFAULTS.get(key, ""))) for key in METADATA_KEYS}
    if path is not None:
        metadata["source"] = f"{path} @ {commit or 'main'}"
    return metadata


def meta_digest(metadata: dict) -> str:
    """The digest of the metadata list as doku-plane renders it, without the `content` row."""
    import plane_api

    rest = {k: v for k, v in metadata.items() if k != "content"}
    text = canonical(plane_api.render_description("", rest))
    cut = text.find(META_SPLIT)
    return _sha16(text[cut:] if cut != -1 else "")


def content_value(markdown: str, metadata: dict) -> str:
    return f"sha256:{body_digest(markdown)}/{meta_digest(metadata)}"


def inspect(html_text: str) -> dict:
    """What a live description says about itself: {body: digest of Plane's body now, stored_body, stored_meta: the
    digests the sync wrote (None: written before TASK-087), commit: the commit it was rendered from (None: main),
    meta_ok: the metadata area is exactly a metadata list with at most one `content` row whose digest matches}."""
    text = canonical(html_text)
    cut = text.rfind(META_SPLIT)
    body, meta = (text[:cut], text[cut:]) if cut != -1 else (text, "")
    rows = _CONTENT_ROW.findall(meta)
    stored = _CONTENT.match(rows[0].strip()) if len(rows) == 1 else None
    commit = _COMMIT.search(meta)
    out = {"body": _sha16(body), "stored_body": stored.group(1) if stored else None,
           "stored_meta": stored.group(2) if stored else None, "commit": commit.group(1) if commit else None,
           "rows": len(rows)}
    if len(rows) > 1 or (rows and not stored):
        out["meta_ok"] = False  # a second or a malformed content row: written by someone else
    elif not meta:
        out["meta_ok"] = not rows
    else:
        rest = _CONTENT_ROW.sub("", meta)
        shaped = bool(_META_SHAPE.match(rest))
        out["meta_ok"] = shaped and (out["stored_meta"] is None or _sha16(rest) == out["stored_meta"])
    return out


def edited(html_text: str, legacy_body: str | None = None) -> tuple[bool, dict]:
    """(a person changed the description since the sync wrote it, inspect's answer). An item written before
    TASK-087 (no digest) is compared with `legacy_body` (the digest of the short form it had)."""
    state = inspect(html_text)
    expected = state["stored_body"] or legacy_body
    return (not state["meta_ok"]) or expected is None or state["body"] != expected, state


# ---------------------------------------------------------------- rendering one task (the sync's and the broker's)

def secret_findings(text: str) -> list[tuple[str, int]]:
    """The harness content scan of a task file (harness.validation.scan_text_for_secrets): [(pattern name, line)].
    The installed harness, else the vendored copy beside this script; without either: ImportError (nothing is
    rendered rather than something unscanned)."""
    try:
        from harness.validation import scan_text_for_secrets
    except ImportError:
        vendored = str(ROOT / "tools/agent-harness")
        if vendored not in sys.path:
            sys.path.append(vendored)
        from harness.validation import scan_text_for_secrets
    return [(str(name), int(line)) for name, line in scan_text_for_secrets(text)]


def doc_index(root: Path) -> dict[str, str]:
    """Document id → repository path, for the ids a task names (decisions, related documents, dependencies)."""
    import yaml

    out: dict[str, str] = {}
    for folder in ("docs", "milestones", "tasks"):
        for path in sorted((root / folder).rglob("*.md")) if (root / folder).is_dir() else []:
            try:
                text = path.read_text(encoding="utf-8")
                end = text.find("\n---", 4) if text.startswith("---\n") else -1
                meta = yaml.safe_load(text[4:end]) if end != -1 else None
            except Exception:  # noqa: BLE001 - an unreadable document is simply not linkable
                continue
            if isinstance(meta, dict) and isinstance(meta.get("id"), str):
                out.setdefault(meta["id"], path.relative_to(root).as_posix())
    return out


def links_of(config: dict) -> dict:
    content = (config or {}).get("content") or {}
    return {"forgejo": content.get("forgejo") or plane_content.FORGEJO, "wiki": content.get("wiki") or None}


def split_task(text: str) -> tuple[dict, str]:
    import yaml

    end = text.find("\n---", 4) if text.startswith("---\n") else -1
    meta = (yaml.safe_load(text[4:end]) or {}) if end != -1 else {}
    return (meta if isinstance(meta, dict) else {}), (text[end + 4:] if end != -1 else text)


def html_length(markdown: str) -> int:
    """The length of the description HTML doku-plane writes for this Markdown (plane_content's cap, `fit`)."""
    return len(_sdk_markdown().to_html(markdown))


def render_inputs(root: Path, path: str, text: str, config: dict, commit: str | None, docs: dict[str, str]) -> dict:
    """The keyword arguments of plane_content.render for one task file, as the reconciliation renders it."""
    _, body = split_task(text)
    return {"body": body, "path": path, "links": links_of(config), "commit": commit, "docs": docs,
            "flagged": secret_findings(text) or None, "measure": html_length}


def task_file(root: Path, task_id: str) -> Path | None:
    found = sorted((root / "tasks").glob(f"{task_id}-*.md")) + sorted((root / "tasks").glob(f"{task_id}.md"))
    return found[0] if found else None


def verify(html_text: str, task_id: str | None, root: Path, config: dict, docs: dict[str, str] | None = None) -> dict:
    """{description_verified, description_check}: true only when Plane's description is what the sync wrote (both
    digests, nothing added) and its body is the rendering of the task file in `root` at the stored commit."""
    if not task_id:
        return {"description_verified": False, "description_check": "not a task from Git: no record to check against"}
    changed, state = edited(html_text)
    if state["stored_body"] is None:
        return {"description_verified": False, "description_check": "no content digest (written before TASK-087 or removed)"}
    if changed:
        return {"description_verified": False, "description_check": "edited in Plane since the sync wrote it"}
    path = task_file(root, task_id)
    if path is None:
        return {"description_verified": False, "description_check": "cannot be checked: the task file is not in the lead's checkout"}
    try:
        text = path.read_text(encoding="utf-8")
        meta, _ = split_task(text)
        inputs = render_inputs(root, path.relative_to(root).as_posix(), text, config, state["commit"],
                               docs if docs is not None else doc_index(root))
        rendered = plane_content.render(meta, **inputs)
    except Exception as error:  # noqa: BLE001 - unverifiable is unverified
        return {"description_verified": False, "description_check": f"cannot be checked: {type(error).__name__}"}
    if body_digest(rendered) != state["stored_body"]:
        return {"description_verified": False, "description_check": "differs from the task file at the stored commit (Git changed since, or the digest is not the sync's)"}
    if meta_digest(git_metadata(meta, path.relative_to(root).as_posix(), state["commit"])) != state["stored_meta"]:
        return {"description_verified": False, "description_check": "the metadata differs from what Git renders now (edited in Plane with a recomputed digest, or the program block changed since)"}
    return {"description_verified": True, "description_check": "as rendered from Git at " + (state["commit"] or "main")}


# ---------------------------------------------------------------- the commit the content is rendered from

def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None


def on_main(root: Path, commit: str, ref: str = "origin/main") -> bool | None:
    """Whether `commit` is an ancestor of `ref` as the checkout knows it (no network), from `git merge-base
    --is-ancestor`: True (exit 0), False (exit 1: known and not on it), None (any other answer: the commit or the ref
    is unknown here, e.g. a checkout behind the commit Windmill stored, or no Git checkout: cannot tell)."""
    if not (root / ".git").exists() or not SHA.match(commit or ""):
        return None
    result = _git(root, "merge-base", "--is-ancestor", commit, ref)
    if result is None or result.returncode not in (0, 1):
        return None
    return result.returncode == 0


def head_commit(root: Path, ref: str = "origin/main") -> tuple[str | None, str]:
    """(the checkout's HEAD when its tasks/, milestones/ and docs/ are clean and HEAD is on `ref`, else None; why).
    A commit not on main would give permalinks that answer 404."""
    if not (root / ".git").exists():
        return None, "not a Git checkout: links point at main"
    head = _git(root, "rev-parse", "HEAD")
    dirty = _git(root, "status", "--porcelain", "--", "tasks", "milestones", "docs")
    value = head.stdout.strip() if head is not None and head.returncode == 0 else ""
    if not SHA.match(value):
        return None, "HEAD unknown: links point at main"
    if dirty is None or dirty.returncode != 0 or dirty.stdout.strip():
        return None, "tasks/, milestones/ or docs/ have uncommitted changes: links point at main"
    known = on_main(root, value, ref)
    if known is None:
        return None, f"{ref} is not known in this checkout (fetch first): links point at main"
    if not known:
        return None, f"HEAD {value[:12]} is not on {ref} (not pushed): links point at main"
    return value, f"HEAD {value[:12]} (on {ref})"
