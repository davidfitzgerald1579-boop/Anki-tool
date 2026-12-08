"""The "Cards I don't get yet" window, on a real collection, with a
stand-in for aqt (no `aqt.qt`, so the Qt shim falls back to PyQt6)."""

import gc
import importlib
import sys
import tempfile
import types
from concurrent.futures import Future
from pathlib import Path

import pytest
from anki.collection import Collection
from PyQt6 import sip
from PyQt6.QtTest import QTest

from snip_occlusion import dontget, qgen
from snip_occlusion import notes as notes_mod

REPLY = (
    "In plain English: this year's losses must be used up first.\n"
    "Why: they are part of this year's net gain.\n"
    "Example: gains £10,000, losses £8,000 - net £2,000.\n"
    "Remember it: this year's losses all in; old ones only as needed."
)


class _TaskMan:
    """Runs the work at once and hands the result over, like Anki's
    taskman does once the background thread finishes - or holds on to
    it, when a test wants to look at the window while it waits."""

    def __init__(self):
        self.hold = False
        self.held = []

    def run_in_background(self, work, done):
        fut = Future()
        try:
            fut.set_result(work())
        except Exception as exc:
            fut.set_exception(exc)
        if self.hold:
            self.held.append((fut, done))
        else:
            done(fut)

    def release(self):
        while self.held:
            fut, done = self.held.pop(0)
            done(fut)


@pytest.fixture
def env(qapp, monkeypatch):
    col = Collection(str(Path(tempfile.mkdtemp()) / "collection.anki2"))
    did = col.decks.id("SQE::BLP")
    first = notes_mod.add_text_note(
        col, did, "How do capital losses interact with the AEA?",
        "<b>Same-year losses</b> are set against that year's gains in full.",
        "", heading="CGT: Losses",
    )
    second = notes_mod.add_text_note(col, did, "Rates of CGT?", "18% / 24%", "")
    for note in (first, second):
        dontget.set_aside(col, note.cards()[0])
    col.db.execute("update notes set mod = mod - 600 where id = ?", first.id)

    resets = []
    opened = []
    mw = types.SimpleNamespace(
        col=col,
        addonManager=types.SimpleNamespace(getConfig=lambda name: {}),
        taskman=_TaskMan(),
        reset=lambda: resets.append(1),
        update_undo_actions=lambda: None,
    )
    aqt = types.ModuleType("aqt")
    aqt.mw = mw
    aqt.dialogs = types.SimpleNamespace(
        open=lambda name, *a, **kw: opened.append((name, kw.get("search")))
    )
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    monkeypatch.setitem(sys.modules, "aqt.utils", utils)
    monkeypatch.delitem(sys.modules, "snip_occlusion.dontget_window", False)
    dw = importlib.import_module("snip_occlusion.dontget_window")

    prompts = []

    def complete(prompt, config, reply_cards=4):
        prompts.append(prompt)
        return REPLY

    monkeypatch.setattr(qgen, "complete", complete)
    notices = []
    monkeypatch.setattr(dw, "notify", lambda msg, **kw: notices.append(msg))
    dw.open_window()
    win = getattr(mw, dw.WINDOW_KEY)
    yield types.SimpleNamespace(
        dw=dw, win=win, mw=mw, col=col, first=first, second=second,
        prompts=prompts, notices=notices, resets=resets, opened=opened,
    )
    # let Qt delete the window now, while the application is up and
    # the collection still open, rather than leaving it to Python's
    # garbage collector at some later test (a top-level QDialog freed
    # from a dead test frame can crash Qt)
    delattr(mw, dw.WINDOW_KEY)
    if not sip.isdeleted(win):
        win.hide()
        win.deleteLater()
    del win
    QTest.qWait(20)
    gc.collect()
    QTest.qWait(20)
    sys.modules.pop("snip_occlusion.dontget_window", None)
    col.close()


def _shown(win):
    return win.card_view.toPlainText()


def test_it_opens_on_the_card_waiting_longest(env):
    win = env.win
    assert win.pages.currentIndex() == 0
    assert "How do capital losses interact with the AEA?" in _shown(win)
    assert "CGT: Losses" in _shown(win)
    assert win.position.text() == "1 of 2"
    assert "SQE::BLP" in win.meta.text()
    assert "out of your reviews" in win.meta.text()
    assert not win.keep_btn.isEnabled()  # nothing to keep yet
    assert not win.source_box.isVisibleTo(win)  # the card has no source


def test_next_and_previous_go_round_the_list(env):
    win = env.win
    win.next_btn.click()
    assert "Rates of CGT?" in _shown(win)
    assert win.position.text() == "2 of 2"
    win.next_btn.click()
    assert "capital losses" in _shown(win)
    win.prev_btn.click()
    assert "Rates of CGT?" in _shown(win)


def test_explain_asks_about_what_was_typed_and_shows_the_answer(env):
    win = env.win
    win.confusion.setText("what does wasted mean?")
    win.explain_btn.click()
    assert '"what does wasted mean?"' in env.prompts[-1]
    assert "Front: How do capital losses interact" in env.prompts[-1]
    text = win.explanation.toPlainText()
    assert "In plain English" in text and "net £2,000" in text
    assert win.keep_btn.isEnabled()
    assert win.explain_btn.text() == "✨ Explain it again"


