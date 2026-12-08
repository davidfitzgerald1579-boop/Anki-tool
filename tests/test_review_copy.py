"""The two ➕ Add to <deck> buttons on the review screen, with a
stand-in for aqt."""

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

from snip_occlusion import notes as notes_mod

HOME = "SQE1::FLK1::Dispute Resolution"
FLK1 = "SQE1::FLK1::FLK1 Numbers"
FLK2 = "SQE1::FLK2::FLK2 Numbers"


class _Web:
    def __init__(self):
        self.evals = []

    def eval(self, js):
        self.evals.append(js)


class _Action:
    def __init__(self, label):
        self.label = label
        self.triggered = []  # what qconnect hooked up

    def trigger(self):
        for fn in self.triggered:
            fn(False)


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
    asked = []
    answers = []  # what askUser answers, in turn (default: yes)
    chooser = types.SimpleNamespace(calls=[], pick=None)
    user_config = {}

    class Reviewer:
        pass

    class StudyDeck:
        """Picks chooser.pick at once, as if the student chose it."""

        def __init__(self, mw, **kw):
            chooser.calls.append(kw)
            self.name = chooser.pick
            if self.name is not None:
                kw["callback"](self)

    def ask_user(text, **kw):
        asked.append(text)
        return answers.pop(0) if answers else True

    aqt = types.ModuleType("aqt")
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda msg, **kw: tips.append(msg)
    utils.askUser = ask_user
    utils.qconnect = lambda signal, fn: signal.append(fn)
    reviewer_mod = types.ModuleType("aqt.reviewer")
    reviewer_mod.Reviewer = Reviewer
    studydeck_mod = types.ModuleType("aqt.studydeck")
    studydeck_mod.StudyDeck = StudyDeck
    for name, mod in (
        ("aqt", aqt),
        ("aqt.utils", utils),
        ("aqt.reviewer", reviewer_mod),
        ("aqt.studydeck", studydeck_mod),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "snip_occlusion.review_copy", False)

    col = Collection(str(Path(tempfile.mkdtemp()) / "collection.anki2"))
    flk1 = col.decks.id(FLK1)
    flk2 = col.decks.id(FLK2)
    note = notes_mod.add_text_note(
        col, col.decks.id(HOME), "Time to file a defence?", "28 days", ""
    )

    reviewer = Reviewer()
    reviewer.card = note.cards()[0]
    reviewer.state = "answer"
    reviewer.web = _Web()
    writes = []

    def write_config(name, conf):
        writes.append(dict(conf))
        user_config.clear()
        user_config.update(conf)

    mw = types.SimpleNamespace(
        state="review",
        col=col,
        reviewer=reviewer,
        addonManager=types.SimpleNamespace(
            getConfig=lambda name: dict(user_config),
            writeConfig=write_config,
        ),
        update_undo_actions=lambda: None,
    )
    aqt.mw = mw
    rc = importlib.import_module("snip_occlusion.review_copy")
    yield types.SimpleNamespace(
        rc=rc, mw=mw, col=col, note=note, flk1=flk1, flk2=flk2, tips=tips,
        asked=asked, answers=answers, chooser=chooser, config=user_config,
        writes=writes, Reviewer=Reviewer,
    )
    sys.modules.pop("snip_occlusion.review_copy", None)
    col.close()


def _send(env, message):
    return env.rc.on_js_message((False, None), message, env.mw.reviewer)


def _notes_in(env, deck_id):
    return list(env.col.find_notes("did:%d" % deck_id))


def _page_state(js):
    """The settings the page script was filled in with."""
    tail = js.rstrip()
    assert tail.endswith(");")
    start = tail.rindex("})(") + 3
    return json.loads(tail[start:-2])


# --------------------------------------------------------------- buttons


def test_each_button_copies_the_card_to_its_deck(env):
    assert _send(env, "snipCopy:go:0") == (True, None)
    (copy1,) = _notes_in(env, env.flk1)
    assert env.col.get_note(copy1)["Back"] == "28 days"
    assert "FLK1 Numbers" in env.tips[-1] and "Ctrl+Z" in env.tips[-1]
    assert "snCopy.flash(0," in env.mw.reviewer.web.evals[-1]

    assert _send(env, "snipCopy:go:1") == (True, None)
    assert len(_notes_in(env, env.flk2)) == 1
    assert "FLK2 Numbers" in env.tips[-1]
    # the original stays where it was
    assert env.mw.reviewer.card.did == env.col.decks.id(HOME)
    assert env.asked == []  # nothing to ask the first time


def test_the_configured_dont_get_it_tag_stays_behind(env):
    # a card kept in the reviews while on the "don't get it" list
    # (dont_get_suspend off), under a tag of the student's own
    env.config["dont_get_tag"] = "Confused about"
    note = env.col.get_note(env.note.id)
    note.tags = ["Confused_about", "Disclosure"]
    env.col.update_note(note)

    _send(env, "snipCopy:go:0")

    (copy1,) = _notes_in(env, env.flk1)
    assert env.col.get_note(copy1).tags == ["Disclosure"]


