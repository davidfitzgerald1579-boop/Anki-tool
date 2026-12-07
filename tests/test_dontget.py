"""Cards you don't get: setting a card aside and making sense of it."""

import tempfile
from pathlib import Path

import pytest
from anki.collection import Collection

from snip_occlusion import dontget
from snip_occlusion import notes as notes_mod

HEADING = "Business Law and Practice - Capital gains tax: Losses"
FRONT = "How do capital losses interact with the annual exempt amount?"
BACK = (
    "<b>Same-year losses</b> must be set against that year's gains in "
    "full, even if the annual exempt amount is wasted.<br>"
    "<b>Brought-forward losses</b> are used only to bring gains down to "
    "the annual exempt amount."
)

REPLY = """<think>The student is confused about wasting.</think>
**In plain English:** You get a tax-free allowance each year.

Why: Same-year losses are part of working out this year's gain.
**Example**:
- Year 1: gains £10,000, losses £8,000 - net £2,000.
- Year 2: gains £10,000, brought-forward loss £8,000 - use only £7,000.
## Remember it
This year's losses: all in. Old losses: only what you need.
Why does it matter? Because <script>alert(1)</script> is never run.
"""


@pytest.fixture
def col():
    c = Collection(str(Path(tempfile.mkdtemp()) / "collection.anki2"))
    yield c
    c.close()


def _text_card(col, front=FRONT, back=BACK, notes="", heading=HEADING):
    note = notes_mod.add_text_note(
        col, col.decks.id("SQE::BLP"), front, back, notes, heading=heading
    )
    return note, note.cards()[0]


def _review_card(col, card, due_in_days=10):
    """Turn a new card into a review card due in `due_in_days`."""
    col.sched.set_due_date([card.id], str(due_in_days))
    card.load()
    assert card.type == 2
    return card


# ------------------------------------------------------- set aside / back


def test_set_aside_tags_the_note_and_takes_the_card_out(col):
    note, card = _text_card(col)
    assert dontget.set_aside(col, card) == 1
    card.load()
    assert card.queue == -1  # suspended: out of the reviews
    assert col.get_note(note.id).has_tag(dontget.DEFAULT_TAG)
    assert dontget.waiting(col) == [note.id]


def test_one_undo_puts_it_all_back(col):
    note, card = _text_card(col)
    dontget.set_aside(col, card)
    assert col.undo_status().undo == dontget.UNDO_SET_ASIDE
    col.undo()
    card.load()
    assert card.queue == 0
    assert not col.get_note(note.id).has_tag(dontget.DEFAULT_TAG)
    assert dontget.count(col) == 0


def test_without_suspending_it_only_goes_on_the_list(col):
    note, card = _text_card(col)
    assert dontget.set_aside(col, card, suspend=False) == 1
    card.load()
    assert card.queue == 0
    assert dontget.waiting(col) == [note.id]


def test_a_tag_with_spaces_is_made_one_tag(col):
    note, card = _text_card(col)
    dontget.set_aside(col, card, tag="don't get")
    assert col.get_note(note.id).tags == ["don't_get"]
    assert dontget.waiting(col, "don't get") == [note.id]


def test_setting_aside_twice_keeps_one_entry(col):
    note, card = _text_card(col)
    dontget.set_aside(col, card)
    card.load()
    assert dontget.set_aside(col, card) == 1


def test_the_list_runs_longest_waiting_first(col):
    first, c1 = _text_card(col, front="First?")
    second, c2 = _text_card(col, front="Second?")
    dontget.set_aside(col, c2)
    dontget.set_aside(col, c1)
    # the second card was set aside a day earlier
    col.db.execute(
        "update notes set mod = mod - 86400 where id = ?", second.id
    )
    assert dontget.waiting(col) == [second.id, first.id]


