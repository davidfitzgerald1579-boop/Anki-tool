"""Missed parts: marking the bit of an answer you got wrong."""

import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pytest
from anki.collection import Collection

from snip_occlusion import missed
from snip_occlusion import notes as notes_mod

FRONT = "What are the time limits &amp; standing rules for judicial review?"
BACK = (
    '<p style="margin-top:0px;">(1) The claim must be brought '
    '<span style=" font-weight:700;">promptly and within 3 months</span> '
    "of the decision;</p>\n"
    '<p style="margin-top:0px;">(2) the claimant needs a '
    "<i>sufficient interest</i> &amp; standing.</p>"
)
FIELDS = [("Front", FRONT), ("Back", BACK), ("Notes", "")]


class _Balance(HTMLParser):
    """Fails on a closing tag that does not match the open one."""

    VOID = {"br", "hr", "img", "input", "meta", "link"}

    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack[-1] == tag, (tag, self.stack)
        self.stack.pop()


def balanced(html_text):
    p = _Balance()
    p.feed(html_text)
    p.close()
    return not p.stack


def visible(html_text):
    """The field's text as it reads (whitespace collapsed)."""
    chars, _ = missed._scan(html_text)
    return missed._flat(chars)[0].strip()


# ------------------------------------------------------------- finding


def test_find_locates_words_across_a_bold_boundary():
    hit = missed.find(FIELDS, "brought promptly", "must be ", " and within")
    assert hit.field == "Back"
    assert hit.text == "brought promptly"


def test_find_uses_the_surrounding_words_to_pick_the_occurrence():
    # "standing" is in the question and in the answer
    in_answer = missed.find(FIELDS, "standing", "interest & ", ".")
    in_question = missed.find(FIELDS, "standing", "limits & ", " rules")
    assert in_answer.field == "Back"
    assert in_question.field == "Front"


def test_find_without_context_prefers_the_answer_field():
    assert missed.find(FIELDS, "standing").field == "Back"


def test_find_across_paragraphs_ignores_how_lines_break():
    hit = missed.find(FIELDS, "decision;\n\n(2) the claimant")
    assert hit.field == "Back"
    assert hit.text == "decision; (2) the claimant"


def test_find_reads_entities_and_non_breaking_spaces():
    fields = [("Back", "costs&nbsp;of &pound;5,000 &amp; interest")]
    hit = missed.find(fields, "of £5,000 & interest")
    assert hit.text == "of £5,000 & interest"


def test_find_ignores_the_trailing_space_of_a_double_clicked_word():
    hit = missed.find(FIELDS, "sufficient ", "needs a ", "interest &")
    assert hit.text == "sufficient"


def test_find_falls_back_to_ignoring_case():
    hit = missed.find(FIELDS, "WITHIN 3 MONTHS")
    assert hit.text == "within 3 months"


def test_find_returns_none_for_text_not_on_the_card():
    assert missed.find(FIELDS, "six years") is None
    assert missed.find(FIELDS, "   ") is None


def test_find_never_looks_in_the_source_fields():
    fields = FIELDS + [("Source Text", "the claimant needs a lawyer")]
    assert missed.find(fields, "needs a lawyer") is None


def test_find_reads_through_cloze_markers():
    fields = [("Text", "Limit: {{c1::3 months::time}} from the decision")]
    hit = missed.find(fields, "3 months from")
    assert hit.text == "3 months from"


# ------------------------------------------------------------- marking


def test_mark_wraps_each_run_so_the_html_stays_nested():
    hit = missed.find(FIELDS, "brought promptly")
    new, count = missed.add_mark(BACK, hit.start, hit.end)
    assert count == 1
    assert balanced(new)
    assert visible(new) == visible(BACK)
    assert missed.count_marks(new) == 2  # one outside the bold, one inside
    assert 'data-misses="1"' in new


def test_mark_across_paragraphs_leaves_layout_whitespace_alone():
    hit = missed.find(FIELDS, "decision;\n\n(2) the claimant")
    new, _ = missed.add_mark(BACK, hit.start, hit.end)
    assert balanced(new)
    assert "</p>\n<p" in new  # the newline between paragraphs not wrapped


def test_marking_the_same_bit_again_counts_up():
    hit = missed.find(FIELDS, "within 3 months")
    once, c1 = missed.add_mark(BACK, hit.start, hit.end)
    hit = missed.find([("Back", once)], "within 3 months")
    twice, c2 = missed.add_mark(once, hit.start, hit.end)
    hit = missed.find([("Back", twice)], "within 3 months")
    thrice, c3 = missed.add_mark(twice, hit.start, hit.end)
    assert (c1, c2, c3) == (1, 2, 3)
    assert missed.count_marks(thrice) == 1  # bumped, never wrapped twice
    assert 'data-misses="3"' in thrice
    assert missed.mark_style(3) in thrice
    assert missed.mark_style(1) != missed.mark_style(2) != missed.mark_style(3)


