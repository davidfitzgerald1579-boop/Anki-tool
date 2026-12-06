"""The reviewer side of missed parts, with a stand-in for aqt."""

import importlib
import json
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest
from anki.collection import Collection

from snip_occlusion import missed
from snip_occlusion import notes as notes_mod

BACK = "<p>(1) The claim must be brought <b>within 3 months</b>;</p>"


class _Web:
    def __init__(self):
        self.evals = []
        self.selection = None  # what snMissed.payload() would return

    def eval(self, js):
        self.evals.append(js)

    def evalWithCallback(self, js, cb):
        self.evals.append(js)
        cb(self.selection)


class _Action:
    def __init__(self, label):
        self.label = label
        self.enabled = True
        self.triggered = object()

    def setEnabled(self, on):
        self.enabled = on


class _Menu:
    def __init__(self):
        self.actions = []

    def addSeparator(self):
        pass

    def addAction(self, label):
        self.actions.append(_Action(label))
        return self.actions[-1]


@pytest.fixture
def env(monkeypatch):
    tips = []

    class Reviewer:
        pass

    aqt = types.ModuleType("aqt")
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda msg, **kw: tips.append(msg)
    utils.qconnect = lambda signal, fn: None
    reviewer_mod = types.ModuleType("aqt.reviewer")
    reviewer_mod.Reviewer = Reviewer
    for name, mod in (
        ("aqt", aqt),
        ("aqt.utils", utils),
        ("aqt.reviewer", reviewer_mod),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "snip_occlusion.missed_review", False)

    tmp = tempfile.mkdtemp()
    col = Collection(str(Path(tmp) / "collection.anki2"))
    note = notes_mod.add_text_note(
        col, col.decks.id("SQE"), "JR time limit?", BACK, ""
    )
    card = note.cards()[0]

    reviewer = Reviewer()
    reviewer.card = card
    reviewer.state = "answer"
    reviewer.web = _Web()

    mw = types.SimpleNamespace(
        state="review",
        col=col,
        reviewer=reviewer,
        addonManager=types.SimpleNamespace(getConfig=lambda name: {}),
        update_undo_actions=lambda: None,
    )
    aqt.mw = mw
    mr = importlib.import_module("snip_occlusion.missed_review")
    yield types.SimpleNamespace(
        mr=mr, mw=mw, col=col, card=card, tips=tips, Reviewer=Reviewer
    )
    sys.modules.pop("snip_occlusion.missed_review", None)
    col.close()


def _msg(text, before="", after=""):
    return "snipMissed:" + json.dumps(
        {"text": text, "before": before, "after": after}
    )


def test_a_message_from_the_page_marks_the_card(env):
    handled = env.mr.on_js_message(
        (False, None), _msg("within 3 months"), env.mw.reviewer
    )
    assert handled == (True, None)
    assert missed.count_marks(env.col.get_note(env.card.nid)["Back"]) == 1
    assert "snMissed.applied(1," in env.mw.reviewer.web.evals[-1]
    assert "within 3 months" in env.tips[-1]
    assert "drill card" in env.tips[-1]


def test_other_messages_pass_through(env):
    assert env.mr.on_js_message((False, None), "ans", env.mw.reviewer) == (
        False,
        None,
    )
    other_context = object()
    assert env.mr.on_js_message(
        (False, None), _msg("within"), other_context
    ) == (False, None)
    assert missed.count_marks(env.col.get_note(env.card.nid)["Back"]) == 0


def test_the_shortcut_marks_the_selection(env):
    env.mw.reviewer.web.selection = {
        "text": "within 3 months",
        "before": "brought ",
        "after": ";",
    }
    env.mr.mark_from_selection()
    assert missed.count_marks(env.col.get_note(env.card.nid)["Back"]) == 1


def test_the_shortcut_with_nothing_selected_explains(env):
    env.mr.mark_from_selection()
    assert "Select the words you missed" in env.tips[-1]
    assert missed.count_marks(env.col.get_note(env.card.nid)["Back"]) == 0


def test_nothing_is_marked_on_the_question_side(env):
    env.mw.reviewer.state = "question"
    env.mr.mark_from_selection()
    assert "Show the answer first" in env.tips[-1]
    env.mr.on_js_message((False, None), _msg("within"), env.mw.reviewer)
    assert missed.count_marks(env.col.get_note(env.card.nid)["Back"]) == 0


def test_text_not_found_is_explained(env):
    env.mr.on_js_message((False, None), _msg("six years"), env.mw.reviewer)
    assert "Couldn't find that text" in env.tips[-1]


def test_menu_offers_mark_and_then_clear(env):
    menu = _Menu()
    env.mr.add_menu_items(env.mw.reviewer, menu)
    labels = [a.label for a in menu.actions]
    assert labels[0].startswith("🎯 I missed this bit")
    assert labels[0].endswith("\tH")
    assert menu.actions[0].enabled
    assert not any("Clear" in label for label in labels)

    env.mr.on_js_message((False, None), _msg("within 3 months"), env.mw.reviewer)
    menu = _Menu()
    env.mr.add_menu_items(env.mw.reviewer, menu)
    assert any("Clear" in a.label and "(1)" in a.label for a in menu.actions)

    env.mr.clear_current()
    assert missed.count_marks(env.col.get_note(env.card.nid)["Back"]) == 0
    assert "snMissed.cleared()" in env.mw.reviewer.web.evals[-1]


def test_the_page_script_is_filled_in_and_parses(env):
    env.mr.on_show_answer(env.card)
    js = env.mw.reviewer.web.evals[-1]
    assert '("a", true)' in js
    assert "__SIDE__" not in js and "__BUTTON__" not in js
    assert "translateX(-50%)" in js
    env.mr.on_show_question(env.card)
    assert '("q", true)' in env.mw.reviewer.web.evals[-1]
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: syntax not checked")
    out = subprocess.run(
        [node, "--check"], input=js, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