def test_card_for_is_the_card_set_aside(col):
    model = col.models.by_name("Cloze")
    note = col.new_note(model)
    note["Text"] = "{{c1::Same-year}} losses vs {{c2::brought-forward}} losses"
    col.add_note(note, col.decks.id("SQE"))
    cards = sorted(note.cards(), key=lambda c: c.ord)
    dontget.set_aside(col, cards[1])
    assert dontget.card_for(col, note.id).id == cards[1].id


def test_got_it_brings_a_review_card_back_due_today(col):
    note, card = _text_card(col)
    card = _review_card(col, card, due_in_days=10)
    dontget.set_aside(col, card)
    assert dontget.got_it(col, note.id) == "due"
    card.load()
    assert card.queue == 2
    assert card.due == col.sched.today
    assert not col.get_note(note.id).has_tag(dontget.DEFAULT_TAG)
    assert dontget.count(col) == 0


def test_got_it_puts_a_new_card_first_in_the_new_cards(col):
    _text_card(col, front="Already queued?")
    note, card = _text_card(col)
    dontget.set_aside(col, card)
    assert dontget.got_it(col, note.id) == "new"
    card.load()
    others = [
        col.get_card(cid)
        for cid in col.find_cards("is:new")
        if cid != card.id
    ]
    assert card.queue == 0
    assert all(card.due <= other.due for other in others)


def test_got_it_is_one_undo_step(col):
    note, card = _text_card(col)
    dontget.set_aside(col, card)
    dontget.got_it(col, note.id)
    assert col.undo_status().undo == dontget.UNDO_GOT_IT
    col.undo()
    card.load()
    assert card.queue == -1
    assert dontget.waiting(col) == [note.id]


def test_got_it_when_it_stayed_in_the_reviews_only_takes_the_tag(col):
    note, card = _text_card(col)
    dontget.set_aside(col, card, suspend=False)
    assert dontget.got_it(col, note.id) == ""
    assert dontget.count(col) == 0


# ------------------------------------------------------- what the AI sees


def test_plain_text_of_a_field():
    field = (
        "<p>A <b>bold</b> &amp; {{c1::cloze::hint}} with a "
        '<mark class="sn-missed" data-misses="1">missed bit</mark></p>'
        "<script>x()</script><div>next&nbsp;line</div>"
    )
    # paragraphs stay apart by one blank line, never more
    assert dontget.plain(field) == (
        "A bold & cloze with a missed bit\n\nnext line"
    )
    assert dontget.plain("<div>a</div><div></div><div></div><div>b</div>") == (
        "a\n\nb"
    )


def test_the_prompt_holds_the_card_the_confusion_and_the_source(col):
    note, _card = _text_card(col, notes="TCGA 1992 s 2")
    note["Source Text"] = "<div>Losses are set off against gains.</div>"
    col.update_note(note)
    prompt = dontget.explain_prompt(note, "  what does  wasted mean? ")
    card = prompt.split("The card:\n---\n", 1)[1]
    lines = card.splitlines()
    assert lines[0] == "Heading: " + HEADING  # the topic first
    assert lines[1] == "Front: " + FRONT
    assert "Back: Same-year losses must be set against" in card
    assert "Notes: TCGA 1992 s 2" in card
    assert '"what does wasted mean?"' in prompt
    assert "Losses are set off against gains." in prompt
    assert "Source Text" not in card  # sent as the source, not the card
    for heading in ("In plain English:", "Why:", "Example:", "Remember it:"):
        assert heading in prompt


def test_the_prompt_leaves_out_what_was_not_typed(col):
    note, _card = _text_card(col)
    prompt = dontget.explain_prompt(note)
    assert "What the student says" not in prompt
    assert "source text the card was made from" not in prompt


def test_an_occlusion_card_sends_its_slide_text_not_its_masks(col):
    nt = notes_mod.ensure_note_type(col, "#FFEBA2", "#FF7E7E")
    note = col.new_note(nt)
    note["Occlusion ID"] = "abc-1"
    note["Image"] = '<img src="slide.png">'
    note["Header"] = "CGT"
    note["Masks"] = '{"shapes": []}'
    note["Target"] = "1"
    note["Mode"] = "hag1"
    note["Search Text"] = "Annual exempt amount £3,000"
    col.add_note(note, col.decks.id("SQE"))
    assert dontget.card_text(note) == [("Header", "CGT")]
    assert dontget.source_text(note) == "Annual exempt amount £3,000"
    assert dontget.keep_field(note) is None  # Header/Footer show on the front


