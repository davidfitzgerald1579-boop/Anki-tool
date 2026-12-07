"""Cards you don't get: set one aside while reviewing, make sense of it later.

Some cards fail not because they are forgotten but because they were
never understood, and drilling those again only teaches the words. So
while reviewing, one press sets such a card aside:

- its note is tagged (default "dont-get-it"): the tag is the list of
  cards waiting to be made sense of, and it syncs like any tag, and
- the card is suspended, so it stops costing reviews (and failures)
  until it is understood.

Later, the "Cards I don't get yet" window goes through the list: the
card, what is confusing about it, an AI explanation in plain English
with a worked example (which can be kept on the card), and "Got it",
which puts the card back into the reviews, due today.

Everything here works on a `col` and its notes and cards - no aqt - so
it is tested against a real collection. dontget_review.py wires it
into the reviewer and the main screens, dontget_window.py is the
window.
"""

from __future__ import annotations

import html
import re

from . import missed

DEFAULT_TAG = "dont-get-it"
UNDO_SET_ASIDE = "Set Aside (Don't Get It)"
UNDO_GOT_IT = "Got It (Back into Reviews)"
UNDO_KEEP = "Keep Explanation"

# card queue / type values (anki.consts)
_QUEUE_SUSPENDED = -1
_TYPE_NEW = 0
_TYPE_REVIEW = 2

# fields that hold the card's source rather than the card itself: they
# go to the AI as the source text, not as part of the card
_SOURCE_TEXT_FIELDS = ("Source Text", "Search Text")

# where an explanation can be kept on a note, best first: a field the
# back of the card shows. Never one the front shows (Front, Heading,
# an occlusion card's Header/Footer): it would give the answer away.
_KEEP_FIELDS = ("Notes", "Back Extra", "Extra", "Comments", "Back")

EXPLAIN_HEADINGS = ("In plain English", "Why", "Example", "Remember it", "Check")


def clean_tag(tag) -> str:
    return "_".join((tag or "").split()) or DEFAULT_TAG


# ------------------------------------------------------- set aside / back


def set_aside(col, card, tag: str = DEFAULT_TAG, suspend: bool = True) -> int:
    """Put `card` on the list of cards not yet understood.

    The note is tagged and, with `suspend`, the card leaves the
    reviews until it is marked understood. One undo step. Returns how
    many notes are now waiting.
    """
    tag = clean_tag(tag)
    note = card.note()
    undo_pos = col.add_custom_undo_entry(UNDO_SET_ASIDE)
    if not note.has_tag(tag):
        note.add_tag(tag)
        col.update_note(note)
    if suspend and card.queue != _QUEUE_SUSPENDED:
        col.sched.suspend_cards([card.id])
    try:
        col.merge_undo_entries(undo_pos)
    except Exception:
        pass  # still undoable, just in more than one step
    return count(col, tag)


def waiting(col, tag: str = DEFAULT_TAG) -> list:
    """Ids of the notes waiting to be made sense of, longest waiting
    first (by when the note was last changed, which for most is when
    it was set aside)."""
    tag = clean_tag(tag)
    nids = list(col.find_notes('"tag:%s"' % tag))
    stamps = {}
    for nid in nids:
        try:
            stamps[nid] = col.get_note(nid).mod
        except Exception:
            stamps[nid] = 0
    return sorted(nids, key=lambda nid: (stamps[nid], nid))


def count(col, tag: str = DEFAULT_TAG) -> int:
    return len(col.find_notes('"tag:%s"' % clean_tag(tag)))


def card_for(col, nid: int):
    """The card to show for a waiting note: the one taken out of the
    reviews (the one set aside), else its first card."""
    cards = col.get_note(nid).cards()
    if not cards:
        return None
    for card in cards:
        if card.queue == _QUEUE_SUSPENDED:
            return card
    return cards[0]


