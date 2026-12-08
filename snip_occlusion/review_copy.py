"""Two "➕ Add to <deck>" buttons on the review screen.

For the card you also want to drill somewhere else - a time limit for
an "FLK1 Numbers" deck, say: one click adds a copy of the note being
reviewed to that deck as a brand new card, with none of the original's
review history (copy_card.py makes the copy; Ctrl+Z takes it away
again). The ▾ beside each button picks the deck it adds to from all
your decks, and the choice is saved in the add-on's config, so it
stays after Anki restarts. Out of the box the two buttons look for
decks called "FLK1 Numbers" and "FLK2 Numbers".

Like the 🗑 Delete note button (review_delete.py), the buttons live in
the card area - a small stack in its top left corner - rather than in
a bar a theme add-on may restyle.
"""

from __future__ import annotations

import html
import json

from aqt import mw
from aqt.utils import askUser, tooltip

from . import copy_card, dontget, missed
from .consts import ADDON_NAME, DEFAULT_CONFIG

CMD = "snipCopy:"
SLOTS = (0, 1)
_ORDINAL = ("top", "second")

# Builds the buttons afresh on every question and answer (the page's
# <body> outlives the cards shown in it, and a button's deck can
# change between cards), or takes them away when switched off.
# window.snCopy.flash() briefly confirms a copy on its button.
_JS = r"""
(function (cfg) {
  var box = document.getElementById("sn-copy");
  if (!cfg.show) {
    if (box) { box.parentNode.removeChild(box); }
    window.snCopy = null;
    return;
  }
  if (!box) {
    box = document.createElement("div");
    box.id = "sn-copy";
    box.setAttribute("style",
      "position:fixed;top:8px;left:12px;z-index:2147483646;" +
      "display:flex;flex-direction:column;align-items:flex-start;" +
      "font:600 12px/1 -apple-system,'Segoe UI',sans-serif;" +
      "-webkit-user-select:none;user-select:none;");
    document.body.appendChild(box);
  }
  while (box.firstChild) { box.removeChild(box.firstChild); }
  function part(text, title, style, cmd) {
    var s = document.createElement("span");
    s.textContent = text;
    s.title = title;
    s.setAttribute("style", "cursor:pointer;white-space:nowrap;" + style);
    // keep any selection (and the focus) where it is
    s.addEventListener("mousedown", function (e) { e.preventDefault(); });
    s.addEventListener("click", function (e) {
      e.preventDefault(); e.stopPropagation(); pycmd(cmd);
    });
    return s;
  }
  function rest(pill) {
    pill.style.opacity = pill.matches(":hover") ? "1" : ".6";
  }
  cfg.buttons.forEach(function (b, i) {
    var pill = document.createElement("div");
    pill.className = "sn-copy-button";
    pill.setAttribute("style",
      "display:flex;margin-bottom:6px;opacity:.6;color:#1d4ed8;" +
      "background:rgba(255,255,255,.85);border-radius:14px;" +
      "border:1px " + (b.ok ? "solid" : "dashed") +
      " rgba(29,78,216,.45);");
    pill.addEventListener("mouseenter", function () {
      pill.style.opacity = "1";
    });
    pill.addEventListener("mouseleave", function () {
      pill.style.opacity = ".6";
    });
    pill.appendChild(part(b.text, b.title,
      "padding:6px 7px 6px 11px;max-width:260px;overflow:hidden;" +
      "text-overflow:ellipsis;", "snipCopy:go:" + i));
    pill.appendChild(part("▾", "Choose the deck this button adds to",
      "padding:6px 9px 6px 6px;" +
      "border-left:1px solid rgba(29,78,216,.3);", "snipCopy:pick:" + i));
    box.appendChild(pill);
  });
  window.snCopy = {
    flash: function (i, text) {
      var pill = box.children[i];
      if (!pill) { return; }
      var go = pill.firstChild;
      go.textContent = text;
      pill.style.opacity = "1";
      clearTimeout(pill.snTimer);
      pill.snTimer = setTimeout(function () {
        go.textContent = cfg.buttons[i].text;
        rest(pill);
      }, 1600);
    }
  };
})(__CFG__);
"""

