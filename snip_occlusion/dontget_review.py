"""Cards you don't get, in Anki's reviewer and on its main screens.

The logic lives in dontget.py (no aqt). This module is the glue:

- on the review screen, a "🤔 Don't get it" button beside the 🗑 Delete
  note one, the ? key and a right-click entry: each sets the card
  aside (out of the reviews, on the list) and moves on to the next;
- what brings you back to them: when a review session ends with cards
  waiting, a question offers to go through them now (each time new
  ones were set aside, otherwise once a day), and the Decks screen
  and the deck overview say how many are waiting, as a link;
- the Tools menu entry, which opens the "Cards I don't get yet"
  window (dontget_window.py) at any time.
"""

from __future__ import annotations

import datetime
import json

from aqt import mw
from aqt.utils import tooltip

from . import dontget
from .consts import ADDON_NAME, DEFAULT_CONFIG

CMD_ASIDE = "snipDontGet:aside"
CMD_OPEN = "snipDontGet:open"
MENU_LABEL = ADDON_NAME + " — Cards I Don't Get Yet…"

# Adds the button once per review page (the page's <body> outlives the
# cards shown in it), or takes it away when switched off. Each card
# shown, it moves to sit just left of the 🗑 Delete note button, or
# into the corner itself when that one is switched off.
_JS = r"""
(function (show) {
  var b = document.getElementById("sn-dont-get");
  if (!show) { if (b) { b.parentNode.removeChild(b); } return; }
  if (!b) {
    b = document.createElement("div");
    b.id = "sn-dont-get";
    b.textContent = "🤔 Don't get it";
    b.title = "Don't understand this card? Set it aside (?): it leaves " +
      "your reviews until you have made sense of it - you're offered it " +
      "when this session ends. Ctrl+Z undoes.";
    b.setAttribute("style",
      "position:fixed;top:8px;right:12px;z-index:2147483646;" +
      "cursor:pointer;font:600 12px/1 -apple-system,'Segoe UI',sans-serif;" +
      "color:#5b3fa8;background:rgba(255,255,255,.85);" +
      "border:1px solid rgba(91,63,168,.45);border-radius:14px;" +
      "padding:6px 11px;opacity:.6;" +
      "-webkit-user-select:none;user-select:none;white-space:nowrap;");
    b.addEventListener("mouseenter", function () { b.style.opacity = "1"; });
    b.addEventListener("mouseleave", function () { b.style.opacity = ".6"; });
    b.addEventListener("mousedown", function (e) { e.preventDefault(); });
    b.addEventListener("click", function (e) {
      e.preventDefault(); e.stopPropagation(); pycmd("snipDontGet:aside");
    });
    document.body.appendChild(b);
  }
  var d = document.getElementById("sn-delete-note");
  b.style.right = (d ? 12 + d.offsetWidth + 8 : 12) + "px";
})(__SHOW__);
"""

# Notes set aside since the end-of-session question was last asked,
# and the day it was last asked (this Anki session).
_session: set = set()
_asked_on: str | None = None


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(mw.addonManager.getConfig(__name__.split(".")[0]) or {})
    except Exception:
        pass
    return cfg


def tag(cfg: dict | None = None) -> str:
    return dontget.clean_tag((cfg or config()).get("dont_get_tag"))


def _eval(js: str) -> None:
    try:
        mw.reviewer.web.eval(js)
    except Exception:
        pass


def on_show(card) -> None:
    """Called when a question or answer is shown: keep the button there."""
    show = bool(config().get("dont_get_button", True))
    _eval(_JS.replace("__SHOW__", json.dumps(show)))


def _reviewing() -> bool:
    return mw.state == "review" and mw.reviewer.card is not None


def _plural(n: int, word: str = "card") -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def set_aside_current() -> None:
    """The button, the ? key and the menu entry: set the card being
    reviewed aside (one undo step) and move on."""
    if not _reviewing():
        return
    cfg = config()
    card = mw.reviewer.card
    suspend = bool(cfg.get("dont_get_suspend", True))
    try:
        n = dontget.set_aside(mw.col, card, tag(cfg), suspend=suspend)
    except Exception as exc:  # never let a review session crash over this
        tooltip("Couldn't set that card aside: %s" % exc)
        return
    _session.add(card.nid)
    if suspend:
        mw.reset()  # the reviewer moves on to the next card
        tooltip(
            "🤔 Set aside: it's out of your reviews until you make sense "
            "of it (%d waiting).<br>You'll be offered them when this "
            "session ends. Ctrl+Z undoes." % n,
            period=5000,
        )
        return
    try:
        mw.update_undo_actions()
    except Exception:
        pass
    tooltip(
        "🤔 Marked as one you don't get (%d waiting); it stays in your "
        "reviews.<br>Make sense of it from Tools → Cards I Don't Get "
        "Yet. Ctrl+Z undoes." % n,
        period=5000,
    )


