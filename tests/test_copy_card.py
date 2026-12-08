"""Copying a card into another deck as a fresh card (copy_card.py)."""

import tempfile
from pathlib import Path

import pytest
from anki.collection import Collection

from snip_occlusion import copy_card, dontget, missed
from snip_occlusion import notes as notes_mod
from snip_occlusion.shapes import Shape

FRONT = "Must a party disclose a document no longer in its control?"
BACK = "Yes - list it and say <b>what happened to it</b>."
HOME = "SQE1::FLK1::Dispute Resolution"
NUMBERS = "SQE1::FLK1::FLK1 Numbers"


@pytest.fixture
def col():
    tmp = tempfile.mkdtemp()
    c = Collection(str(Path(tmp) / "collection.anki2"))
    yield c
    c.close()


def _text_note(col, deck=HOME, front=FRONT, back=BACK, **kw):
    return notes_mod.add_text_note(
        col, col.decks.id(deck), front, back, "Notes here", **kw
    )


def _review(col, card, ease=3):
    """Give the card some real history: study it once."""
    col.decks.select(card.did)
    shown = col.sched.getCard()
    assert shown.id == card.id
    col.sched.answerCard(shown, ease)
    card.load()


def _revlog(col, cid):
    return col.db.scalar("select count() from revlog where cid = ?", cid)


# --------------------------------------------------------------- copying


def test_the_copy_is_a_new_card_in_the_chosen_deck(col):
    note = _text_note(col, heading="Disclosure", tags=["SQE", "DR"])
    card = note.cards()[0]
    _review(col, card)
    assert card.reps == 1 and _revlog(col, card.id) == 1
    numbers = col.decks.id(NUMBERS)

    dup = copy_card.copy_note(col, note, numbers)

    assert dup.id != note.id
    assert dup.mid == note.mid
    assert dup.fields == note.fields  # the same card, word for word
    assert dup["Heading"] == "Disclosure"
    assert sorted(dup.tags) == ["DR", "SQE"]
    (new_card,) = dup.cards()
    assert new_card.did == numbers
    # none of the original's history
    assert (new_card.type, new_card.queue) == (0, 0)  # new
    assert (new_card.reps, new_card.lapses, new_card.ivl) == (0, 0, 0)
    assert _revlog(col, new_card.id) == 0
    # and the original is left exactly as it was
    card.load()
    assert card.did == col.decks.id(HOME)
    assert card.reps == 1 and _revlog(col, card.id) == 1
    assert col.get_note(note.id).fields == note.fields


def test_one_undo_takes_the_copy_away(col):
    note = _text_note(col)
    before = col.note_count()
    copy_card.copy_note(col, note, col.decks.id(NUMBERS))
    assert col.note_count() == before + 1
    assert col.undo_status().undo == copy_card.UNDO_NAME
    col.undo()
    assert col.note_count() == before
    assert col.get_note(note.id)["Front"] == FRONT


def test_history_tags_and_missed_part_highlights_stay_behind(col):
    note = _text_note(col, tags=["SQE", "leech", "Marked"])
    card = note.cards()[0]
    missed.record_miss(col, card, {"text": "what happened to it"})
    note = col.get_note(note.id)
    assert missed.count_marks(note["Back"]) == 1
    assert note.has_tag("missed-part")

    dup = copy_card.copy_note(col, note, col.decks.id(NUMBERS))

    assert dup["Back"] == BACK  # the text is all there, unhighlighted
    assert dup.tags == ["SQE"]
    # the original keeps its highlight and tags
    note = col.get_note(note.id)
    assert missed.count_marks(note["Back"]) == 1
    assert note.has_tag("missed-part") and note.has_tag("leech")


def test_a_copied_drill_card_is_not_mistaken_for_the_original_drill(col):
    note = _text_note(col)
    card = note.cards()[0]
    missed.record_miss(col, card, {"text": "what happened to it"})
    (drill_id,) = col.find_notes('"tag:missed-part::drill"')
    drill = col.get_note(drill_id)

    dup = copy_card.copy_note(col, drill, col.decks.id(NUMBERS))

    assert dup["Front"] == drill["Front"]
    assert not any(t.startswith("missed-part") for t in dup.tags)
    # missing the same bit again still finds (and brings back) the
    # original drill, not the copy
    assert col.find_notes('"tag:missed-part::drill"') == [drill_id]
    card.load()
    again = missed.record_miss(col, card, {"text": "what happened to it"})
    assert again.drill == "queued"
    assert col.find_notes('"tag:missed-part::drill"') == [drill_id]