# ------------------------------------------------------- the explanation


def test_the_reply_becomes_tidy_safe_html():
    out = dontget.explanation_html(REPLY)
    assert "<think>" not in out and "confused about wasting" not in out
    assert "<b>In plain English</b><br>You get a tax-free allowance" in out
    assert "<b>Why</b><br>Same-year losses" in out
    assert "<b>Example</b><ul" in out  # a list needs no break before it
    assert "<li>Year 1: gains £10,000, losses £8,000 - net £2,000.</li>" in out
    assert "<b>Remember it</b><br>This year's losses" in out
    # "Why does it matter?" is a sentence, not a heading
    assert out.count("<b>Why</b>") == 1
    assert "Why does it matter?" in out
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "**" not in out and "##" not in out


def test_text_before_any_heading_is_kept():
    out = dontget.explanation_html("Think of it as a bucket.\n\nWhy: because.")
    assert out.startswith('<div style="margin:0 0 8px 0;">Think of it')
    assert "<b>Why</b><br>because." in out


def test_keep_field_prefers_a_back_only_field(col):
    note, _card = _text_card(col)
    assert dontget.keep_field(note) == "Notes"
    cloze = col.new_note(col.models.by_name("Cloze"))
    assert dontget.keep_field(cloze) == "Back Extra"
    basic = col.new_note(col.models.by_name("Basic"))
    assert dontget.keep_field(basic) == "Back"


def test_keeping_an_explanation_replaces_the_last_one(col):
    note, _card = _text_card(col, notes="My own note")
    assert dontget.keep_explanation(col, note, "<b>First</b>") == "Notes"
    assert dontget.keep_explanation(col, note, "<b>Second</b>") == "Notes"
    kept = col.get_note(note.id)["Notes"]
    assert kept.startswith("My own note<br>")
    assert kept.count('class="sn-explained"') == 1
    assert "Second" in kept and "First" not in kept
    assert "<summary" in kept and "Explanation" in kept
    assert col.undo_status().undo == dontget.UNDO_KEEP
    col.undo()
    assert "First" in col.get_note(note.id)["Notes"]


def test_nothing_is_kept_without_a_field_or_an_explanation(col):
    note, _card = _text_card(col)
    assert dontget.keep_explanation(col, note, "   ") is None
    assert col.get_note(note.id)["Notes"] == ""


# ------------------------------------------------------- the card to look at


def test_the_view_shows_question_answer_and_notes(col):
    note, card = _text_card(col, notes="See the HMRC manual")
    out = dontget.view_html(note, card)
    assert out.index(HEADING) < out.index(FRONT) < out.index("Same-year")
    assert "See the HMRC manual" in out
    assert not dontget.has_source(note)


def test_the_view_picks_out_a_cloze_cards_own_gap(col):
    note = col.new_note(col.models.by_name("Cloze"))
    note["Text"] = "{{c1::Same-year}} losses vs {{c2::brought-forward::when?}} losses"
    col.add_note(note, col.decks.id("SQE"))
    second = sorted(note.cards(), key=lambda c: c.ord)[1]
    out = dontget.view_html(note, second)
    assert '<b style="color:#1f5fa8;">brought-forward</b>' in out
    assert "Same-year losses" in out and "{{" not in out


def test_the_view_adds_the_source_on_request(col):
    note, card = _text_card(col)
    note["Source"] = '<img src="slide.png">'
    note["Source Text"] = "<div>The slide text</div>"
    col.update_note(note)
    assert dontget.has_source(note)
    assert "slide.png" not in dontget.view_html(note, card)
    shown = dontget.view_html(note, card, with_source=True)
    assert "slide.png" in shown and "The slide text" in shown