def open_window() -> None:
    from . import dontget_window

    dontget_window.open_window()


def on_js_message(handled, message, context):
    if message == CMD_ASIDE:
        from aqt.reviewer import Reviewer

        if not isinstance(context, Reviewer):
            return handled
        set_aside_current()
        return (True, None)
    if message == CMD_OPEN:
        # the link on the Decks screen / deck overview
        open_window()
        return (True, None)
    return handled


def add_menu_items(reviewer, menu) -> None:
    from aqt.utils import qconnect

    if reviewer.card is None:
        return
    key = config().get("dont_get_shortcut") or ""
    action = menu.addAction(
        "🤔 I don't get this card — set it aside" + ("\t" + key if key else "")
    )
    qconnect(action.triggered, set_aside_current)


# ------------------------------------------------------- coming back


def _today() -> str:
    return datetime.date.today().isoformat()


def _later(ms: int, fn) -> None:
    """Run fn once the screen being moved to has drawn."""
    from .qtshim import QTimer

    QTimer.singleShot(ms, fn)


def on_state_change(new_state: str, old_state: str) -> None:
    """A review session just ended (finished, or left for the Decks
    screen): offer the cards waiting, if there is reason to ask - new
    ones were set aside since the last ask, or it has not been asked
    today."""
    global _asked_on
    if old_state != "review" or new_state not in ("overview", "deckBrowser"):
        return
    cfg = config()
    if not cfg.get("dont_get_reminders", True):
        _session.clear()
        return
    try:
        nids = set(dontget.waiting(mw.col, tag(cfg)))
    except Exception:
        return
    fresh = len(nids & _session)
    _session.clear()
    if not nids or (not fresh and _asked_on == _today()):
        return
    _asked_on = _today()
    total = len(nids)
    _later(300, lambda: ask(total, fresh))


def ask(total: int, fresh: int) -> None:
    from aqt.utils import askUser

    if fresh:
        head = "🤔 You set aside %s you don't get" % _plural(fresh)
        if total > fresh:
            head += " (%d waiting in all)" % total
        head += "."
    else:
        head = "🤔 %s you don't get yet %s waiting, out of your reviews." % (
            _plural(total),
            "is" if total == 1 else "are",
        )
    text = (
        "%s\n\nMake sense of %s now? You get a plain-English explanation "
        "with an example, then %s back into your reviews."
        % (
            head,
            "it" if total == 1 else "them",
            "it goes" if total == 1 else "each goes",
        )
    )
    if askUser(text, parent=mw, defaultno=False, title=ADDON_NAME):
        open_window()
    else:
        tooltip(
            "They'll wait: Tools → %s, or the link on the Decks screen."
            % "Cards I Don't Get Yet",
            period=4000,
        )


def banner_html(n: int) -> str:
    return (
        '<a href="#" onclick="pycmd(\'%s\');return false;" '
        'title="Go through the cards you set aside while reviewing" '
        'style="display:inline-block;margin:4px auto 10px;padding:7px 14px;'
        "border-radius:14px;border:1px solid rgba(91,63,168,.4);"
        "background:rgba(91,63,168,.08);color:inherit;"
        'text-decoration:none;font-size:13px;">'
        "&#129300; <b>%s</b> you don't get yet &mdash; "
        '<span style="text-decoration:underline;">make sense of %s</span>'
        "</a>" % (CMD_OPEN, _plural(n), "it" if n == 1 else "them")
    )


def _waiting_count() -> int:
    cfg = config()
    if not cfg.get("dont_get_reminders", True):
        return 0
    try:
        return dontget.count(mw.col, tag(cfg))
    except Exception:
        return 0


def on_deck_browser_content(deck_browser, content) -> None:
    """The Decks screen: a link above the deck list while any wait."""
    n = _waiting_count()
    if n:
        content.tree = (
            '<tr><td colspan="10" style="text-align:center;">%s</td></tr>'
            % banner_html(n)
        ) + content.tree


def on_overview_content(overview, content) -> None:
    """A deck's overview (and the "Congratulations" screen at the end
    of a session): the same link under the counts."""
    n = _waiting_count()
    if n:
        content.table += (
            '<div style="text-align:center;margin-top:14px;">%s</div>'
            % banner_html(n)
        )