def test_enter_in_the_box_explains_too(env):
    env.win.confusion.setText("why the difference?")
    env.win.confusion.returnPressed.emit()
    assert '"why the difference?"' in env.prompts[-1]


def test_the_button_waits_while_the_ai_thinks(env):
    win = env.win
    env.mw.taskman.hold = True
    win.explain_btn.click()
    assert not win.explain_btn.isEnabled()
    assert "Asking the AI" in win.status.text()
    win.explain_btn.click()  # a second click while waiting does nothing
    assert len(env.prompts) == 1
    env.mw.taskman.release()
    assert win.explain_btn.isEnabled()
    assert "Asking" not in win.status.text()
    assert "net £2,000" in win.explanation.toPlainText()


def test_an_explanation_arriving_after_moving_on_waits_for_its_card(env):
    win = env.win
    env.mw.taskman.hold = True
    win.explain_btn.click()
    win.next_btn.click()  # look at the other card meanwhile
    env.mw.taskman.release()
    assert "net £2,000" not in win.explanation.toPlainText()
    win.prev_btn.click()
    assert "net £2,000" in win.explanation.toPlainText()


def test_a_failure_is_explained_in_the_window(env, monkeypatch):
    def fail(prompt, config, reply_cards=4):
        raise qgen.QGenError("Claude needs an API key.")

    monkeypatch.setattr(qgen, "complete", fail)
    env.win.explain_btn.click()
    assert "Couldn't explain it: Claude needs an API key." in (
        env.win.status.text()
    )
    assert env.win.explain_btn.isEnabled()
    assert not env.win.keep_btn.isEnabled()


def test_keep_puts_the_explanation_on_the_back_of_the_card(env):
    win = env.win
    win.explain_btn.click()
    win.keep_btn.click()
    notes = env.col.get_note(env.first.id)["Notes"]
    assert 'class="sn-explained"' in notes and "net £2,000" in notes
    assert "Kept on the back of the card" in env.notices[-1]
    assert env.resets == []  # nothing on screen needs redrawing
    assert "Explanation" in _shown(win)  # the card view shows it now


def test_got_it_puts_the_card_back_and_moves_on(env):
    win = env.win
    win.got_btn.click()
    card = env.col.get_card(env.first.cards()[0].id)
    assert card.queue == 0  # a new card again, first in the new cards
    assert dontget.waiting(env.col) == [env.second.id]
    assert env.resets == [1]
    assert "Back into your reviews" in env.notices[-1]
    assert "Rates of CGT?" in _shown(win)
    assert win.position.text() == "1 of 1"
    win.got_btn.click()
    assert win.pages.currentIndex() == 1  # 🎉 nothing set aside
    assert dontget.count(env.col) == 0


def test_edit_opens_the_card_in_the_browser(env):
    env.win.edit_btn.click()
    assert env.opened == [("Browser", ("nid:%d" % env.first.id,))]


def test_coming_back_to_the_window_shows_the_list_as_it_is_now(env):
    win = env.win
    win.confusion.setText("half-typed question")
    win.confusion.textEdited.emit("half-typed question")
    note = env.col.get_note(env.first.id)
    note["Back"] = "Rewritten in my own words"
    env.col.update_note(note)
    dontget.got_it(env.col, env.second.id)  # resolved elsewhere
    win.reload()
    assert "Rewritten in my own words" in _shown(win)
    assert win.position.text() == "1 of 1"
    assert win.confusion.text() == "half-typed question"


def test_the_source_is_shown_on_request(env):
    note = env.col.get_note(env.first.id)
    note["Source Text"] = "<div>Losses are deducted from gains first.</div>"
    env.col.update_note(note)
    win = env.win
    win.reload()
    assert win.source_box.isVisibleTo(win)
    assert "deducted from gains first" not in _shown(win)
    win.source_box.setChecked(True)
    assert "deducted from gains first" in _shown(win)


def test_opening_again_brings_the_same_window_forward(env):
    env.win.show()
    env.dw.open_window()
    assert getattr(env.mw, env.dw.WINDOW_KEY) is env.win


def test_wide_images_are_fitted(env, tmp_path):
    from snip_occlusion.qtshim import QImage, Qt

    big = QImage(1600, 900, QImage.Format.Format_RGB32)
    big.fill(Qt.GlobalColor.white)
    big.save(str(tmp_path / "slide.png"))
    small = QImage(200, 100, QImage.Format.Format_RGB32)
    small.fill(Qt.GlobalColor.white)
    small.save(str(tmp_path / "icon.png"))
    out = env.dw.fit_images(
        '<img src="slide.png"> <img src="icon.png"> '
        '<img width="50" src="slide.png">',
        str(tmp_path),
        600,
    )
    assert out == (
        '<img width="600" src="slide.png"> <img src="icon.png"> '
        '<img width="50" src="slide.png">'
    )
