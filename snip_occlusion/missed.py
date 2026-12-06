"""Missed parts: mark the one bit of an answer you got wrong.

While reviewing, the student selects the words they did not remember
on the answer and marks them. That bit is then

- highlighted inside the field itself (a <mark> with inline styles, so
  it shows on AnkiDroid / AnkiMobile and in the editor too), turning
  from amber to red the more often it is missed, and
- given a "drill" card of its own: the same question and the rest of
  the answer with the missed part left as a gap. It goes to the front
  of the new cards, so the weak spot gets its own schedule while the
  card as a whole keeps its progress.

Everything here is string work on field HTML plus a `col`/`card`
parameter - no aqt - so it is tested against a real collection.
missed_review.py wires it into Anki's reviewer.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass

MARK_CLASS = "sn-missed"
DEFAULT_TAG = "missed-part"
UNDO_NAME = "Mark Missed Part"

# fields never shown as card text, or that hold the source rather than
# the card (the Reveal source panel): a selection never comes from them
SKIP_FIELDS = frozenset(
    {
        "Occlusion ID",
        "Image",
        "Masks",
        "Target",
        "Mode",
        "Search Text",
        "Source",
        "Source Text",
    }
)

# highlight colour by how often the bit has been missed: 1, 2, 3+
_COLOURS = ("#ffe3a3", "#ffb870", "#ff8a80")

GAP_HTML = (
    '<span class="sn-gap" style="color:#e8590c;font-weight:bold;">'
    "[&hellip;]</span>"
)
DRILL_LABEL = "&#127919; Fill the gap: the part you missed"

# tags that end a line: a selection running across them reads as a
# line break, so they count as whitespace when matching
_BLOCK_TAGS = frozenset(
    "address article aside blockquote br dd details div dl dt "
    "figcaption figure footer h1 h2 h3 h4 h5 h6 header hr li main nav "
    "ol p pre section summary table tbody td tfoot th thead tr ul".split()
)
_TAG_RE = re.compile(r"<\s*(/?)\s*([a-zA-Z][a-zA-Z0-9-]*)[^>]*>", re.S)
_MARK_TAG_RE = re.compile(r"<\s*(/?)\s*mark\b[^>]*>", re.I | re.S)
_ENTITY_RE = re.compile(r"&(?:#\d+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")
_CLOZE_OPEN_RE = re.compile(r"\{\{c\d+::")
# innermost first: a cloze whose text holds no other cloze
_CLOZE_RE = re.compile(
    r"\{\{c\d+::((?:(?!\{\{c\d+::).)*?)(?:::[^{}]*?)?\}\}", re.S
)
_SN_CLASS_RE = re.compile(
    r"""\bclass\s*=\s*["'][^"']*\b%s\b""" % MARK_CLASS, re.I
)
_MISSES_RE = re.compile(r"""data-misses\s*=\s*["']?(\d+)""")
_INVISIBLE = frozenset("​‌‍﻿­")


# ------------------------------------------------------------ scanning


@dataclass
class _Char:
    """One character of a field as it reads on the card."""

    ch: str
    start: int = -1  # its span in the field HTML; -1: a tag's line break
    end: int = -1
    mark: int | None = None  # the innermost missed-part <mark> around it


@dataclass
class _Mark:
    start: int  # the span of its opening tag
    end: int
    count: int


def _innermost(stack: list) -> int | None:
    for item in reversed(stack):
        if item is not None:
            return item
    return None