def test_a_custom_missed_part_tag_stays_behind_too(col):
    note = _text_note(col, tags=["weak", "weak::drill", "weakness"])
    dup = copy_card.copy_note(
        col, note, col.decks.id(NUMBERS), missed_tag="weak"
    )
    assert dup.tags == ["weakness"]


def test_a_copy_does_not_join_the_list_of_cards_you_dont_get(col):
    # one cloze card set aside puts its note on the list, while the
    # note's other card is still reviewed - and can be copied
    note = col.new_note(col.models.by_name("Cloze"))
    note["Text"] = (
        "Small claims up to {{c1::£10,000}}; fast track up to "
        "{{c2::£25,000}}"
    )
    note.tags = ["DR"]
    col.add_note(note, col.decks.id(HOME))
    first = min(note.cards(), key=lambda c: c.ord)
    dontget.set_aside(col, first)
    note = col.get_note(note.id)
    assert note.has_tag(dontget.DEFAULT_TAG)

    dup = copy_card.copy_note(col, note, col.decks.id(NUMBERS))

    assert dup.tags == ["DR"]
    assert dontget.waiting(col) == [note.id]  # the original alone
    assert all(c.queue == 0 for c in dup.cards())  # new, none suspended


def test_a_custom_dont_get_it_tag_stays_behind_too(col):
    note = _text_note(col, tags=["Huh", "huh::later", "huhu"])
    dup = copy_card.copy_note(
        col, note, col.decks.id(NUMBERS), dont_get_tag="huh"
    )
    assert dup.tags == ["huhu"]


def test_every_card_of_the_note_is_copied(col):
    note = col.new_note(col.models.by_name("Cloze"))
    note["Text"] = (
        "Small claims up to {{c1::£10,000}}; fast track up to "
        "{{c2::£25,000}}"
    )
    col.add_note(note, col.decks.id(HOME))
    numbers = col.decks.id(NUMBERS)

    dup = copy_card.copy_note(col, note, numbers)

    assert sorted(c.ord for c in dup.cards()) == [0, 1]
    assert {c.did for c in dup.cards()} == {numbers}
    assert all(c.type == 0 for c in dup.cards())


def test_a_template_deck_override_does_not_send_the_copy_elsewhere(col):
    nt = col.models.by_name("Basic")
    nt["tmpls"][0]["did"] = col.decks.id("Somewhere else")
    col.models.update_dict(nt)
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"], note["Back"] = "Fast track limit?", "£25,000"
    col.add_note(note, col.decks.id(HOME))
    numbers = col.decks.id(NUMBERS)

    dup = copy_card.copy_note(col, note, numbers)

    assert [c.did for c in dup.cards()] == [numbers]
    col.undo()  # still one step
    assert col.find_notes("nid:%d" % dup.id) == []


def _occlusion_notes(col, deck):
    shapes = [
        Shape(id="a", kind="rect", x=10, y=10, w=40, h=20, group="1"),
        Shape(id="b", kind="rect", x=10, y=50, w=40, h=20, group="2"),
    ]
    added = notes_mod.add_occlusion_notes(
        col, col.decks.id(deck), "slide.png", shapes, 200, 100,
        "hag1", "", "", "", "#FFEBA2", "#FF7E7E",
    )
    assert added == 2
    notes = [col.get_note(n) for n in col.find_notes("")]
    return shapes, sorted(notes, key=lambda n: n["Occlusion ID"])


def test_an_occlusion_copy_stays_in_step_with_layout_edits(col):
    # the copy keeps its Occlusion ID, so editing the slide's boxes
    # with ✂ updates it along with the originals, and adds nothing
    shapes, (first, second) = _occlusion_notes(col, HOME)
    dup = copy_card.copy_note(col, first, col.decks.id(NUMBERS))
    assert dup["Occlusion ID"] == first["Occlusion ID"]

    updated, added, removed = notes_mod.update_occlusion_notes(
        col, first, col.decks.id(HOME), shapes, 200, 100, "hog1",
        "Header", "", "", "#FFEBA2", "#FF7E7E",
    )

    assert (updated, added, removed) == (3, 0, 0)
    dup = col.get_note(dup.id)
    assert dup["Mode"] == "hog1" and dup["Header"] == "Header"
    assert [c.did for c in dup.cards()] == [col.decks.id(NUMBERS)]


# -------------------------------------------------------- earlier copies