def got_it(col, nid: int, tag: str = DEFAULT_TAG) -> str:
    """The note is understood now: off the list and back into the
    reviews. One undo step.

    Its suspended cards are unsuspended; one that was in the reviews
    is made due today (so the new understanding is tested while it is
    fresh) and a new one goes to the front of the new cards. Returns
    what happened to the card(s): "due", "new", "learning" (it comes
    back by itself) or "" (nothing was suspended: only the tag went).
    """
    tag = clean_tag(tag)
    note = col.get_note(nid)
    suspended = [c for c in note.cards() if c.queue == _QUEUE_SUSPENDED]
    undo_pos = col.add_custom_undo_entry(UNDO_GOT_IT)
    if note.has_tag(tag):
        note.remove_tag(tag)
        col.update_note(note)
    outcome = ""
    if suspended:
        col.sched.unsuspend_cards([c.id for c in suspended])
        review = [c.id for c in suspended if c.type == _TYPE_REVIEW]
        new = [c.id for c in suspended if c.type == _TYPE_NEW]
        if review:
            col.sched.set_due_date(review, "0")
            outcome = "due"
        elif new:
            col.sched.reposition_new_cards(
                card_ids=new,
                starting_from=0,
                step_size=1,
                randomize=False,
                shift_existing=False,
            )
            outcome = "new"
        else:
            outcome = "learning"
    try:
        col.merge_undo_entries(undo_pos)
    except Exception:
        pass
    return outcome


# ------------------------------------------------------- the card as text


def plain(field_html: str) -> str:
    """A field as plain text: tags out (block tags become line breaks),
    entities decoded, clozes shown as their text, missed-part marks
    dropped, blank lines squeezed."""
    s = missed.clozes_to_text(missed.strip_marks(field_html or ""))
    s = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", "", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(
        r"(?i)</?(p|div|li|ul|ol|tr|table|h[1-6]|blockquote|details|summary)"
        r"\b[^>]*>",
        "\n",
        s,
    )
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in s.split("\n")]
    out = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def card_text(note) -> list:
    """The card's own fields as (name, plain text): what the AI is
    asked to explain. The heading (the topic) comes first, then the
    rest in field order; image and bookkeeping fields and the source
    text are left out (the source goes separately)."""
    out = []
    for name, value in note.items():
        if name in missed.SKIP_FIELDS or name in _SOURCE_TEXT_FIELDS:
            continue
        text = plain(value)
        if text:
            out.append((name, text))
    out.sort(key=lambda item: item[0] != "Heading")  # stable: the rest keep order
    return out


def source_text(note) -> str:
    """The text the card was made from, if it carries one: the snip's
    source text, or an occlusion card's OCR of its slide."""
    keys = set(note.keys())
    for name in _SOURCE_TEXT_FIELDS:
        if name in keys:
            text = plain(note[name])
            if text:
                return text
    return ""


# ------------------------------------------------------- the explanation


def explain_prompt(note, confusion: str = "") -> str:
    """build_explain_prompt for this note's card and source."""
    return build_explain_prompt(card_text(note), source_text(note), confusion)


def build_explain_prompt(fields, source: str = "", confusion: str = "") -> str:
    """The prompt asking for a plain-English explanation of a card the
    student does not understand. `fields` is card_text(note)."""
    card = "\n".join("%s: %s" % (name, text) for name, text in fields)
    confusion = " ".join((confusion or "").split())
    if confusion:
        asks = (
            "\nWhat the student says they don't get (answer this first "
            "and directly):\n\"%s\"\n" % confusion
        )
    else:
        asks = ""
    if source.strip():
        src = (
            "\nThe source text the card was made from (from OCR of a "
            "slide or the student's notes; may contain small errors). "
            "Use it as context:\n---\n%s\n---\n" % source.strip()[:6000]
        )
    else:
        src = ""
    return (
        "You are a patient tutor helping a UK law student prepare for "
        "the SQE. The student has a flashcard they do not understand, so "
        "they keep getting it wrong - and reading it again has not "
        "helped. Explain it so that it makes sense.\n\n"
        "Write in plain English for someone meeting the idea for the "
        "first time, and explain any technical term you use. Use exactly "
        "these headings, each at the start of its own line, and keep the "
        "whole reply under about 250 words:\n"
        "In plain English: what the card is saying, in one or two short "
        "sentences.\n"
        "Why: the reason or logic behind it, so it is not just words to "
        "memorise.\n"
        "Example: a short worked example - simple numbers or a concrete "
        "everyday scenario - showing it in action. Where the card "
        "contrasts two situations, show both side by side with the same "
        "numbers.\n"
        "Remember it: one short line that makes it stick.\n\n"
        "Stay faithful to the card and do not contradict it. Only if the "
        "card itself looks wrong or misleading, add a final line starting "
        "\"Check:\" saying what to check. Do not cite cases, statutes or "
        "section numbers unless they appear on the card or in the source "
        "text. Plain text only: no tables.\n"
        "%s%s\n"
        "The card:\n---\n%s\n---"
    ) % (asks, src, card)