# the deck last picked with "Add a copy to another deck…", offered
# first the next time (this Anki session only)
_last_other: list = []


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(mw.addonManager.getConfig(__name__.split(".")[0]) or {})
    except Exception:
        pass
    return cfg


def _key(slot: int) -> str:
    return "review_copy_deck_%d" % (slot + 1)


def _slot_name(cfg: dict, slot: int) -> str:
    return str(cfg.get(_key(slot)) or "").strip()


def _missed_tag(cfg: dict) -> str:
    return (cfg.get("missed_part_tag") or missed.DEFAULT_TAG).strip()


def _dont_get_tag(cfg: dict) -> str:
    return dontget.clean_tag(cfg.get("dont_get_tag"))


def _eval(js: str) -> None:
    try:
        mw.reviewer.web.eval(js)
    except Exception:
        pass


def _esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def _targets(cfg: dict) -> list:
    """For each button: the deck named in the config, the (deck id,
    full name) it finds (None: no such deck yet) and the button's
    label for it - the deck's own name, with a parent in front only
    when both buttons' decks would otherwise read the same."""
    named = [_slot_name(cfg, slot) for slot in SLOTS]
    found = [copy_card.find_deck(mw.col, n) if n else None for n in named]
    labels = copy_card.short_names(
        [f[1] if f else n for n, f in zip(named, found)]
    )
    return list(zip(named, found, labels))


def _button(name: str, found, label: str) -> dict:
    """What the page shows for one button: its text, its hover title,
    and whether its deck was found."""
    if found:
        return {
            "text": "➕ Add to " + label,
            "title": "Add a copy of this card to %s, as a new card with "
            "no review history. Ctrl+Z undoes." % found[1],
            "ok": True,
        }
    if name:
        return {
            "text": "➕ Add to " + label,
            "title": "There is no deck called “%s”. Click to "
            "choose the deck this button adds to." % name,
            "ok": False,
        }
    return {
        "text": "➕ Add to a deck…",
        "title": "Click to choose the deck this button adds to.",
        "ok": False,
    }


def on_show(card=None) -> None:
    """Called when a question or answer is shown: (re)draw the buttons."""
    cfg = config()
    state = {"show": bool(cfg.get("review_copy_buttons", True))}
    state["buttons"] = (
        [_button(*t) for t in _targets(cfg)] if state["show"] else []
    )
    _eval(_JS.replace("__CFG__", json.dumps(state)))


def _reviewing() -> bool:
    return mw.state == "review" and mw.reviewer.card is not None


def copy_to_slot(slot: int) -> None:
    """A button (or its menu entry): copy the card to that button's deck,
    asking for the deck first if the button has none yet."""
    if not _reviewing():
        return
    _name, found, label = _targets(config())[slot]
    if found is None:
        choose_slot_deck(slot, then_copy=True)
        return
    copy_current(found[0], found[1], slot, label)


def copy_current(deck_id: int, deck_name: str, slot=None, label=None) -> None:
    """Add a fresh copy of the card being reviewed to the deck.
    `slot` is the button it came from (its text confirms the copy),
    `label` what to call the deck (by default its own name)."""
    if not _reviewing():
        return
    # the note as saved, not the reviewer's copy of it
    note = mw.col.get_note(mw.reviewer.card.nid)
    try:
        already = copy_card.existing_copies(mw.col, note, deck_id)
    except Exception:
        already = []
    if already:
        if note.id in already:
            ask = (
                "This card is already in “%s”.\n\n"
                "Add a copy of it there anyway?" % deck_name
            )
        else:
            ask = (
                "“%s” already has a copy of this card.\n\n"
                "Add another one?" % deck_name
            )
        if not askUser(ask, parent=mw, defaultno=True, title=ADDON_NAME):
            return
    try:
        cfg = config()
        dup = copy_card.copy_note(
            mw.col,
            note,
            deck_id,
            missed_tag=_missed_tag(cfg),
            dont_get_tag=_dont_get_tag(cfg),
        )
    except Exception as exc:  # never let a review session crash over this
        tooltip("Couldn't copy the card: %s" % _esc(str(exc)))
        return
    try:
        mw.update_undo_actions()
    except Exception:
        pass
    short = label or copy_card.leaf(deck_name)
    if slot is not None:
        _eval(
            "window.snCopy && window.snCopy.flash(%d, %s);"
            % (slot, json.dumps("✓ Added to " + short))
        )
    n = len(dup.card_ids())
    tooltip(
        "➕ Copied to <b>%s</b> as %s — Ctrl+Z to undo"
        % (_esc(short), "a new card" if n == 1 else "%d new cards" % n)
    )