def test_marking_over_an_earlier_mark_takes_the_higher_count():
    hit = missed.find(FIELDS, "3 months")
    once, _ = missed.add_mark(BACK, hit.start, hit.end)
    hit = missed.find([("Back", once)], "within 3 months")
    new, count = missed.add_mark(once, hit.start, hit.end)
    assert count == 2
    assert balanced(new)
    assert 'data-misses="1"' not in new


def test_strip_marks_restores_the_field_and_keeps_other_marks():
    hit = missed.find(FIELDS, "brought promptly")
    marked, _ = missed.add_mark(BACK, hit.start, hit.end)
    assert missed.strip_marks(marked) == BACK
    other = "<mark>keep me</mark> and " + marked
    assert missed.strip_marks(other) == "<mark>keep me</mark> and " + BACK


def test_gap_replaces_just_the_missed_words():
    hit = missed.find(FIELDS, "within 3 months")
    gapped = missed.gap(BACK, hit.start, hit.end)
    assert balanced(gapped)
    assert "within 3 months" not in gapped
    assert "promptly and " in gapped
    assert missed.GAP_HTML in gapped


def test_clozes_to_text():
    assert (
        missed.clozes_to_text("{{c1::a {{c2::b::hint}} c}} and {{c3::d}}")
        == "a b c and d"
    )


def test_drill_fields_gap_the_answer_under_the_question():
    hit = missed.find(FIELDS, "within 3 months")
    f = missed.drill_fields(FIELDS, hit, "42:abc")
    assert 'data-ref="42:abc"' in f["front"]
    assert FRONT in f["front"]
    assert missed.GAP_HTML in f["front"]
    assert "within 3 months" not in f["front"]
    assert "within 3 months" in f["back"]
    assert balanced(f["front"])


def test_drill_fields_leave_out_earlier_highlights_and_clozes():
    hit = missed.find(FIELDS, "standing")
    marked, _ = missed.add_mark(BACK, hit.start, hit.end)
    fields = [("Front", FRONT), ("Back", marked)]
    hit = missed.find(fields, "within 3 months")
    f = missed.drill_fields(fields, hit, "1:x")
    assert "sn-missed" not in f["front"]
    cloze = [("Text", "JR within {{c1::3 months}} of the {{c2::decision}}")]
    hit = missed.find(cloze, "decision")
    f = missed.drill_fields(cloze, hit, "1:y")
    assert "{{" not in f["front"]
    assert "JR within 3 months of the" in f["front"]


def test_drill_ref_ignores_case_and_spacing():
    assert missed.drill_ref(7, "Within  3 months") == missed.drill_ref(
        7, "within 3 months "
    )
    assert missed.drill_ref(7, "a") != missed.drill_ref(8, "a")


# ------------------------------------------- against a real collection


@pytest.fixture
def col():
    tmp = tempfile.mkdtemp()
    c = Collection(str(Path(tmp) / "collection.anki2"))
    yield c
    c.close()


def _text_card(col, deck="SQE::Public Law", front=FRONT, back=BACK, **kw):
    did = col.decks.id(deck)
    note = notes_mod.add_text_note(col, did, front, back, "", **kw)
    return note.cards()[0]


def _payload(text, before="", after=""):
    return {"text": text, "before": before, "after": after}


def _new_order(col):
    """Card ids of the new cards, in the order they would come up."""
    return [
        cid
        for cid, _due in col.db.all(
            "select id, due from cards where type = 0 order by due, id"
        )
    ]


def test_record_miss_highlights_tags_and_adds_a_drill_card(col):
    others = [_text_card(col, front="Q%d" % i, back="A%d" % i) for i in range(3)]
    card = _text_card(
        col, heading="Public law — JR", tags=["SQE", "JR"]
    )
    result = missed.record_miss(
        col, card, _payload("within 3 months", "promptly and ", " of the")
    )
    assert result.status == "ok"
    assert (result.text, result.count, result.drill) == (
        "within 3 months",
        1,
        "added",
    )
    note = col.get_note(card.nid)
    assert missed.count_marks(note["Back"]) == 1
    assert note.has_tag("missed-part")

    drill_ids = col.find_notes('"tag:missed-part::drill"')
    assert len(drill_ids) == 1
    drill = col.get_note(drill_ids[0])
    assert drill.has_tag("SQE") and drill.has_tag("JR")
    assert not drill.has_tag("missed-part")  # only the ::drill child
    assert "within 3 months" in drill["Back"]
    assert missed.GAP_HTML in drill["Front"]
    assert drill["Heading"] == "Public law — JR"
    drill_card = drill.cards()[0]
    assert drill_card.did == card.did
    # first in the new cards, ahead of everything added before it
    assert _new_order(col)[0] == drill_card.id
    assert {c.id for c in others} < set(_new_order(col))


