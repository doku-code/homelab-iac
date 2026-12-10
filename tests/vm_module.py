"""Helper the guest root tests import, not a test: which doku-tofu-modules module a root's guest comes from.

A root whose VM holds state must take it from headless-vm, the module with prevent_destroy, and must not keep an
inline VM resource beside it (WP #353). A live container root takes its container from lxc-container, the strict
variant, or from lxc-container-host-mounts when its mounts and devices are managed on the host (WP #354). A
substring search over main.tf would accept a comment or another repository's path; this reads the source argument
of the root's own module block.
"""

import re
from pathlib import Path

MODULES = r"git::https://git\.doku-lab\.net/doku-automation/doku-tofu-modules\.git//modules/"
PROTECTED_SOURCE = re.compile(MODULES + r"headless-vm\?ref=[0-9a-f]{40}")
INLINE_VM = re.compile(r'^\s*resource\s+"proxmox_virtual_environment_vm"', re.M)
INLINE_CONTAINER = re.compile(r'^\s*resource\s+"proxmox_virtual_environment_container"', re.M)
CONTAINER_MODULES = ("lxc-container", "lxc-container-host-mounts")


def _block_body(text, start):
    """The text between the brace at start and its match, skipping strings and comments."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "#" or text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    raise AssertionError("unbalanced braces")


def module_source(root, name):
    """The source argument of module "<name>" in the root's *.tf files, at the block's top level."""
    blocks = [(text, m.end() - 1) for text in (tf.read_text() for tf in sorted(Path(root).glob("*.tf")))
              for m in re.finditer(r'^module\s+"' + re.escape(name) + r'"\s*\{', text, re.M)]
    assert len(blocks) == 1, f'{root}: one module "{name}" block, found {len(blocks)}'
    body = _block_body(*blocks[0])
    sources = re.findall(r'^  source\s*=\s*"([^"]*)"', body, re.M)
    assert len(sources) == 1, f'{root}: module "{name}" has one source argument, found {len(sources)}'
    return sources[0]


def assert_protected_vm(root, name, why):
    """The root's VM comes from headless-vm pinned to a full commit, and the root has no inline VM resource."""
    source = module_source(root, name)
    assert PROTECTED_SOURCE.fullmatch(source), f"{root}: {why}: module {name} must be headless-vm at a commit, not {source}"
    for tf in sorted(Path(root).glob("*.tf")):
        assert not INLINE_VM.search(tf.read_text()), f"{tf}: an inline VM resource beside the module ({why})"


def assert_container_module(root, name, module, why):
    """The root's containers come from the named lxc-container variant pinned to a full commit, and the root has no
    inline container resource."""
    assert module in CONTAINER_MODULES, module
    source = module_source(root, name)
    assert re.fullmatch(MODULES + re.escape(module) + r"\?ref=[0-9a-f]{40}", source), \
        f"{root}: {why}: module {name} must be {module} at a commit, not {source}"
    for tf in sorted(Path(root).glob("*.tf")):
        assert not INLINE_CONTAINER.search(tf.read_text()), f"{tf}: an inline container resource beside the module ({why})"