def _scan(source: str) -> tuple[list[_Char], list[_Mark]]:
    """The field's visible characters, each tied to its HTML span.

    Tags are skipped (block tags read as a line break), entities read
    as the character they stand for, cloze markers are invisible and
    a cloze hint is dropped (the answer side shows the cloze text,
    not its hint).
    """
    s = source or ""
    n = len(s)
    chars: list[_Char] = []
    marks: list[_Mark] = []
    stack: list = []  # one entry per open <mark>: its index, or None
    cloze = 0
    i = 0
    while i < n:
        c = s[i]
        if c == "<":
            if s.startswith("<!--", i):
                j = s.find("-->", i + 4)
                i = n if j < 0 else j + 3
                continue
            m = _TAG_RE.match(s, i)
            if m:
                closing, name = m.group(1) == "/", m.group(2).lower()
                if name in _BLOCK_TAGS:
                    chars.append(_Char(" "))
                if name == "mark":
                    if closing:
                        if stack:
                            stack.pop()
                    elif not m.group(0).endswith("/>"):
                        if _SN_CLASS_RE.search(m.group(0)):
                            cm = _MISSES_RE.search(m.group(0))
                            count = int(cm.group(1)) if cm else 1
                            marks.append(_Mark(m.start(), m.end(), count))
                            stack.append(len(marks) - 1)
                        else:
                            stack.append(None)
                elif name in ("script", "style") and not closing:
                    j = s.lower().find("</" + name, m.end())
                    k = s.find(">", j) if j >= 0 else -1
                    i = n if k < 0 else k + 1
                    continue
                i = m.end()
                continue
        elif c == "&":
            m = _ENTITY_RE.match(s, i)
            if m:
                ch = html.unescape(m.group(0))
                if len(ch) == 1:
                    chars.append(_Char(ch, i, m.end(), _innermost(stack)))
                    i = m.end()
                    continue
        elif c == "{":
            m = _CLOZE_OPEN_RE.match(s, i)
            if m:
                cloze += 1
                i = m.end()
                continue
        elif cloze and s.startswith("}}", i):
            cloze -= 1
            i += 2
            continue
        elif cloze and s.startswith("::", i):
            j = s.find("}}", i + 2)
            if j >= 0:
                cloze -= 1
                i = j + 2
                continue
        chars.append(_Char(c, i, i + 1, _innermost(stack)))
        i += 1
    return chars, marks


def _flat(chars: list[_Char]) -> tuple[str, list[int]]:
    """The visible text with whitespace collapsed, and for each of its
    characters the index of the _Char it came from."""
    out: list[str] = []
    idx: list[int] = []
    for k, c in enumerate(chars):
        if c.ch in _INVISIBLE:
            continue
        if c.ch.isspace():
            if out and out[-1] == " ":
                continue
            out.append(" ")
        else:
            out.append(c.ch)
        idx.append(k)
    return "".join(out), idx


def _norm(text: str) -> str:
    text = "".join(ch for ch in (text or "") if ch not in _INVISIBLE)
    return re.sub(r"\s+", " ", text)


def _fold(text: str) -> str:
    # lower-case without changing the length (the index map relies on it)
    return "".join(
        lo if len(lo) == 1 else ch for ch, lo in ((ch, ch.lower()) for ch in text)
    )


def _common_suffix(a: str, b: str) -> int:
    k = 0
    limit = min(len(a), len(b))
    while k < limit and a[-1 - k] == b[-1 - k]:
        k += 1
    return k


def _common_prefix(a: str, b: str) -> int:
    k = 0
    limit = min(len(a), len(b))
    while k < limit and a[k] == b[k]:
        k += 1
    return k


def _apply(source: str, edits: list) -> str:
    """Apply (start, end, replacement) edits, listed left to right;
    insertions at one position keep their listed order."""
    ordered = sorted(
        enumerate(edits), key=lambda e: (e[1][0], e[1][1], e[0]), reverse=True
    )
    out = source
    for _seq, (start, end, text) in ordered:
        out = out[:start] + text + out[end:]
    return out


def _real(chars: list[_Char], start: int, end: int) -> list[_Char]:
    return [c for c in chars[start:end] if c.start >= 0]


def _runs(chars: list[_Char]) -> list[list[_Char]]:
    """Split into runs that sit side by side in the HTML (no tag
    between) and inside the same missed-part mark (or none)."""
    runs: list[list[_Char]] = []
    for c in chars:
        if runs and runs[-1][-1].end == c.start and runs[-1][-1].mark == c.mark:
            runs[-1].append(c)
        else:
            runs.append([c])
    return runs


# ------------------------------------------------------------- finding