def test_a_second_copy_to_the_same_deck_is_asked_about(env):
    _send(env, "snipCopy:go:0")
    env.answers.append(False)
    _send(env, "snipCopy:go:0")
    assert "already has a copy of this card" in env.asked[-1]
    assert len(_notes_in(env, env.flk1)) == 1
    env.answers.append(True)
    _send(env, "snipCopy:go:0")
    assert len(_notes_in(env, env.flk1)) == 2


def test_a_card_already_in_that_deck_is_asked_about(env):
    note = notes_mod.add_text_note(env.col, env.flk1, "Q", "A", "")
    env.mw.reviewer.card = note.cards()[0]
    env.answers.append(False)
    _send(env, "snipCopy:go:0")
    assert "This card is already in" in env.asked[-1]
    assert _notes_in(env, env.flk1) == [note.id]


def test_a_button_whose_deck_is_missing_asks_for_one_and_keeps_it(env):
    env.config["review_copy_deck_1"] = "No such deck"
    env.chooser.pick = "SQE1::Other"
    other = env.col.decks.id("SQE1::Other")
    _send(env, "snipCopy:go:0")
    assert env.chooser.calls[-1]["current"] is None
    assert env.config["review_copy_deck_1"] == "SQE1::Other"
    assert len(_notes_in(env, other)) == 1  # and the card is copied there
    # the button now reads its new deck
    redraws = [js for js in env.mw.reviewer.web.evals if "snCopy = {" in js]
    state = _page_state(redraws[-1])
    assert state["buttons"][0]["text"] == "➕ Add to Other"


def test_the_arrow_changes_a_buttons_deck_without_copying(env):
    env.chooser.pick = FLK1
    assert _send(env, "snipCopy:pick:1") == (True, None)
    # the chooser opens on the deck the button adds to now
    assert env.chooser.calls[-1]["current"] == FLK2
    assert env.config["review_copy_deck_2"] == FLK1
    assert env.config.get("review_copy_deck_1") is None  # untouched
    assert _notes_in(env, env.flk1) == []
    assert "second ➕ button now adds to <b>FLK1 Numbers</b>" in env.tips[-1]
    _send(env, "snipCopy:go:1")
    assert len(_notes_in(env, env.flk1)) == 1


def test_cancelling_the_chooser_changes_nothing(env):
    env.chooser.pick = None
    _send(env, "snipCopy:pick:0")
    env.config["review_copy_deck_1"] = "No such deck"
    _send(env, "snipCopy:go:0")
    assert len(env.chooser.calls) == 2
    assert env.writes == []
    assert env.col.note_count() == 1


def test_the_saved_deck_survives_a_restart(env):
    env.chooser.pick = "SQE1::Other"
    env.col.decks.id("SQE1::Other")
    _send(env, "snipCopy:pick:0")
    # a fresh import reads the same saved config
    sys.modules.pop("snip_occlusion.review_copy", None)
    rc = importlib.import_module("snip_occlusion.review_copy")
    rc.on_show()
    state = _page_state(env.mw.reviewer.web.evals[-1])
    assert state["buttons"][0]["text"] == "➕ Add to Other"
    assert state["buttons"][1]["text"] == "➕ Add to FLK2 Numbers"


def test_only_the_reviewer_can_ask_and_only_while_reviewing(env):
    assert env.rc.on_js_message(
        (False, None), "snipCopy:go:0", object()
    ) == (False, None)
    assert _send(env, "snipDeleteNote") == (False, None)
    assert _send(env, "snipCopy:go:7") == (True, None)
    assert _send(env, "snipCopy:go:x") == (True, None)
    assert _send(env, "snipCopy:what:0") == (True, None)
    env.mw.state = "deckBrowser"
    _send(env, "snipCopy:go:0")
    assert env.col.note_count() == 1


# ------------------------------------------------------------- the page


