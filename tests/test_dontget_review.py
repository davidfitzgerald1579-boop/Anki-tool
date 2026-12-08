"""Cards you don't get, in the reviewer and on the main screens, with a
stand-in for aqt."""

import importlib
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest
from anki.collection import Collection

from snip_occlusion import dontget
from snip_occlusion import notes as notes_mod


class _Web:
    def __init__(self):
        self.evals = []

    def eval(self, js):
        self.evals.append(js)


class _Action:
    def __init__(self, label):
        self.label = label
        self.triggered = object()


class _Menu:
    def __init__(self):
        self.actions = []

    def addAction(self, label):
        self.actions.append(_Action(label))
        return self.actions[-1]


class _Content:
    def __init__(self):
        self.tree = "<tr><th>Deck</th></tr>"
        self.table = "<table></table>"


@pytest.fixture
def env(monkeypatch):
    tips = []
    asked = []
    answers = []  # what askUser says, in turn (default: No)
    resets = []
    config = {}

    class Reviewer:
        pass

    aqt = types.ModuleType("aqt")
    utils = types.ModuleType("aqt.utils")
    utils.tooltip = lambda msg, **kw: tips.append(msg)
    utils.qconnect = lambda signal, fn: None

    def ask_user(text, **kw):
        asked.append(text)
        return answers.pop(0) if answers else False

    utils.askUser = ask_user
    reviewer_mod = types.ModuleType("aqt.reviewer")
    reviewer_mod.Reviewer = Reviewer
    for name, mod in (
        ("aqt", aqt),
        ("aqt.utils", utils),
        ("aqt.reviewer", reviewer_mod),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "snip_occlusion.dontget_review", False)

    col = Collection(str(Path(tempfile.mkdtemp()) / "collection.anki2"))
    did = col.decks.id("SQE")
    lost = notes_mod.add_text_note(col, did, "Losses and the AEA?", "…", "")
    other = notes_mod.add_text_note(col, did, "Rates of CGT?", "18% / 24%", "")

    reviewer = Reviewer()
    reviewer.card = lost.cards()[0]
    reviewer.state = "question"
    reviewer.web = _Web()
    mw = types.SimpleNamespace(
        state="review",
        col=col,
        reviewer=reviewer,
        addonManager=types.SimpleNamespace(getConfig=lambda name: config),
        reset=lambda: resets.append(1),
        update_undo_actions=lambda: None,
    )
    aqt.mw = mw
    dr = importlib.import_module("snip_occlusion.dontget_review")
    opened = []
    monkeypatch.setattr(dr, "open_window", lambda: opened.append(1))
    later = []
    monkeypatch.setattr(dr, "_later", lambda ms, fn: later.append(fn))
    yield types.SimpleNamespace(
        dr=dr, mw=mw, col=col, lost=lost, other=other, tips=tips,
        asked=asked, answers=answers, resets=resets, config=config,
        opened=opened, later=later, Reviewer=Reviewer,
    )
    sys.modules.pop("snip_occlusion.dontget_review", None)
    col.close()


def _end_session(env, to="overview"):
    """Leave the reviewer and run whatever was put off until the next
    screen had drawn."""
    env.mw.state = to
    env.dr.on_state_change(to, "review")
    while env.later:
        env.later.pop(0)()


# ------------------------------------------------------- during review


def test_the_button_sets_the_card_aside_and_moves_on(env):
    handled = env.dr.on_js_message(
        (False, None), env.dr.CMD_ASIDE, env.mw.reviewer
    )
    assert handled == (True, None)
    card = env.col.get_card(env.lost.cards()[0].id)
    assert card.queue == -1
    assert dontget.waiting(env.col) == [env.lost.id]
    assert env.resets == [1]  # the reviewer moves on
    assert "Set aside" in env.tips[-1] and "1 waiting" in env.tips[-1]
    assert "Ctrl+Z" in env.tips[-1]


def test_kept_in_the_reviews_when_suspending_is_off(env):
    env.config["dont_get_suspend"] = False
    env.dr.set_aside_current()
    assert env.col.get_card(env.lost.cards()[0].id).queue == 0
    assert dontget.waiting(env.col) == [env.lost.id]
    assert env.resets == []  # the card stays on screen
    assert "stays in your reviews" in env.tips[-1]


def test_the_configured_tag_is_used(env):
    env.config["dont_get_tag"] = "sqe::confused"
    env.dr.set_aside_current()
    assert env.col.get_note(env.lost.id).tags == ["sqe::confused"]


def test_only_the_reviewer_can_set_aside_and_only_while_reviewing(env):
    assert env.dr.on_js_message(
        (False, None), env.dr.CMD_ASIDE, object()
    ) == (False, None)
    assert env.dr.on_js_message((False, None), "ans", env.mw.reviewer) == (
        False,
        None,
    )
    env.mw.state = "deckBrowser"
    env.dr.set_aside_current()
    assert dontget.count(env.col) == 0