@dataclass
class Hit:
    """Where a selection sits in a note: the field, and its visible
    characters [start, end) as _scan counts them."""

    field: str
    start: int
    end: int
    text: str  # the missed words as plain text


def find(fields, text: str, before: str = "", after: str = "") -> Hit | None:
    """Locate the selected `text` in the note's fields.

    `fields` is note.items(). `before` / `after` are the words around
    the selection on screen: when the text occurs more than once (a
    word in both the question and the answer, say), the occurrence
    whose surroundings match best wins, then the later field (answer
    fields come after the question). Matching ignores whitespace
    differences; case is ignored only when no exact match exists.
    """
    raw = text or ""
    lead = raw[: len(raw) - len(raw.lstrip())]
    trail = raw[len(raw.rstrip()):]
    needle = _norm(raw.strip())
    if not needle.strip():
        return None
    before_n = _norm((before or "") + lead)
    after_n = _norm(trail + (after or ""))
    scanned = []
    for order, (name, value) in enumerate(fields):
        if name in SKIP_FIELDS or not value:
            continue
        chars, _marks = _scan(value)
        hay, idx = _flat(chars)
        scanned.append((order, name, chars, hay, idx))
    for fold in (False, True):
        f = _fold if fold else (lambda t: t)
        nd, b, a = f(needle), f(before_n), f(after_n)
        best = None
        for order, name, chars, hay, idx in scanned:
            h = f(hay)
            pos = h.find(nd)
            while pos >= 0:
                score = _common_suffix(b, h[:pos]) + _common_prefix(
                    a, h[pos + len(nd):]
                )
                key = (score, order, -pos)
                if best is None or key > best[0]:
                    start = idx[pos]
                    end = idx[pos + len(nd) - 1] + 1
                    best = (key, name, chars, start, end)
                pos = h.find(nd, pos + 1)
        if best is not None:
            _key, name, chars, start, end = best
            plain = _norm("".join(c.ch for c in chars[start:end])).strip()
            return Hit(name, start, end, plain)
    return None


# ------------------------------------------------------------- marking


def mark_style(count: int) -> str:
    colour = _COLOURS[min(max(count, 1), len(_COLOURS)) - 1]
    return (
        "background-color:%s;color:#1a1a1a;border-radius:3px;"
        "padding:0 1px;" % colour
    )


def mark_title(count: int) -> str:
    return "Missed %d time%s" % (count, "" if count == 1 else "s")


def _open_tag(count: int) -> str:
    return '<mark class="%s" data-misses="%d" title="%s" style="%s">' % (
        MARK_CLASS,
        count,
        mark_title(count),
        mark_style(count),
    )


def add_mark(field_html: str, start: int, end: int) -> tuple[str, int]:
    """Highlight visible characters [start, end) of the field.

    Returns (new_html, count): how many times this bit has now been
    missed. Each run of text between tags is wrapped on its own, so
    the result nests correctly however the selection crosses bold,
    paragraphs or cloze markers. Missed-part marks already inside the
    range are counted up instead of wrapped again, and everything in
    the range takes the new count.
    """
    chars, marks = _scan(field_html)
    span = _real(chars, start, end)
    touched = sorted({c.mark for c in span if c.mark is not None})
    count = max((marks[m].count for m in touched), default=0) + 1
    edits = [(marks[m].start, marks[m].end, _open_tag(count)) for m in touched]
    for run in _runs([c for c in span if c.mark is None]):
        text = "".join(c.ch for c in run)
        if not text.strip() and any(ch in text for ch in "\n\r\t"):
            continue  # layout whitespace between tags, not words
        edits.append((run[0].start, run[0].start, _open_tag(count)))
        edits.append((run[-1].end, run[-1].end, "</mark>"))
    return _apply(field_html, edits), count


def gap(field_html: str, start: int, end: int, gap_html: str = GAP_HTML) -> str:
    """The field with visible characters [start, end) replaced by a gap
    (the tags around them stay, so the HTML keeps its shape)."""
    chars, _marks = _scan(field_html)
    span = _real(chars, start, end)
    if not span:
        return field_html
    edits = []
    for k, run in enumerate(_runs(span)):
        edits.append((run[0].start, run[-1].end, gap_html if k == 0 else ""))
    return _apply(field_html, edits)