def test_the_buttons_script_follows_the_config_and_parses(env):
    env.rc.on_show(env.mw.reviewer.card)
    js = env.mw.reviewer.web.evals[-1]
    state = _page_state(js)
    assert state["show"] is True
    one, two = state["buttons"]
    assert one["text"] == "➕ Add to FLK1 Numbers" and one["ok"] is True
    assert FLK1 in one["title"]
    assert two["text"] == "➕ Add to FLK2 Numbers"
    assert "top:8px;left:12px" in js  # the top left corner

    env.config["review_copy_deck_2"] = "No such deck"
    env.rc.on_show(env.mw.reviewer.card)
    two = _page_state(env.mw.reviewer.web.evals[-1])["buttons"][1]
    assert two["ok"] is False and "No such deck" in two["text"]

    env.config["review_copy_buttons"] = False
    env.rc.on_show(env.mw.reviewer.card)
    assert _page_state(env.mw.reviewer.web.evals[-1]) == {
        "show": False,
        "buttons": [],
    }
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: syntax not checked")
    out = subprocess.run(
        [node, "--check"], input=js, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr


def test_the_buttons_work_in_a_real_page(env):
    """Run the script against a minimal DOM: two pills, each sending
    its own messages, and the flash coming back to the button text."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    env.rc.on_show(env.mw.reviewer.card)
    script = env.mw.reviewer.web.evals[-1]
    harness = r"""
    var sent = [], timers = [];
    function El(tag) {
      this.tagName = tag; this.children = []; this.style = {};
      this.attrs = {}; this.handlers = {}; this.parentNode = null;
      this.textContent = ""; this.title = ""; this.className = "";
    }
    El.prototype.setAttribute = function (k, v) { this.attrs[k] = v; };
    El.prototype.appendChild = function (c) {
      c.parentNode = this; this.children.push(c); return c;
    };
    El.prototype.removeChild = function (c) {
      this.children.splice(this.children.indexOf(c), 1);
    };
    El.prototype.addEventListener = function (t, f) { this.handlers[t] = f; };
    El.prototype.matches = function () { return false; };
    Object.defineProperty(El.prototype, "firstChild", {
      get: function () { return this.children[0] || null; }
    });
    var body = new El("body");
    var document = {
      body: body,
      createElement: function (t) { return new El(t); },
      getElementById: function (id) {
        return body.children.filter(function (c) { return c.id === id; })[0]
          || null;
      }
    };
    var window = {};
    function pycmd(m) { sent.push(m); }
    function setTimeout(f) { timers.push(f); return timers.length; }
    function clearTimeout() {}
    """ + script + script + r"""
    var box = document.getElementById("sn-copy");
    var ev = {preventDefault: function () {}, stopPropagation: function () {}};
    var out = {boxes: body.children.length, pills: box.children.length};
    box.children[0].children[0].handlers.click(ev);
    box.children[0].children[1].handlers.click(ev);
    box.children[1].children[0].handlers.click(ev);
    out.sent = sent;
    window.snCopy.flash(1, "done");
    out.flashed = box.children[1].children[0].textContent;
    timers.forEach(function (f) { f(); });
    out.after = box.children[1].children[0].textContent;
    out.labels = box.children.map(function (p) {
      return p.children[0].textContent;
    });
    console.log(JSON.stringify(out));
    """
    res = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["boxes"] == 1 and out["pills"] == 2  # redrawn, not doubled
    assert out["sent"] == [
        "snipCopy:go:0",
        "snipCopy:pick:0",
        "snipCopy:go:1",
    ]
    assert out["flashed"] == "done"
    assert out["after"] == "➕ Add to FLK2 Numbers"
    assert out["labels"] == ["➕ Add to FLK1 Numbers", "➕ Add to FLK2 Numbers"]


# -------------------------------------------------------------- the menu


def test_the_menu_offers_both_decks_and_any_other(env):
    env.config["review_copy_deck_2"] = "R&D"
    menu = _Menu()
    env.rc.add_menu_items(env.mw.reviewer, menu)
    labels = [a.label for a in menu.actions]
    assert labels == [
        "➕ Add a copy to FLK1 Numbers",
        "➕ Add a copy to R&&D…",  # no deck yet; & shown as itself
        "➕ Add a copy to another deck…",
    ]
    menu.actions[0].trigger()
    assert len(_notes_in(env, env.flk1)) == 1


def test_two_decks_with_the_same_name_are_told_apart(env):
    one = env.col.decks.id("SQE1::FLK1::Numbers")
    env.col.decks.id("SQE1::FLK2::Numbers")
    env.config["review_copy_deck_1"] = "SQE1::FLK1::Numbers"
    env.config["review_copy_deck_2"] = "SQE1::FLK2::Numbers"
    env.rc.on_show(env.mw.reviewer.card)
    texts = [
        b["text"] for b in _page_state(env.mw.reviewer.web.evals[-1])["buttons"]
    ]
    assert texts == ["➕ Add to FLK1::Numbers", "➕ Add to FLK2::Numbers"]
    menu = _Menu()
    env.rc.add_menu_items(env.mw.reviewer, menu)
    assert menu.actions[0].label == "➕ Add a copy to FLK1::Numbers"
    _send(env, "snipCopy:go:0")
    assert len(_notes_in(env, one)) == 1
    assert "<b>FLK1::Numbers</b>" in env.tips[-1]
    assert "FLK1::Numbers" in env.mw.reviewer.web.evals[-1]  # the flash


def test_another_deck_is_a_one_off(env):
    misc = env.col.decks.id("SQE1::Misc")
    env.chooser.pick = "SQE1::Misc"
    menu = _Menu()
    env.rc.add_menu_items(env.mw.reviewer, menu)
    menu.actions[-1].trigger()
    assert len(_notes_in(env, misc)) == 1
    assert env.writes == []  # the buttons keep their decks
    assert "Misc" in env.tips[-1]
    # offered first next time
    menu.actions[-1].trigger()
    assert env.chooser.calls[-1]["current"] == "SQE1::Misc"
    assert "already has a copy" in env.asked[-1]