def test_missing_the_same_bit_again_reuses_its_drill(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"))
    card.load()
    again = missed.record_miss(col, card, _payload("within 3 months"))
    assert again.count == 2
    assert again.drill == "queued"  # still new, so it comes up anyway
    assert len(col.find_notes('"tag:missed-part::drill"')) == 1
    assert 'data-misses="2"' in col.get_note(card.nid)["Back"]


def test_a_learned_drill_comes_back_due_today(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"))
    drill = col.get_note(col.find_notes('"tag:missed-part::drill"')[0])
    dcard = drill.cards()[0]
    col.sched.set_due_date([dcard.id], "30")  # learned, a month out
    card.load()
    result = missed.record_miss(col, card, _payload("within 3 months"))
    assert result.drill == "due"
    dcard.load()
    assert dcard.due <= col.sched.today


def test_a_second_bit_gets_its_own_drill(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"))
    card.load()
    missed.record_miss(col, card, _payload("sufficient interest"))
    assert len(col.find_notes('"tag:missed-part::drill"')) == 2


def test_marking_on_a_drill_card_does_nothing(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"))
    drill = col.get_note(col.find_notes('"tag:missed-part::drill"')[0])
    before = drill["Back"]
    result = missed.record_miss(
        col, drill.cards()[0], _payload("within 3 months")
    )
    assert result.status == "is_drill"
    assert col.get_note(drill.id)["Back"] == before


def test_text_not_on_the_card_changes_nothing(col):
    card = _text_card(col)
    result = missed.record_miss(col, card, _payload("six years"))
    assert result.status == "not_found"
    note = col.get_note(card.nid)
    assert note["Back"] == BACK and not note.tags
    assert not col.find_notes('"tag:missed-part::drill"')


def test_one_undo_takes_the_whole_mark_back(col):
    card = _text_card(col)
    n_before = col.note_count()
    missed.record_miss(col, card, _payload("within 3 months"))
    assert col.note_count() == n_before + 1
    assert col.undo_status().undo == missed.UNDO_NAME
    col.undo()
    note = col.get_note(card.nid)
    assert note["Back"] == BACK
    assert not note.has_tag("missed-part")
    assert col.note_count() == n_before


def test_drill_cards_can_be_switched_off(col):
    card = _text_card(col)
    result = missed.record_miss(
        col, card, _payload("within 3 months"), make_drill=False
    )
    assert result.status == "ok" and result.drill == ""
    assert not col.find_notes('"tag:missed-part::drill"')
    assert missed.count_marks(col.get_note(card.nid)["Back"]) == 1


def test_a_custom_tag(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"), tag="weak")
    assert col.get_note(card.nid).has_tag("weak")
    assert len(col.find_notes('"tag:weak::drill"')) == 1


def test_works_on_a_stock_basic_note(col):
    nt = col.models.by_name("Basic")
    note = col.new_note(nt)
    note["Front"] = "Limitation period for contract claims?"
    note["Back"] = "<b>Six years</b> from the breach"
    col.add_note(note, col.decks.id("Default"))
    result = missed.record_miss(col, note.cards()[0], _payload("from the breach"))
    assert result.status == "ok" and result.drill == "added"
    drill = col.get_note(col.find_notes('"tag:missed-part::drill"')[0])
    assert "Limitation period for contract claims?" in drill["Front"]
    assert "<b>Six years</b>" in drill["Front"]


def test_works_on_a_cloze_note(col):
    nt = col.models.by_name("Cloze")
    note = col.new_note(nt)
    note["Text"] = "JR must be brought {{c1::within 3 months}} of the decision"
    col.add_note(note, col.decks.id("Default"))
    result = missed.record_miss(col, note.cards()[0], _payload("3 months"))
    assert result.status == "ok"
    assert "{{c1::within <mark" in col.get_note(note.id)["Text"]
    drill = col.get_note(col.find_notes('"tag:missed-part::drill"')[0])
    assert "{{" not in drill["Front"]
    assert "JR must be brought within" in drill["Front"]


def test_clear_marks_removes_highlights_but_keeps_drills(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"))
    card.load()
    missed.record_miss(col, card, _payload("standing", "interest & ", "."))
    note = col.get_note(card.nid)
    assert missed.clear_marks(col, note) == 2
    note = col.get_note(card.nid)
    assert note["Back"] == BACK
    assert not note.has_tag("missed-part")
    assert len(col.find_notes('"tag:missed-part::drill"')) == 2


def test_a_bit_missed_in_the_heading_is_not_given_away(col):
    card = _text_card(col, heading="Judicial review — time limits")
    missed.record_miss(col, card, _payload("time limits", "review — ", ""))
    drill = col.get_note(col.find_notes('"tag:missed-part::drill"')[0])
    assert "time limits" not in drill["Heading"]


def test_drills_do_not_inherit_leech_or_marked(col):
    card = _text_card(col, tags=["SQE", "leech", "marked"])
    missed.record_miss(col, card, _payload("within 3 months"))
    drill = col.get_note(col.find_notes('"tag:missed-part::drill"')[0])
    assert drill.has_tag("SQE")
    assert not drill.has_tag("leech") and not drill.has_tag("marked")


def test_a_tag_with_spaces_is_made_valid(col):
    card = _text_card(col)
    missed.record_miss(col, card, _payload("within 3 months"), tag="weak spot")
    assert col.get_note(card.nid).has_tag("weak_spot")