def _choose(title: str, accept: str, current, then) -> None:
    """Anki's own deck chooser (type to filter; it can add a deck too),
    then `then(deck_id, deck_name)` with the deck picked."""
    from aqt.studydeck import StudyDeck

    def done(ret) -> None:
        if not ret.name:
            return
        did = mw.col.decks.id_for_name(ret.name)
        if did:
            then(did, ret.name)

    StudyDeck(
        mw,
        current=current,
        accept=accept,
        title=title,
        parent=mw,
        geomKey="snipCopyDeck",
        callback=done,
    )


def _save_slot(slot: int, deck_name: str) -> bool:
    """Remember the button's deck in the add-on's config (it survives
    restarts and add-on updates)."""
    try:
        module = __name__.split(".")[0]
        user_cfg = mw.addonManager.getConfig(module) or {}
        user_cfg[_key(slot)] = deck_name
        mw.addonManager.writeConfig(module, user_cfg)
        return True
    except Exception:
        return False


def choose_slot_deck(slot: int, then_copy: bool = False) -> None:
    """The ▾ beside a button: pick the deck it adds to from all decks.
    `then_copy` also copies the card there (a first click on a button
    that had no deck yet)."""
    if mw.col is None:
        return
    found = _targets(config())[slot][1]

    def chosen(deck_id: int, deck_name: str) -> None:
        if not _save_slot(slot, deck_name):
            tooltip("Couldn't save the button's deck in the add-on's config.")
            return
        on_show()  # the button now shows its new deck
        label = _targets(config())[slot][2]
        if then_copy:
            copy_current(deck_id, deck_name, slot, label)
        else:
            tooltip(
                "The %s ➕ button now adds to <b>%s</b>."
                % (_ORDINAL[slot], _esc(label))
            )

    _choose(
        "%s ➕ button: add copies to which deck?"
        % _ORDINAL[slot].capitalize(),
        "Choose",
        found[1] if found else None,
        chosen,
    )


def copy_to_other_deck() -> None:
    """A one-off copy to any deck; the buttons keep their decks."""
    if not _reviewing():
        return

    def chosen(deck_id: int, deck_name: str) -> None:
        _last_other[:] = [deck_name]
        copy_current(deck_id, deck_name)

    _choose(
        "Add a copy of this card to which deck?",
        "Add Copy",
        _last_other[0] if _last_other else None,
        chosen,
    )


def on_js_message(handled, message, context):
    if not isinstance(message, str) or not message.startswith(CMD):
        return handled
    from aqt.reviewer import Reviewer

    if not isinstance(context, Reviewer):
        return handled
    action, _, slot = message[len(CMD):].partition(":")
    try:
        slot = int(slot)
    except ValueError:
        return (True, None)
    if slot not in SLOTS:
        return (True, None)
    if action == "go":
        copy_to_slot(slot)
    elif action == "pick":
        choose_slot_deck(slot)
    return (True, None)


def add_menu_items(reviewer, menu) -> None:
    """The same copies from the right-click / More menu."""
    from aqt.utils import qconnect

    if reviewer.card is None:
        return
    menu.addSeparator()
    for slot, (_name, found, label) in zip(SLOTS, _targets(config())):
        if not found:  # no deck yet: the entry asks for one first
            label = (label or "a deck") + "…"
        action = menu.addAction(
            "➕ Add a copy to %s" % label.replace("&", "&&")
        )
        qconnect(action.triggered, lambda _=False, s=slot: copy_to_slot(s))
    other = menu.addAction("➕ Add a copy to another deck…")
    qconnect(other.triggered, lambda _=False: copy_to_other_deck())