def test_existing_copies_finds_the_copy_in_that_deck_only(col):
    note = _text_note(col)
    numbers = col.decks.id(NUMBERS)
    assert copy_card.existing_copies(col, note, numbers) == []
    dup = copy_card.copy_note(col, note, numbers)
    assert copy_card.existing_copies(col, note, numbers) == [dup.id]
    assert copy_card.existing_copies(col, note, col.decks.id("Other")) == []
    # the original is in its own deck, so it counts there
    assert copy_card.existing_copies(col, note, col.decks.id(HOME)) == [
        note.id
    ]


def test_existing_copies_ignores_highlights_and_different_cards(col):
    note = _text_note(col)
    _text_note(col, deck=NUMBERS, back="Something else entirely")
    numbers = col.decks.id(NUMBERS)
    dup = copy_card.copy_note(col, note, numbers)
    # a missed part marked on the original (or the copy) since
    missed.record_miss(col, note.cards()[0], {"text": "what happened"})
    note = col.get_note(note.id)
    assert copy_card.existing_copies(col, note, numbers) == [dup.id]
    missed.record_miss(col, dup.cards()[0], {"text": "list it"})
    assert copy_card.existing_copies(col, note, numbers) == [dup.id]


def test_existing_copies_counts_a_card_away_in_a_filtered_deck(col):
    note = _text_note(col)
    numbers = col.decks.id(NUMBERS)
    dup = copy_card.copy_note(col, note, numbers)
    fid = col.decks.new_filtered("Cram")
    deck = col.decks.get(fid)
    deck["terms"] = [['"deck:%s"' % NUMBERS, 100, 0]]
    col.decks.save(deck)
    col.sched.rebuild_filtered_deck(fid)
    assert dup.cards()[0].did == fid
    assert copy_card.existing_copies(col, note, numbers) == [dup.id]


# ------------------------------------------------------------ the decks


def test_find_deck_by_full_name_or_its_own_name(col):
    numbers = col.decks.id(NUMBERS)
    col.decks.id("SQE1::FLK2::FLK2 Numbers")
    assert copy_card.find_deck(col, NUMBERS) == (numbers, NUMBERS)
    assert copy_card.find_deck(col, "FLK1 Numbers") == (numbers, NUMBERS)
    assert copy_card.find_deck(col, "flk1 numbers") == (numbers, NUMBERS)
    assert copy_card.find_deck(col, "  FLK1 Numbers ") == (numbers, NUMBERS)


def test_find_deck_follows_a_moved_deck(col):
    numbers = col.decks.id(NUMBERS)
    deck = col.decks.get(numbers)
    deck["name"] = "SQE1::Numbers drills::FLK1 Numbers"
    col.decks.save(deck)
    # the button saved the old full name; the deck's own name still finds it
    assert copy_card.find_deck(col, NUMBERS) == (
        numbers,
        "SQE1::Numbers drills::FLK1 Numbers",
    )


def test_find_deck_needs_one_unfiltered_match(col):
    assert copy_card.find_deck(col, "FLK1 Numbers") is None
    assert copy_card.find_deck(col, "") is None
    assert copy_card.find_deck(col, None) is None
    col.decks.id("SQE1::FLK1::Numbers")
    col.decks.id("SQE1::FLK2::Numbers")
    assert copy_card.find_deck(col, "Numbers") is None  # which one?
    assert copy_card.find_deck(col, "SQE1::FLK2::Numbers")[1] == (
        "SQE1::FLK2::Numbers"
    )
    col.decks.new_filtered("Cram")
    assert copy_card.find_deck(col, "Cram") is None


def test_leaf():
    assert copy_card.leaf(NUMBERS) == "FLK1 Numbers"
    assert copy_card.leaf("Default") == "Default"
    assert copy_card.leaf("") == ""


def test_short_names_add_parents_only_to_tell_decks_apart():
    assert copy_card.short_names([NUMBERS, "SQE1::FLK2::FLK2 Numbers"]) == [
        "FLK1 Numbers",
        "FLK2 Numbers",
    ]
    assert copy_card.short_names(
        ["SQE1::FLK1::Numbers", "SQE1::FLK2::Numbers"]
    ) == ["FLK1::Numbers", "FLK2::Numbers"]
    assert copy_card.short_names(["A::X::Numbers", "B::X::Numbers"]) == [
        "A::X::Numbers",
        "B::X::Numbers",
    ]
    # the same deck twice (or once by its own name) reads the same
    assert copy_card.short_names([NUMBERS, NUMBERS]) == ["FLK1 Numbers"] * 2
    assert copy_card.short_names(["Numbers", "SQE1::Numbers"]) == [
        "Numbers",
        "SQE1::Numbers",
    ]
    assert copy_card.short_names(["", "Default"]) == ["", "Default"]