_THINK_RE = re.compile(r"(?is)<think>.*?</think>")
# a heading opens a line and ends in a colon ("Why:", "**Why:**",
# "**Why**:") or is the whole line ("## Why"); "Why does..." is text
_HEADING_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:\*\*|__)?\s*(%s)\s*(?:\*\*|__)?\s*"
    r"(?::\s*(?:\*\*|__)?|$)" % "|".join(re.escape(h) for h in EXPLAIN_HEADINGS),
    re.I,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


def _inline(text: str) -> str:
    """Escape, then **bold** (the only markdown kept)."""
    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"__(.+?)__", r"<b>\1</b>", out)
    return out


def explanation_html(reply: str) -> str:
    """The model's reply as tidy, safe HTML: its headings in bold, its
    paragraphs and lists kept, any other markdown and HTML neutralised.
    Shown in the window and, on request, kept on the card."""
    text = _THINK_RE.sub("", reply or "").strip()
    text = re.sub(r"^```\w*\s*|\s*```$", "", text)
    blocks = []  # [heading or "", [lines]]
    for raw in text.splitlines():
        line = raw.rstrip()
        m = _HEADING_RE.match(line)
        if m:
            name = next(
                h for h in EXPLAIN_HEADINGS if h.lower() == m.group(1).lower()
            )
            rest = line[m.end():].strip()
            blocks.append([name, [rest] if rest else []])
            continue
        line = re.sub(r"^\s*#+\s*", "", line)
        if not blocks:
            blocks.append(["", []])
        blocks[-1][1].append(line)
    parts = []
    for heading, lines in blocks:
        body = []  # ("p" | "ul", html)
        para: list = []
        items: list = []

        def flush() -> None:
            if para:
                body.append(("p", _inline(" ".join(para))))
                para.clear()
            if items:
                body.append(
                    (
                        "ul",
                        '<ul style="margin:2px 0 4px 0;">%s</ul>'
                        % "".join("<li>%s</li>" % _inline(i) for i in items),
                    )
                )
                items.clear()

        for line in lines:
            if not line.strip():
                flush()
            elif _BULLET_RE.match(line):
                if para:
                    flush()
                items.append(_BULLET_RE.sub("", line).strip())
            else:
                if items:
                    flush()
                para.append(line.strip())
        flush()
        if not heading and not body:
            continue
        # paragraphs on lines of their own; a list needs no break
        # around it (it is a block already)
        out = "<b>%s</b>" % heading if heading else ""
        prev = "p" if heading else ""
        for kind, chunk in body:
            if prev == "p" and kind == "p":
                out += "<br>"
            out += chunk
            prev = kind
        parts.append('<div style="margin:0 0 8px 0;">%s</div>' % out)
    return "\n".join(parts)


def keep_field(note) -> str | None:
    """The field an explanation can be kept in: one shown on the back
    of the card only. None when the note type has none."""
    by_lower = {name.lower(): name for name in note.keys()}
    for name in _KEEP_FIELDS:
        if name.lower() in by_lower:
            return by_lower[name.lower()]
    return None


KEPT_CLASS = "sn-explained"
_KEPT_RE = re.compile(
    r'<details class="%s"[^>]*>.*?</details>' % KEPT_CLASS, re.S | re.I
)


def kept_block(explanation: str) -> str:
    """The explanation as it is kept on a card: folded away under a
    "💡 Explanation" button on the back, so it is there when wanted
    without giving the answer away or crowding it. <details> needs no
    script, so it opens on AnkiDroid and AnkiMobile too."""
    return (
        '<details class="%s"><summary style="cursor:pointer;">'
        "&#128161; Explanation</summary>"
        '<div style="margin-top:6px;">%s</div></details>'
        % (KEPT_CLASS, explanation)
    )


