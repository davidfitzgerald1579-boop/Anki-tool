"""A "Delete note" button on the review screen.

For the card that is so easy it should simply go: one click (or the
Delete key) removes the note being reviewed, and Ctrl+Z brings it
back. The button lives in the card area itself - a small fixed pill in
the top right corner - rather than in Anki's bottom bar, so it shows
whatever theme add-on has restyled that bar.
"""

from __future__ import annotations

import json

from aqt import mw
from aqt.utils import tooltip

from .consts import DEFAULT_CONFIG

CMD = "snipDeleteNote"

# Adds the button once per review page (the page's <body> outlives the
# cards shown in it), or takes it away when switched off.
_JS = r"""
(function (show) {
  var b = document.getElementById("sn-delete-note");
  if (!show) { if (b) { b.parentNode.removeChild(b); } return; }
  if (b) { return; }
  b = document.createElement("div");
  b.id = "sn-delete-note";
  b.textContent = "🗑 Delete note";
  b.title = "Delete this note for good (Delete). Ctrl+Z brings it back.";
  b.setAttribute("style",
    "position:fixed;top:8px;right:12px;z-index:2147483646;cursor:pointer;" +
    "font:600 12px/1 -apple-system,'Segoe UI',sans-serif;color:#b3261e;" +
    "background:rgba(255,255,255,.85);border:1px solid rgba(179,38,30,.45);" +
    "border-radius:14px;padding:6px 11px;opacity:.6;" +
    "-webkit-user-select:none;user-select:none;white-space:nowrap;");
  b.addEventListener("mouseenter", function () { b.style.opacity = "1"; });
  b.addEventListener("mouseleave", function () { b.style.opacity = ".6"; });
  b.addEventListener("mousedown", function (e) { e.preventDefault(); });
  b.addEventListener("click", function (e) {
    e.preventDefault(); e.stopPropagation(); pycmd("snipDeleteNote");
  });
  document.body.appendChild(b);
})(__SHOW__);
"""


def _config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(mw.addonManager.getConfig(__name__.split(".")[0]) or {})
    except Exception:
        pass
    return cfg


def on_show(card) -> None:
    """Called when a question or answer is shown: keep the button there."""
    show = bool(_config().get("review_delete_button", True))
    try:
        mw.reviewer.web.eval(_JS.replace("__SHOW__", json.dumps(show)))
    except Exception:
        pass


def delete_current_note() -> None:
    """Delete the note being reviewed, in one go (undoable, Ctrl+Z)."""
    if mw.state != "review" or mw.reviewer.card is None:
        return
    card = mw.reviewer.card
    n_cards = len(card.note().cards())
    extra = ""
    if n_cards > 1:
        extra = " (all %d of its cards)" % n_cards
    mw.col.remove_notes([card.nid])
    mw.reset()
    tooltip("Note deleted%s — Ctrl+Z to undo" % extra)


def on_js_message(handled, message, context):
    if message != CMD:
        return handled
    from aqt.reviewer import Reviewer

    if not isinstance(context, Reviewer):
        return handled
    delete_current_note()
    return (True, None)