def strip_marks(field_html: str) -> str:
    """The field without any missed-part highlights (text kept)."""
    s = field_html or ""
    edits = []
    stack: list = []
    for m in _MARK_TAG_RE.finditer(s):
        if m.group(1):
            opener = stack.pop() if stack else None
            if opener is not None:
                edits.append(opener)
                edits.append((m.start(), m.end(), ""))
        else:
            ours = _SN_CLASS_RE.search(m.group(0))
            stack.append((m.start(), m.end(), "") if ours else None)
    edits.sort()
    return _apply(s, edits)


def count_marks(field_html: str) -> int:
    return sum(
        1
        for m in _MARK_TAG_RE.finditer(field_html or "")
        if not m.group(1) and _SN_CLASS_RE.search(m.group(0))
    )


def clozes_to_text(field_html: str) -> str:
    """{{c1::text::hint}} -> text, nested clozes included."""
    out = field_html or ""
    while True:
        new = _CLOZE_RE.sub(lambda m: m.group(1), out)
        if new == out:
            return out
        out = new


# --------------------------------------------------------- drill cards


def drill_ref(note_id: int, text: str) -> str:
    """Ties a drill card to its parent note and the bit it drills, so
    missing the same bit again finds the drill instead of making a
    second one."""
    key = hashlib.sha1(_fold(_norm(text).strip()).encode("utf-8"))
    return "%d:%s" % (note_id, key.hexdigest()[:10])


def _clean(field_html: str) -> str:
    return clozes_to_text(strip_marks(field_html or "")).strip()


def drill_fields(fields, hit: Hit, ref: str) -> dict:
    """The drill card for `hit`, as text-card fields.

    Front: the original question, then the field the bit was missed
    in with that bit left as a gap. Back: the missed bit itself. The
    heading, notes and source come along, so Reveal source still
    works. Earlier highlights are left out of the copy (they would
    give away the answer, or just clutter it) and cloze markup is
    turned into plain text.
    """
    vals = dict(fields)
    names = [n for n, _ in fields]
    if "Front" in vals and hit.field != "Front":
        prompt = vals["Front"]
    elif names and hit.field != names[0] and names[0] not in SKIP_FIELDS:
        prompt = vals[names[0]]
    else:
        prompt = ""
    gapped = _clean(gap(vals[hit.field], hit.start, hit.end))
    parts = [
        '<div class="sn-drill" data-ref="%s" style="font-size:0.7em;'
        'color:#888;margin-bottom:12px;">%s</div>' % (ref, DRILL_LABEL)
    ]
    prompt = _clean(prompt)
    if prompt:
        parts.append(prompt)
        parts.append(
            '<div style="border-top:1px dashed #bbb;margin:12px 0;"></div>'
        )
    parts.append(gapped)
    back = '<span class="sn-drill-answer" style="%s">%s</span>' % (
        mark_style(1),
        html.escape(hit.text, quote=False),
    )
    return {
        "front": "\n".join(parts),
        "back": back,
        "notes": _clean(vals.get("Notes", "")) if hit.field != "Notes" else "",
        # a bit missed in the heading must not be given away above it
        "heading": (
            _clean(vals.get("Heading", "")) if hit.field != "Heading" else ""
        ),
        "source": vals.get("Source", "") or "",
        "source_text": vals.get("Source Text", "") or "",
    }


# ------------------------------------------------- the whole operation


@dataclass
class Result:
    status: str  # "ok" | "not_found" | "is_drill"
    text: str = ""
    count: int = 0
    # what happened to the drill card: "added", "due" (an existing one
    # brought back), "queued" (an existing one not yet learned, moved
    # to the front), "suspended", or "" (none made)
    drill: str = ""
    style: str = ""
    title: str = ""


# Anki's own tags that say something about the parent card, not its
# drill: a drill must not start life as a leech or marked
_NOT_COPIED_TAGS = frozenset({"leech", "marked"})


