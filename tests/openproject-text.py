#!/usr/bin/env python3
"""Offline: the text-safety functions of scripts/openproject_text.py (neutral, quoted, gfm and their helpers) against
the shared corpus tests/fixtures/openproject/text-corpus.yaml and the CommonMark rules they model (TASK-095 review
rounds 2 to 5). These tests lived in tests/openproject-migrate.py; they moved here when the migration tool was retired
after the cutover (TASK-126), because the cycle and the structure tool still send every text through these functions.
No network, no listener.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(1, str(ROOT / "tests/fixtures/openproject"))
import fake_openproject  # noqa: E402
import openproject_api as op  # noqa: E402
import openproject_text as opt  # noqa: E402
import text_guard  # noqa: E402
import yaml  # noqa: E402

TOKEN = "PLACEHOLDER-OPENPROJECT-TOKEN-0123456789"
URL = "https://openproject.example.invalid"

CORPUS_FILE = ROOT / "tests" / "fixtures" / "openproject" / "text-corpus.yaml"
CORPUS = yaml.safe_load(CORPUS_FILE.read_text())["entries"]   # round 5 decision B: the one shared corpus
HOSTILE = [entry["source"] for entry in CORPUS if entry["id"].startswith("plane-")]
# a form at the start of a word: `_` is no letter (an unescaped `_` may vanish as emphasis: `_#12_` linked on 18.0.1)
LINK_FORMS = re.compile(r"(?<![A-Za-z0-9!#])(#{1,3}\d|(?:version|project|attachment|meeting|document|user|message|commit|source|wp|"
                        r"view)(?:#|:)|r\d+(?![A-Za-z0-9]))", re.I)


def rendered(markdown: str) -> str:
    """What CommonMark makes of inline text: backslash escapes removed, entities decoded."""
    import html
    return html.unescape(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", markdown))


def test_escaping():
    """One function makes untrusted text inert: the Markdown source holds no tag, no unescaped punctuation and no
    entity but its own; what it renders to holds every link form behind `!` and no macro, wiki link or mention; and
    nothing but the `!` and the invisible word joiners was added."""
    for text in HOSTILE:
        out = opt.neutral(text)
        assert "<" not in out and ">" not in out, (text, out)
        assert not re.search(r"(?<!\\)[`*_\[\]()#!|~{}]", out.replace("\\\\", "")), (text, out)
        assert not re.search(r"&(?!amp;|lt;|gt;)", out), (text, out)
        view = rendered(out)
        assert not LINK_FORMS.search(view), (text, view)
        assert not re.search(r"\{\{|\}\}|\[\[|\]\]|@(?!\u2060)", view), (text, view)
        normal = text.replace("\r\n", "\n").replace("\r", "\n").replace(opt.WORD_JOINER, "")
        bangs = re.compile(r"!(?=" + LINK_FORMS.pattern[len("(?<![A-Za-z0-9!#])"):] + ")", re.I)
        assert bangs.sub("", view.replace(opt.WORD_JOINER, "")) == bangs.sub("", normal), (text, view)
        assert view.replace(opt.WORD_JOINER, "").count("!") - normal.count("!") <= len(LINK_FORMS.findall(normal))
    # a quoted block: every line quoted, so no line of the text can be the note's last line
    block = opt.quoted("one\n\n`plane-comment:HOMEL-1:0123456789ab`")
    assert all(line.startswith(">") for line in block.split("\n"))


GFM_CORPUS = [entry["source"] for entry in CORPUS if entry["id"].startswith("r2-gfm-")]


def test_quoted_line_ends():
    """Round 3 item 6: a lone CR (and CRLF) ends a quoted line, so no line escapes the block quote."""
    out = opt.quoted("one\rtwo #3\r\nthree")
    assert out == "> one\n> two \\!\\#3\n> three", repr(out)
    assert all(line.startswith(">") for line in out.split("\n"))


def test_gfm_fence_opener():
    """Round 3 item 1: a backtick line whose info string holds a backtick opens no fence (CommonMark), so the next
    line is escaped; a real fence, and an unclosed one (rendered as code to the end), stay as written."""
    out = opt.gfm('``` `x`\nsee #12 <mention data-id="3" data-type="user">')
    assert out.split("\n")[1] == 'see !#12 &lt;mention data-id="3" data-type="user">', out
    assert opt.gfm("```py\n#12 <b>\n```\n#3") == "```py\n#12 <b>\n```\n!#3"
    assert opt.gfm("~~~ `x`\n#12\n~~~") == "~~~ `x`\n#12\n~~~", "a tilde fence may hold backticks"
    assert opt.gfm("```\n#12 <b>") == "```\n#12 <b>", "unclosed: code to the end"


def test_gfm_bypasses():
    """Round 3 item 2: a `](…)` without link text protects nothing; an escaped backtick opens no code span; an
    entity cannot spell a link form."""
    # (a) the title of something that is not a link is escaped; a real link's text is escaped, its destination kept
    assert opt.gfm('a](b "#12 <macro class=toc></macro>")') == 'a\\](b "!#12 &lt;macro class=toc>&lt;/macro>")'
    assert opt.gfm('[see #3](https://x.example/a#4 "t")') == '[see !#3](https://x.example/a#4 "t")'
    # (b) an escaped backtick is a character; an escaped backslash before a backtick still opens a span
    assert opt.gfm("\\`#12 <x> `") == "\\`!#12 &lt;x> `"
    assert opt.gfm("\\\\`#6 <x>`") == "\\\\`#6 <x>`"
    # (c) numeric and named entities render as their literal text
    out = opt.gfm("&#35;12 user&#35;4 &num;5 &#x23;6 a & b")
    assert "&#" not in out and "&num;" not in out and out.count("&amp;") == 5, out
    assert "&amp;!#35;12" in out and "user&amp;!#35;4" in out, out
    assert opt.gfm("&amp; &lt; &gt; &quot;") == "&amp; &lt; &gt; &quot;", "what neutral() writes is kept"


# CommonMark 0.31.2, "Code spans", examples 328 to 349 as I reproduce them from the rule: the input and the code
# spans it holds (backtick strings included). 344 and 346 are left out on purpose: there an HTML tag or an autolink
# takes precedence over the backticks inside it, which code_spans() does not model; gfm() writes every `<` outside
# code as `&lt;` and protects no autolink holding a backtick, so its output never has such a context (asserted below).
COMMONMARK_CODE_SPANS = [
    (328, "`foo`", ["`foo`"]),
    (329, "`` foo ` bar ``", ["`` foo ` bar ``"]),
    (330, "` `` `", ["` `` `"]),
    (331, "`  ``  `", ["`  ``  `"]),
    (332, "` a`", ["` a`"]),
    (333, "` b `", ["` b `"]),
    (334, "` `\n`  `", ["` `", "`  `"]),
    (335, "``\nfoo\nbar  \nbaz\n``", ["``\nfoo\nbar  \nbaz\n``"]),
    (336, "``\nfoo \n``", ["``\nfoo \n``"]),
    (337, "`foo   bar \nbaz`", ["`foo   bar \nbaz`"]),
    (338, "`foo\\`bar`", ["`foo\\`"]),
    (339, "``foo`bar``", ["``foo`bar``"]),
    (340, "` foo `` bar `", ["` foo `` bar `"]),
    (341, "*foo`*`", ["`*`"]),
    (342, "[not a `link](/foo`)", ["`link](/foo`"]),
    (343, "`<a href=\"`\">`", ["`<a href=\"`"]),
    (345, "`<https://foo.bar.`baz>`", ["`<https://foo.bar.`"]),
    (347, "```foo``", []),
    (348, "`foo", []),
    (349, "`foo``bar``", ["``bar``"]),
]
PAYLOAD = "#12 <macro class=toc></macro>"


def exposed(markdown: str, links: bool = False) -> str:
    """The text of `markdown` outside what rule A leaves as written (protected_regions(), replaced by NUL). With
    `links`, only code is blanked: a kept destination, URL or autolink stays visible between NULs, since it must be
    inert too (TASK-095 review round 1: a kept `#12` destination became text when CommonMark read no link)."""
    code = opt.code_regions(markdown)
    kept = [r for r in opt.protected_regions(markdown) if not (links and not any(a <= r[0] and r[1] <= b for a, b in code))]
    out = []
    for i, ch in enumerate(markdown):
        if any(a <= i < b for a, b in kept):
            out.append("\0")
        elif links and any(a == i for a, _ in opt.protected_regions(markdown)):
            out.append("\0" + ch)
        else:
            out.append(ch)
    return "".join(out)


def test_gfm_rule():
    """Round 4 item 1: the rule, not cases. Titles are never protected; a destination only after an unescaped
    [text] and only without whitespace, <, " or a backtick; code spans per paragraph by CommonMark's rule, and when in
    doubt not protected. The reviewer's cases, CommonMark's code span examples, and every combination of a small
    alphabet of prefixes and suffixes around a payload."""
    # (a) an escaped `[`, and an invalid destination: no link, nothing protected
    assert opt.gfm('\\[a](b "#12 <macro class=toc></macro>")') == '\\[a\\](b "!#12 &lt;macro class=toc>&lt;/macro>")'
    # TASK-095 (r4-2 on 18.0.1): a construct the link pattern does not take is still no link: its `](` is escaped
    assert opt.gfm('[a](<x "#12 <m>")') == '[a\\](&lt;x "!#12 &lt;m>")'
    assert opt.gfm('\\\\[a](b)') == '\\\\[a](b)', "an escaped backslash: the [ opens a link, b is kept"
    assert opt.gfm('[a](b "#5")') == '[a](b "!#5")', "a title is text"
    # a destination only of a complete link: no `)` (found by the generated cases), or an escaped `]`: text
    assert opt.gfm("[](#12 <macro class=toc></macro>") == "[\\](!#12 &lt;macro class=toc>&lt;/macro>"
    assert opt.gfm("[a\\](#12)") == "\\[a\\](!#12)"
    assert opt.gfm("[a](#t)") == "[a](#t)" and opt.gfm('[a](#t "t")') == '[a](#t "t")', "a complete link keeps it"
    # TASK-095 review round 1: a destination holding a link form is never kept (it is text whenever CommonMark reads
    # no link: `[x](#12 "a\\")` linked #12 on 18.0.1), nor a link whose title ends in an escaped quote
    assert opt.gfm("[a](#12)") == "\\[a\\](!#12)" and opt.gfm('[a](#12 "t")') == '\\[a\\](!#12 "t")'
    assert opt.gfm('[a](/u "t\\")') == '\\[a\\](/u "t\\")'
    assert opt.gfm("| [a](/u) |") == "| \\[a\\](/u) |", "no link kept on a line with an unescaped |"
    # review round 2: any backslash before a title's closing quote (comrak takes the longest title), a relative www.
    # destination in any case (it would autolink as text), and a revision form before `_`
    assert opt.gfm('[a](/u "t\\\\")') == '\\[a\\](/u "t\\\\")' and opt.gfm('[a](/u "t\\\\\\\\")').startswith("\\[a")
    assert opt.gfm("[a](www.x.example) [b](WWW.x.example/p)").count("\\[") == 2 and opt.gfm("[a](wwwx)") == "[a](wwwx)"
    assert opt.gfm("r12_ (r13_) r14. r15a") == "!r12_ (!r13_) !r14. r15a" and opt.neutral("r12_").startswith("\\!r12")
    # (b) a code span crosses a line break: it closes at "b`", the middle is text
    assert opt.gfm("see `a\nb` #12 <macro class=toc></macro> `c`") == \
        "see `a\nb` !#12 &lt;macro class=toc>&lt;/macro> `c`"
    # in doubt (the span would cross into another list item): nothing more in the paragraph is protected
    assert opt.gfm("- a `b\n- c #12 <m>` d") == "- a `b\n- c !#12 &lt;m>` d"
    # the functions agree with CommonMark's examples
    for number, text, spans in COMMONMARK_CODE_SPANS:
        found = opt.code_spans(text)
        assert [text[a:b] for a, b in found] == spans, (number, found)
    # 344 and 346 in gfm's output: the `<` is escaped, so the backticks are a code span there as code_spans() says
    for text in ('<a href="`">`', "<https://foo.bar.`baz>`"):
        out = opt.gfm(text)
        assert out.startswith("&lt;") and [out[a:b] for a, b in opt.code_spans(out)], out
    # generated: every prefix and suffix of up to two pieces around the payload
    import itertools
    alphabet = ["\\", "[", "](", "`", "``", "\n", "<", '"', "|", "]:", "*", "- ", "\n  "]
    pieces = [""] + alphabet + ["".join(x) for x in itertools.product(alphabet, repeat=2)]
    checked = 0
    for before in pieces:
        for after in pieces:
            out = opt.gfm(before + PAYLOAD + after)
            text = exposed(out)
            assert "<macro" not in text, (before, after, out)
            for match in re.finditer(r"#12", text):
                lead = text[max(0, match.start() - 2):match.start()]
                assert lead.endswith("!") or lead == "!\\", (before, after, out)
            checked += 1
    assert checked == len(pieces) ** 2 == 183 ** 2


ROUND5 = [entry["source"] for entry in CORPUS if entry["id"].startswith("r5-")]


def test_gfm_rule_a():
    """Round 5, rule A: what gfm() protects is decided by a rule that protects very little; the reviewer's inputs
    (backticks in a destination, a title or a reference definition, a fence in a list item, a table row, bare URLs)
    leave no form unescaped outside what the rule keeps."""
    for text in ROUND5:
        out = opt.gfm(text)
        view = exposed(out)
        assert "<macro" not in view and "<mention" not in view, (text, out)
        assert not re.search(r"(?<![!\\\w])#12|(?<!!)user#4", view.replace("!\\#", "!#")), (text, out)
    # the destinations and URLs rule A keeps, and what it does not
    # TASK-095 (r5-11 on 18.0.1): OpenProject's matcher reads an autolink's text, so a URL whose text holds a form is
    # text, with no autolink either (a WORD JOINER after the scheme)
    assert opt.gfm("https://x-#12") == "https\u2060://x-!#12", "a form in the URL's text: not kept"
    assert opt.gfm("https://x.example/a.#12") == "https\u2060://x.example/a.!#12", "observed inert, kept out all the same"
    assert opt.gfm("<https://x-#12>") == "&lt;https\u2060://x-!#12>", "an explicit autolink is judged the same"
    assert opt.gfm("https://x.example/a#12") == "<https://x.example/a#12>", "after a letter: no form, kept"
    assert opt.gfm("https://x.example/a") == "<https://x.example/a>", "a strict URL becomes an explicit autolink"
    assert opt.gfm("see https://x.example/a.") == "see <https://x.example/a>.", "trailing punctuation is text"
    assert opt.gfm("[c](javascript:alert)") == "\\[c\\](javascript:alert)", "a destination that does not pass: text"
    assert opt.gfm("[r]: /x\n[a](#12)") == "[r\\]: /x\n[a\\](!#12)", "a document with a reference keeps no destination"
    assert opt.gfm("  ```\n#12\n  ```") == "  ```\n!#12\n  ```", "an indented fence protects nothing"
    assert opt.gfm("a `#1` b\n`c") == "a `#1` b\n`c", "per-line pairing equals the paragraph's"
    assert opt.gfm("a `x\nb `#1` c") == "a `x\nb `!#1` c", "an unpaired backtick before changes the pairing: none"
    assert opt.gfm("a `#1` | b") == "a `!#1` | b", "an unescaped | in the paragraph: none"
    assert opt.gfm("a `#1` \\| b") == "a `#1` \\| b", "an escaped | does not count"
    # round 5 follow-up: (1) an image is never kept, inline, by reference or with a pointy destination
    assert opt.gfm("![i](https://img.example/p.png)") == "!\\[i\\](https\u2060://img.example/p.png)"
    assert opt.gfm("![x][r]\n\n[r]: https://img.example/p").startswith("!\\[x][r]")
    assert opt.gfm("![i](https://x/(a))").startswith("!\\[i\\]"), "no image through a <url> the rewrite makes"
    # (2) no protocol-relative destination, nor / and a backslash
    assert opt.gfm("[a](//other.example/x)") == "\\[a\\](//other.example/x)"
    assert opt.gfm("[a](/\\other.example/x)") == "\\[a\\](/\\other.example/x)"
    assert opt.gfm("[a](/x/y)") == "[a](/x/y)"
    # (3) no character reference in a kept URL or destination; & only before name=
    assert opt.gfm("https://x.example/?a=1&b.c=2") == "<https://x.example/?a=1&b.c=2>"
    assert opt.gfm("[d](/p?a=1&b_c=2#t)") == "[d](/p?a=1&b_c=2#t)"
    for bad in ("https://x.example/?a=&#35;12", "https://x.example/&amp;x=1", "https://x.example/?a=1&b", "https://x.example/&x;"):
        assert "<https" not in opt.gfm(bad), bad
    for bad in ("[e](/p?a=&#35;1)", "[e](/p&amp;x=1)", "[e](https://x.example/?q&)"):
        assert opt.gfm(bad).startswith("\\[e\\]"), bad


def test_text_corpus():
    """Round 5 decision B: every entry of the shared corpus. Adversarial: outside what rule A keeps as written, the
    output holds no tag, and what it renders to holds every link form behind `!` and no macro, wiki link or mention.
    Benign: exactly the recorded output (the cosmetic cost of rule A is visible in the fixture). TASK-095 (what
    OpenProject 18.0.1 rendered): outside what rule A keeps, no `](` or `]:` is unescaped and no scheme or `www.` can be
    autolinked; a plane entry (Plane text, sent through neutral()) holds no link construct and no autolink at all."""
    ids = [entry["id"] for entry in CORPUS]
    assert len(ids) == len(set(ids)) and {entry["kind"] for entry in CORPUS} == {"adversarial", "plane", "quoted", "benign"}
    assert len(HOSTILE) == 18 and len(GFM_CORPUS) == 4 and len(ROUND5) == 11
    assert all(entry["id"].startswith("plane-") for entry in CORPUS if entry["kind"] == "plane")
    # review round 1: plane-01 to plane-14 also go live through neutral(); quoted() has live entries of its own
    assert [e["id"] for e in CORPUS if e.get("also") == "plane"] == [f"plane-{n:02d}" for n in range(1, 15)]
    assert sum(e["kind"] == "quoted" for e in CORPUS) >= 2
    autolink = re.compile(r"(?i)(?:https?|ftp):|www\.")
    for entry in CORPUS:
        if entry["kind"] in ("plane", "quoted"):
            out = opt.neutral(entry["source"]) if entry["kind"] == "plane" else opt.quoted(entry["source"])
            shown = rendered(out.replace("\u2060", "\0"))
            assert not re.search(r"(?<!\\)[\[\]<]", out.replace("\\\\", "")) and not autolink.search(shown), (entry["id"], out)
            assert not LINK_FORMS.search(shown) and not re.search(r"@[^\0]|\{\{|\[\[", shown), (entry["id"], out)
            assert opt.gfm(out) == out, (entry["id"], out)
            continue
        out = opt.gfm(entry["source"])
        if entry["kind"] == "benign":
            assert out == entry["expected"] and opt.gfm(out) == out, (entry["id"], out)
            continue
        assert "expected" not in entry or out == entry["expected"], (entry["id"], out)
        view = exposed(out)
        assert not re.search(r"<[A-Za-z/!?]", view), (entry["id"], out)
        assert not re.search(r"(?<!\\)\](?=:|\((?!\0))", view.replace("\\\\", "")), (entry["id"], out)
        shown = rendered(view.replace("\u2060", "\0"))
        assert not autolink.search(shown), (entry["id"], out)
        # the forms: kept destinations and URLs visible (they must be inert even as text)
        shown = rendered(exposed(out, links=True).replace("\u2060", "\0"))
        assert not LINK_FORMS.search(shown.replace("workPackageValue", "wpv")), (entry["id"], out)
        # review round 2: a kept destination may render as text; a relative `www.` one would autolink then
        assert not re.search(r"(?i)(?<![/\w.])www\.", shown), (entry["id"], out)
        assert not re.search(r"(?<!!)(?:workPackageValue|projectLabel):|\{\{|\[\[|@[^\0]", shown), (entry["id"], out)


def test_text_into_openproject():
    """Every text the tools send passes plain(), neutral() or gfm() (the guarded client refuses anything else, in
    every test); Git's descriptions keep their Markdown but no link form, mention, macro or tag outside code; the
    footer's values are neutral."""
    guard = text_guard.GuardedClient(URL, token_env="OPENPROJECT_LEAD_TOKEN", transport=fake_openproject.Fake(token=TOKEN),
                                     token=TOKEN, sleep=lambda s: None)
    for payload, why in (({"subject": "raw"}, "subject"), ({"description": {"raw": "raw"}}, "description.raw"),
                         ({"description": {"raw": opt.plain("x")}}, "plain() for formatted text"),
                         ({"comment": {"raw": "x"}}, "comment.raw"), ({"customField7": "TASK-001"}, "customField7")):
        try:
            guard.post("work_packages", payload)
            refusal = None
        except AssertionError as error:
            refusal = str(error)
        assert refusal and "text sent without plain(), neutral() or gfm()" in refusal and why in refusal, (why, refusal)
    for text in GFM_CORPUS:
        out = opt.gfm(text)
        assert isinstance(out, opt.Text) and out.kind == "gfm"
        view = rendered(out)
        assert not LINK_FORMS.search(view.replace("workPackageValue", "wpv")), (text, view)
        assert not re.search(r"workPackageValue:|projectLabel:", view.replace("!workPackageValue", "").replace("!projectLabel", ""))
        assert "<" not in out and not re.search(r"\{\{|\[\[|@\w", view), (text, out)
        assert opt.gfm(out) == out, "idempotent"
    # rule A: a one-line code span and an unindented fence are left as written; a link keeps a strict destination
    # and a bare strict URL becomes an explicit autolink, each only if its text holds no link form (text otherwise,
    # and no autolink: TASK-095 review round 1, a kept destination is text whenever CommonMark reads no link)
    code = "x `#12 <b>` y\n```\n#12 <mention>user#4</mention>\n```\n[a](https://x.example/#12) https://x.example/#3"
    assert opt.gfm(code) == ("x `#12 <b>` y\n```\n#12 <mention>user#4</mention>\n```\n\\[a\\](https\u2060://x.example/!#12) "
                             "https\u2060://x.example/!#3")
    assert opt.gfm("[a](https://x.example/a#12)") == "[a](https://x.example/a#12)", "after a letter: no form, kept"
    assert opt.gfm("see https://x.example/a") == "see <https://x.example/a>"
    for text in HOSTILE:   # gfm() never changes what neutral() made (notes are gfm() of neutral parts)
        assert opt.gfm(opt.neutral(text)) == opt.neutral(text), text


def main():
    tests = (test_escaping, test_quoted_line_ends, test_gfm_fence_opener, test_gfm_bypasses, test_gfm_rule,
             test_gfm_rule_a, test_text_corpus, test_text_into_openproject)
    for test in tests:
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            test()
    print("PASS: openproject-text (neutral() makes untrusted text inert; quoted() keeps every line in the quote; gfm() "
          "rule A on fences, code spans, links, autolinks and entities; the shared corpus: adversarial, Plane text, "
          "quoted and benign entries; the guarded client refuses any text not sent through plain(), neutral() or gfm())")


if __name__ == "__main__":
    main()