def keep_explanation(col, note, explanation: str) -> str | None:
    """Keep `explanation` (HTML from explanation_html) on the note, in
    keep_field(note); a kept explanation already there is replaced,
    not stacked. One undo step. Returns the field used, or None."""
    name = keep_field(note)
    if name is None or not (explanation or "").strip():
        return None
    block = kept_block(explanation)
    old = note[name] or ""
    if _KEPT_RE.search(old):
        new = _KEPT_RE.sub(lambda _m: block, old, count=1)
    elif old.strip():
        new = old + "<br>" + block
    else:
        new = block
    undo_pos = col.add_custom_undo_entry(UNDO_KEEP)
    note[name] = new
    col.update_note(note)
    try:
        col.merge_undo_entries(undo_pos)
    except Exception:
        pass
    return name


# ------------------------------------------------------- the card to look at

_CLOZE_ORD_RE = re.compile(
    r"\{\{c(\d+)::((?:(?!\{\{c\d+::).)*?)(?:::[^{}]*?)?\}\}", re.S
)


def _cloze_view(text: str, ordinal: int) -> str:
    """Cloze text with the card's own deletion(s) picked out."""
    out = text or ""
    while True:
        new = _CLOZE_ORD_RE.sub(
            lambda m: (
                '<b style="color:#1f5fa8;">%s</b>' % m.group(2)
                if int(m.group(1)) == ordinal
                else m.group(2)
            ),
            out,
        )
        if new == out:
            return out
        out = new


_SMALL = "font-size:9pt;color:#7a705c;"


def view_html(note, card=None, with_source: bool = False) -> str:
    """The card for reading in the window: question, then answer, then
    its notes. Text cards and Basic notes show Front / Back, cloze
    notes their text with this card's gap in blue, anything else each
    of its fields in turn. `with_source` adds the source (the snip and
    its text) when the card has one."""
    keys = list(note.keys())
    fields = dict(note.items())
    parts = []
    if fields.get("Heading", "").strip():
        parts.append(
            '<p style="%sfont-weight:bold;margin:0 0 6px 0;">%s</p>'
            % (_SMALL, missed.strip_marks(fields["Heading"]))
        )
    shown = {"Heading"}
    if "Front" in fields and "Back" in fields:
        parts.append('<div style="font-size:12pt;">%s</div>' % fields["Front"])
        parts.append('<hr style="margin:8px 0;">')
        parts.append('<div style="font-size:12pt;">%s</div>' % fields["Back"])
        shown |= {"Front", "Back"}
    elif "Text" in fields and card is not None and "{{c" in fields["Text"]:
        parts.append(
            '<div style="font-size:12pt;">%s</div>'
            % _cloze_view(fields["Text"], card.ord + 1)
        )
        shown.add("Text")
    for name in keys:
        if name in shown or name in missed.SKIP_FIELDS:
            continue
        if name in _SOURCE_TEXT_FIELDS:
            continue
        value = fields[name]
        if not value.strip():
            continue
        if name in ("Notes", "Back Extra", "Extra", "Comments"):
            parts.append(
                '<div style="%smargin-top:10px;">%s</div>' % (_SMALL, value)
            )
        else:
            parts.append(
                '<p style="%smargin:10px 0 2px 0;">%s</p><div>%s</div>'
                % (_SMALL, html.escape(name), value)
            )
    if "Image" in fields and fields["Image"].strip():
        # an occlusion card: the whole slide, unmasked
        parts.append('<div style="margin-top:8px;">%s</div>' % fields["Image"])
    if with_source:
        src = fields.get("Source", "").strip()
        text = fields.get("Source Text", "").strip()
        if src or text:
            parts.append('<hr style="margin:10px 0;">')
            parts.append(
                '<p style="%sfont-weight:bold;">Source</p>' % _SMALL
            )
            if src:
                parts.append("<div>%s</div>" % src)
            if text:
                parts.append('<div style="%s">%s</div>' % (_SMALL, text))
    return "\n".join(parts)


def has_source(note) -> bool:
    fields = dict(note.items())
    return bool(
        fields.get("Source", "").strip() or fields.get("Source Text", "").strip()
    )
