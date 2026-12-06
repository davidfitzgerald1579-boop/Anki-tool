"""The 🗑 Delete note button on the review screen, with a stand-in for aqt."""

import importlib
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest
from anki.collection import Collection

from snip_occlusion import notes as notes_mod


class _Web:
    def __init__(self):
        self.evals = []

    def eval(self, js):
        self.evals.append(js)


@pytest.fixture
def env(monkeypatch):
    tips = []
    resets = []
    config = {}

    class Reviewer:
        pass

    aqt = types.ModuleType("aqt")
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda msg, **kw: tips.append(msg)
    reviewer_mod = types.ModuleType("aqt.reviewer")
    reviewer_mod.Reviewer = Reviewer
    for name, mod in (
        ("aqt", aqt),
        ("aqt.utils", utils),
        ("aqt.reviewer", reviewer_mod),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "snip_occlusion.review_delete", False)

    col = Collection(str(Path(tempfile.mkdtemp()) / "collection.anki2"))
    did = col.decks.id("SQE")
    easy = notes_mod.add_text_note(col, did, "Easy?", "Yes", "")
    notes_mod.add_text_note(col, did, "Keep?", "Yes", "")

    reviewer = Reviewer()
    reviewer.card = easy.cards()[0]
    reviewer.state = "question"
    reviewer.web = _Web()
    mw = types.SimpleNamespace(
        state="review",
        col=col,
        reviewer=reviewer,
        addonManager=types.SimpleNamespace(getConfig=lambda name: config),
        reset=lambda: resets.append(1),
    )
    aqt.mw = mw
    rd = importlib.import_module("snip_occlusion.review_delete")
    yield types.SimpleNamespace(
        rd=rd, mw=mw, col=col, easy=easy, tips=tips, resets=resets,
        config=config,
    )
    sys.modules.pop("snip_occlusion.review_delete", None)
    col.close()


def test_the_button_deletes_the_note_being_reviewed(env):
    handled = env.rd.on_js_message((False, None), env.rd.CMD, env.mw.reviewer)
    assert handled == (True, None)
    assert env.col.note_count() == 1
    assert not env.col.find_notes("nid:%d" % env.easy.id)
    assert env.resets == [1]  # the reviewer moves on
    assert "Note deleted" in env.tips[-1] and "Ctrl+Z" in env.tips[-1]


def test_one_undo_brings_the_note_back(env):
    env.rd.delete_current_note()
    env.col.undo()
    assert env.col.note_count() == 2
    assert env.col.get_note(env.easy.id)["Front"] == "Easy?"


def test_only_the_reviewer_can_ask_and_only_while_reviewing(env):
    assert env.rd.on_js_message((False, None), env.rd.CMD, object()) == (
        False,
        None,
    )
    assert env.rd.on_js_message((False, None), "ans", env.mw.reviewer) == (
        False,
        None,
    )
    env.mw.state = "deckBrowser"
    env.rd.delete_current_note()
    assert env.col.note_count() == 2


def test_the_button_script_follows_the_config_and_parses(env):
    env.rd.on_show(env.mw.reviewer.card)
    shown = env.mw.reviewer.web.evals[-1]
    assert shown.rstrip().endswith("})(true);")
    env.config["review_delete_button"] = False
    env.rd.on_show(env.mw.reviewer.card)
    assert env.mw.reviewer.web.evals[-1].rstrip().endswith("})(false);")
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: syntax not checked")
    out = subprocess.run(
        [node, "--check"], input=shown, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