def _clean_tag(tag: str) -> str:
    return "_".join((tag or "").split()) or DEFAULT_TAG


def _drill_tag(tag: str) -> str:
    return tag + "::drill"


def _existing_drill(col, tag: str, ref: str):
    needle = 'data-ref="%s"' % ref
    for nid in col.find_notes('"tag:%s"' % _drill_tag(tag)):
        note = col.get_note(nid)
        if any(needle in value for value in note.fields):
            return note
    return None


def _bring_back(col, drill_note) -> str:
    """Make an existing drill card come up again soon."""
    cards = drill_note.cards()
    new = [c.id for c in cards if c.type == 0 and c.queue == 0]
    review = [c.id for c in cards if c.type == 2 and c.queue == 2]
    if new:
        col.sched.reposition_new_cards(
            card_ids=new,
            starting_from=0,
            step_size=1,
            randomize=False,
            shift_existing=False,
        )
    if review:
        col.sched.set_due_date(review, "0")
        return "due"
    if new or any(c.queue in (1, 3) for c in cards):
        return "queued"  # still being learned: it comes up anyway
    return "suspended"


def record_miss(
    col,
    card,
    payload: dict,
    tag: str = DEFAULT_TAG,
    make_drill: bool = True,
    attach_source: bool = True,
) -> Result:
    """Mark the selection in `payload` (text, before, after) as missed
    on `card`'s note, and make or bring back its drill card.

    Everything is one undo step ("Mark Missed Part").
    """
    from . import notes as notes_mod

    tag = _clean_tag(tag)
    note = card.note()
    if note.has_tag(_drill_tag(tag)):
        return Result("is_drill")
    items = list(note.items())
    hit = find(
        items,
        payload.get("text", ""),
        payload.get("before", ""),
        payload.get("after", ""),
    )
    if hit is None:
        return Result("not_found")

    undo_pos = col.add_custom_undo_entry(UNDO_NAME)
    new_html, count = add_mark(note[hit.field], hit.start, hit.end)
    note[hit.field] = new_html
    note.add_tag(tag)
    col.update_note(note)

    drill = ""
    if make_drill and not notes_mod.is_occlusion_note(note):
        ref = drill_ref(note.id, hit.text)
        existing = _existing_drill(col, tag, ref)
        if existing is not None:
            drill = _bring_back(col, existing)
        else:
            f = drill_fields(items, hit, ref)
            skip = _NOT_COPIED_TAGS | {tag.lower()}
            parent_tags = [t for t in note.tags if t.lower() not in skip]
            drill_note = notes_mod.add_text_note(
                col,
                card.odid or card.did,
                f["front"],
                f["back"],
                f["notes"],
                source=f["source"] or None,
                source_text=f["source_text"],
                attach_source=attach_source,
                heading=f["heading"],
                tags=parent_tags + [_drill_tag(tag)],
            )
            col.sched.reposition_new_cards(
                card_ids=[c.id for c in drill_note.cards()],
                starting_from=0,
                step_size=1,
                randomize=False,
                shift_existing=False,
            )
            drill = "added"
    try:
        col.merge_undo_entries(undo_pos)
    except Exception:
        pass  # still undoable, just in more than one step
    return Result(
        "ok", hit.text, count, drill, mark_style(count), mark_title(count)
    )


def clear_marks(col, note, tag: str = DEFAULT_TAG) -> int:
    """Take every missed-part highlight off the note (and its tag).
    Returns how many highlights went; drill cards stay."""
    tag = _clean_tag(tag)
    n = sum(count_marks(v) for v in note.fields)
    if not n and not note.has_tag(tag):
        return 0
    undo_pos = col.add_custom_undo_entry("Clear Missed Parts")
    for name, value in note.items():
        cleaned = strip_marks(value)
        if cleaned != value:
            note[name] = cleaned
    note.remove_tag(tag)
    col.update_note(note)
    try:
        col.merge_undo_entries(undo_pos)
    except Exception:
        pass
    return n
