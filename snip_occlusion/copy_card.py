"""Copy the card being reviewed into another deck, as a fresh card.

Two buttons on the review screen (review_copy.py) each add a copy of
the note being reviewed to a deck of the student's choosing - say
"FLK1 Numbers" - where it starts out as a brand new card. The copy is
a new note of the same note type with the same fields and tags, so it
looks exactly like the original, but it has none of the original's
history: no reviews, no interval, no lapses. What only records how the
original went stays behind too: Anki's "leech" and "marked" tags, the
missed-part highlights and tags that count how often the original was
missed (missed.py), and the tag that lists it among the cards not yet
understood (dontget.py).

No aqt here, so it is tested against a real collection.
"""

from __future__ import annotations

from . import dontget, missed

UNDO_NAME = "Copy Card to Deck"

# Anki's own tags about how the ORIGINAL went (a leech is a card you
# kept failing): a fresh copy starts without them
_HISTORY_TAGS = frozenset({"leech", "marked"})

_SEP = "\x1f"  # how Anki joins a note's fields in the database


def _fold(text: str) -> str:
    return (text or "").strip().casefold()


def leaf(name: str) -> str:
    """The deck's own name, without its parents:
    "SQE1::FLK1::FLK1 Numbers" -> "FLK1 Numbers"."""
    return (name or "").split("::")[-1].strip()


def short_names(names) -> list:
    """Labels for several decks: each deck's own name, with as many of
    its parents in front as it takes to tell it from the others -
    ["SQE1::FLK1::Numbers", "SQE1::FLK2::Numbers"] ->
    ["FLK1::Numbers", "FLK2::Numbers"]. The same deck twice keeps
    its own name."""
    parts = [[p.strip() for p in (n or "").split("::")] for n in names]
    out = []
    for i, mine in enumerate(parts):
        rivals = [
            p for j, p in enumerate(parts)
            if j != i and _fold("::".join(p)) != _fold("::".join(mine))
        ]
        k = 1
        while k < len(mine) and any(
            _fold("::".join(p[-k:])) == _fold("::".join(mine[-k:]))
            for p in rivals
        ):
            k += 1
        out.append("::".join(mine[-k:]))
    return out


def find_deck(col, name: str):
    """(deck id, full name) of the deck `name` refers to, or None.

    `name` is a full deck name ("SQE1::FLK1::FLK1 Numbers") or just
    the deck's own name ("FLK1 Numbers"). An exact match wins (case is
    ignored, as Anki ignores it); otherwise the one deck whose own name
    matches, wherever it sits in the deck tree - so a button keeps
    finding its deck after the deck is moved under another parent. A
    name two decks share finds nothing (the student picks one), and
    filtered decks never match: cards can't be added to them.
    """
    want = _fold(name)
    if not want:
        return None
    decks = list(col.decks.all_names_and_ids(include_filtered=False))
    for deck in decks:
        if _fold(deck.name) == want:
            return deck.id, deck.name
    own = _fold(leaf(name))
    hits = [d for d in decks if _fold(leaf(d.name)) == own]
    if len(hits) == 1:
        return hits[0].id, hits[0].name
    return None


def fresh_fields(fields) -> list:
    """The original's fields, without its missed-part highlights."""
    return [missed.strip_marks(value) for value in fields]


def _tag_key(tag, default: str) -> str:
    return ("_".join((tag or "").split()) or default).casefold()


def fresh_tags(
    tags,
    missed_tag: str = missed.DEFAULT_TAG,
    dont_get_tag: str = dontget.DEFAULT_TAG,
) -> list:
    """The original's tags, less those about how the original went:
    Anki's leech / marked, the missed-part tag with its children
    (missed-part::drill included - a copy is never found and reused as
    the drill card of the original's missed part), and the "don't get
    it" tag (a copy doesn't join the list of cards not yet understood)."""
    drop = (
        _tag_key(missed_tag, missed.DEFAULT_TAG),
        _tag_key(dont_get_tag, dontget.DEFAULT_TAG),
    )
    out = []
    for tag in tags:
        low = tag.casefold()
        if low in _HISTORY_TAGS or any(
            low == d or low.startswith(d + "::") for d in drop
        ):
            continue
        out.append(tag)
    return out


def existing_copies(col, note, deck_id: int) -> list:
    """Ids of the notes in deck `deck_id` (that deck, not its subdecks)
    with the same note type and fields as `note`: copies already made
    there, or `note` itself when it is in that deck. Missed-part
    highlights don't count as a difference, and a card away in a
    filtered deck still counts as being in its home deck."""
    want = _SEP.join(fresh_fields(note.fields))
    rows = col.db.all(
        "select id, flds from notes where mid = ? and id in "
        "(select nid from cards where did = ? or odid = ?)",
        note.mid,
        deck_id,
        deck_id,
    )
    found = []
    for nid, flds in rows:
        if flds == want or (
            missed.MARK_CLASS in flds
            and _SEP.join(fresh_fields(flds.split(_SEP))) == want
        ):
            found.append(nid)
    return found


def copy_note(
    col,
    note,
    deck_id: int,
    missed_tag: str = missed.DEFAULT_TAG,
    dont_get_tag: str = dontget.DEFAULT_TAG,
):
    """Add a fresh copy of `note` to deck `deck_id`; returns the copy.

    The copy gets every card its note type makes from the fields (a
    Cloze note with c1 and c2 gives two cards, as Anki's own Create
    Copy does), all of them new and all in `deck_id` - including any a
    card template's deck override would send elsewhere. The original
    is not touched. One undo step.
    """
    dup = col.new_note(note.note_type())
    dup.fields = fresh_fields(note.fields)
    dup.tags = fresh_tags(note.tags, missed_tag, dont_get_tag)
    undo_pos = col.add_custom_undo_entry(UNDO_NAME)
    try:
        col.add_note(dup, deck_id)
        stray = [c.id for c in dup.cards() if c.did != deck_id]
        if stray:
            col.set_deck(stray, deck_id)
    finally:
        try:
            col.merge_undo_entries(undo_pos)
        except Exception:
            pass  # still undoable, just in more than one step
    return dup