def test_the_link_on_the_main_screens_opens_the_window(env):
    assert env.dr.on_js_message((False, None), env.dr.CMD_OPEN, object()) == (
        True,
        None,
    )
    assert env.opened == [1]


def test_the_menu_entry_shows_the_key(env):
    menu = _Menu()
    env.dr.add_menu_items(env.mw.reviewer, menu)
    assert menu.actions[0].label == (
        "🤔 I don't get this card — set it aside\t?"
    )
    env.config["dont_get_shortcut"] = ""
    menu = _Menu()
    env.dr.add_menu_items(env.mw.reviewer, menu)
    assert menu.actions[0].label.endswith("set it aside")


def test_the_button_script_follows_the_config_and_parses(env):
    env.dr.on_show(env.mw.reviewer.card)
    shown = env.mw.reviewer.web.evals[-1]
    assert shown.rstrip().endswith("})(true);")
    assert "sn-delete-note" in shown  # it lines up beside 🗑 Delete note
    env.config["dont_get_button"] = False
    env.dr.on_show(env.mw.reviewer.card)
    assert env.mw.reviewer.web.evals[-1].rstrip().endswith("})(false);")
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: syntax not checked")
    out = subprocess.run(
        [node, "--check"], input=shown, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr


# ------------------------------------------------------- coming back


def test_the_end_of_the_session_offers_what_was_set_aside(env):
    env.dr.set_aside_current()
    env.answers.append(True)
    _end_session(env)
    assert len(env.asked) == 1
    assert "You set aside 1 card you don't get." in env.asked[0]
    assert "Make sense of it now?" in env.asked[0]
    assert env.opened == [1]


def test_later_leaves_a_pointer_to_the_list(env):
    env.dr.set_aside_current()
    _end_session(env, to="deckBrowser")
    assert env.opened == []
    assert "Cards I Don't Get Yet" in env.tips[-1]


def test_old_ones_are_offered_once_a_day_new_ones_each_time(env):
    env.dr.set_aside_current()
    _end_session(env)
    assert len(env.asked) == 1
    # back to reviewing, nothing new set aside: not asked again today
    _end_session(env)
    assert len(env.asked) == 1
    # a new day: asked about the ones still waiting
    env.dr._asked_on = "2000-01-01"
    _end_session(env)
    assert len(env.asked) == 2
    assert "1 card you don't get yet is waiting" in env.asked[-1]
    # another one set aside: asked again, the same day
    env.mw.state = "review"
    env.mw.reviewer.card = env.other.cards()[0]
    env.dr.set_aside_current()
    _end_session(env)
    assert len(env.asked) == 3
    assert "You set aside 1 card you don't get (2 waiting in all)." in (
        env.asked[-1]
    )
    assert "Make sense of them now?" in env.asked[-1]


def test_nothing_is_asked_when_nothing_waits(env):
    env.dr.set_aside_current()
    dontget.got_it(env.col, env.lost.id)  # made sense of it meanwhile
    _end_session(env)
    assert env.asked == []


def test_only_leaving_the_reviewer_asks(env):
    env.dr.set_aside_current()
    env.dr.on_state_change("review", "overview")
    env.dr.on_state_change("deckBrowser", "overview")
    assert env.later == [] and env.asked == []


def test_no_reminders_when_switched_off(env):
    env.config["dont_get_reminders"] = False
    env.dr.set_aside_current()
    _end_session(env)
    assert env.asked == []
    content = _Content()
    env.dr.on_deck_browser_content(None, content)
    assert content.tree == _Content().tree


def test_the_decks_screen_links_to_the_list_while_any_wait(env):
    content = _Content()
    env.dr.on_deck_browser_content(None, content)
    assert content.tree == _Content().tree  # nothing waiting yet
    env.dr.set_aside_current()
    env.mw.reviewer.card = env.other.cards()[0]
    env.dr.set_aside_current()
    content = _Content()
    env.dr.on_deck_browser_content(None, content)
    assert content.tree.startswith("<tr><td")
    assert content.tree.endswith(_Content().tree)
    assert "2 cards</b> you don't get yet" in content.tree
    assert "pycmd('snipDontGet:open')" in content.tree
    assert "make sense of them" in content.tree


def test_the_deck_overview_links_to_it_too(env):
    env.dr.set_aside_current()
    content = _Content()
    env.dr.on_overview_content(None, content)
    assert content.table.startswith(_Content().table)
    assert "1 card</b> you don't get yet" in content.table
    assert "make sense of it<" in content.table
