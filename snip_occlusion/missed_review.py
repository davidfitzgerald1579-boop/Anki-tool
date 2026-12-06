"""Missed parts in Anki's reviewer: select what you missed, press H.

The logic lives in missed.py (no aqt). This module is the glue: a
small script in the review screen that offers a "🎯 I missed this"
button beside a selection on the answer and reads the selection with
the words around it; the H shortcut and the right-click / More menu
entries; and the messages back to the page once the note is updated.
"""

from __future__ import annotations

import json

from aqt import mw
from aqt.utils import tooltip

from . import missed
from .consts import DEFAULT_CONFIG

_CMD = "snipMissed:"

# Defines window.snMissed once per review page; later calls only say
# which side is showing. On the answer, a selection inside the card
# gets a floating "🎯 I missed this" button; payload() returns the
# selected text plus the visible text around it (read through the
# Selection API, so line breaks and hidden elements come out the way
# the selection itself does), and applied() highlights the remembered
# range in place once Python has saved the note - no redraw, so audio
# does not replay and the scroll position stays.
_JS = r"""
(function (side, showButton) {
  if (window.snMissed) { window.snMissed.side(side, showButton); return; }
  var state = {side: side, button: showButton, pill: null, range: null};
  function root() { return document.getElementById("qa"); }
  function current() {
    var sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) { return null; }
    var r = sel.getRangeAt(0), qa = root();
    var inside = r.commonAncestorContainer;
    if (!qa || !qa.contains(inside)) { return null; }
    if (inside.nodeType === 3) { inside = inside.parentNode; }
    // the Reveal source panel is the source, not the card
    if (inside.closest && inside.closest(".sn-source")) { return null; }
    if (!sel.toString().trim()) { return null; }
    return r;
  }
  function textOf(sel, r) {
    sel.removeAllRanges(); sel.addRange(r); return sel.toString();
  }
  function payload() {
    if (state.side !== "a") { return null; }
    var r = current();
    if (!r) { return null; }
    var sel = window.getSelection(), qa = root();
    var text = sel.toString(), before = "", after = "";
    try {
      var b = document.createRange();
      b.setStart(qa, 0); b.setEnd(r.startContainer, r.startOffset);
      before = textOf(sel, b);
      var a = document.createRange();
      a.setStart(r.endContainer, r.endOffset);
      a.setEnd(qa, qa.childNodes.length);
      after = textOf(sel, a);
    } finally {
      sel.removeAllRanges(); sel.addRange(r);
    }
    state.range = r.cloneRange();
    return {text: text, before: before.slice(-160), after: after.slice(0, 160)};
  }
  function hide() { if (state.pill) { state.pill.style.display = "none"; } }
  function pill() {
    if (state.pill) { return state.pill; }
    var p = document.createElement("div");
    p.id = "sn-missed-pill";
    p.textContent = "🎯 I missed this";
    p.title = "Highlight it and give it a drill card of its own (H)";
    p.setAttribute("style",
      "position:fixed;z-index:2147483647;display:none;cursor:pointer;" +
      "font:600 13px/1 -apple-system,'Segoe UI',sans-serif;color:#fff;" +
      "background:#c2410c;border-radius:14px;padding:7px 12px;" +
      "box-shadow:0 2px 8px rgba(0,0,0,.3);transform:translateX(-50%);" +
      "-webkit-user-select:none;user-select:none;white-space:nowrap;");
    // keep the selection: a mousedown here would otherwise clear it
    p.addEventListener("mousedown", function (e) {
      e.preventDefault(); e.stopPropagation();
    });
    p.addEventListener("click", function (e) {
      e.preventDefault(); e.stopPropagation(); send();
    });
    document.body.appendChild(p);
    state.pill = p;
    return p;
  }
  function place() {
    var r = state.side === "a" && state.button ? current() : null;
    if (!r) { hide(); return; }
    var rect = r.getBoundingClientRect(), p = pill();
    // above the selection, like a selection toolbar; below it only
    // when there is no room at the top
    var top = rect.top - 36;
    if (top < 4) { top = Math.min(rect.bottom + 8, window.innerHeight - 34); }
    var left = Math.min(Math.max(rect.left + rect.width / 2, 70),
                        window.innerWidth - 70);
    p.style.left = left + "px";
    p.style.top = top + "px";
    p.style.display = "block";
  }
  function send() {
    var data = payload();
    hide();
    if (data) { pycmd("snipMissed:" + JSON.stringify(data)); }
  }
  function dress(m, count, style, title) {
    m.className = "sn-missed";
    m.setAttribute("data-misses", String(count));
    m.setAttribute("title", title);
    m.setAttribute("style", style);
  }
  function applied(count, style, title) {
    var r = state.range;
    state.range = null;
    window.getSelection().removeAllRanges();
    hide();
    if (!r) { return; }
    var top = r.commonAncestorContainer, nodes = [];
    if (top.nodeType === 3) { nodes.push(top); }
    else {
      var tw = document.createTreeWalker(top, NodeFilter.SHOW_TEXT, null), n;
      while ((n = tw.nextNode())) { if (r.intersectsNode(n)) { nodes.push(n); } }
    }
    var cuts = nodes.map(function (n) {
      return [n, n === r.startContainer ? r.startOffset : 0,
              n === r.endContainer ? r.endOffset : n.data.length];
    });
    cuts.forEach(function (cut) {
      var n = cut[0], s = cut[1], e = cut[2], parent = n.parentElement;
      if (!parent || e <= s || /^(SCRIPT|STYLE)$/.test(parent.tagName)) { return; }
      var old = parent.closest("mark.sn-missed");
      if (old) { dress(old, count, style, title); return; }
      if (!n.data.slice(s, e).trim() && /[\n\r\t]/.test(n.data.slice(s, e))) { return; }
      if (e < n.data.length) { n.splitText(e); }
      var mid = s > 0 ? n.splitText(s) : n;
      var m = document.createElement("mark");
      dress(m, count, style, title);
      mid.parentNode.insertBefore(m, mid);
      m.appendChild(mid);
    });
  }
  function cleared() {
    var all = document.querySelectorAll("#qa mark.sn-missed");
    for (var i = 0; i < all.length; i++) {
      var m = all[i];
      while (m.firstChild) { m.parentNode.insertBefore(m.firstChild, m); }
      m.parentNode.removeChild(m);
    }
  }
  document.addEventListener("mouseup", function () { setTimeout(place, 0); });
  document.addEventListener("keyup", function (e) {
    if (e.shiftKey) { setTimeout(place, 0); }
  });
  document.addEventListener("selectionchange", function () {
    if (!current()) { hide(); }
  });
  window.addEventListener("scroll", hide, true);
  window.snMissed = {
    payload: payload, applied: applied, cleared: cleared, hide: hide,
    side: function (s, b) {
      state.side = s; state.button = b; state.range = null; hide();
    }
  };
})(__SIDE__, __BUTTON__);
"""


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(mw.addonManager.getConfig(__name__.split(".")[0]) or {})
    except Exception:
        pass
    return cfg


def _tag(cfg: dict) -> str:
    return (cfg.get("missed_part_tag") or missed.DEFAULT_TAG).strip()


def _eval(js: str) -> None:
    try:
        mw.reviewer.web.eval(js)
    except Exception:
        pass


def _inject(side: str) -> None:
    cfg = config()
    button = bool(cfg.get("missed_part_button", True))
    _eval(
        _JS.replace("__SIDE__", json.dumps(side)).replace(
            "__BUTTON__", json.dumps(button)
        )
    )


def on_show_question(card) -> None:
    _inject("q")


def on_show_answer(card) -> None:
    _inject("a")


def _reviewing() -> bool:
    return mw.state == "review" and mw.reviewer.card is not None


def mark_from_selection() -> None:
    """The H shortcut and the menu entry: mark whatever is selected."""
    if not _reviewing():
        return
    key = (config().get("missed_part_shortcut") or "H").upper()
    if mw.reviewer.state != "answer":
        tooltip(
            "Show the answer first, then select the part you missed "
            "and press %s." % key
        )
        return

    def got(data) -> None:
        if not data:
            tooltip(
                "Select the words you missed in the answer first (drag "
                "over them), then press %s." % key
            )
            return
        record(data)

    mw.reviewer.web.evalWithCallback(
        "window.snMissed ? window.snMissed.payload() : null", got
    )


def record(data: dict) -> None:
    """Mark the selection `data` on the card being reviewed."""
    if not _reviewing() or mw.reviewer.state != "answer":
        return
    from . import notes as notes_mod

    cfg = config()
    card = mw.reviewer.card
    try:
        result = missed.record_miss(
            mw.col,
            card,
            data,
            tag=_tag(cfg),
            make_drill=bool(cfg.get("missed_part_drill_card", True)),
            attach_source=bool(cfg.get("text_card_attach_source", True)),
        )
    except Exception as exc:  # never let a review session crash over this
        tooltip("Couldn't mark that part: %s" % exc)
        return
    if result.status == "is_drill":
        tooltip(
            "This is already a drill card for a missed part — if you "
            "missed it, just press Again."
        )
        return
    if result.status == "not_found":
        if notes_mod.is_occlusion_note(card.note()):
            tooltip("Missed parts can be marked on text cards only.")
        else:
            tooltip(
                "Couldn't find that text in the card's own fields. "
                "Select words from the answer (not the source panel), "
                "within one part of the card."
            )
        return
    _eval(
        "window.snMissed && window.snMissed.applied(%s, %s, %s);"
        % (
            json.dumps(result.count),
            json.dumps(result.style),
            json.dumps(result.title),
        )
    )
    try:
        mw.update_undo_actions()
    except Exception:
        pass
    words = result.text if len(result.text) <= 60 else result.text[:57] + "…"
    times = "" if result.count == 1 else " (missed %d times now)" % result.count
    drill = {
        "added": "<br>A drill card for just that bit is first in your new cards.",
        "due": "<br>Its drill card is due again today.",
        "queued": "<br>Its drill card is first in your new cards.",
        "suspended": "<br>Its drill card is suspended — unsuspend it to drill it.",
    }.get(result.drill, "")
    tooltip(
        "🎯 Marked “%s”%s.%s<br>Rate the card on what you did remember. "
        "Ctrl+Z undoes." % (_html(words), times, drill),
        period=5000,
    )


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


def clear_current() -> None:
    if not _reviewing():
        return
    note = mw.reviewer.card.note()
    n = missed.clear_marks(mw.col, note, _tag(config()))
    _eval("window.snMissed && window.snMissed.cleared();")
    try:
        mw.update_undo_actions()
    except Exception:
        pass
    tooltip(
        "Cleared %d missed-part highlight%s. Any drill cards stay — "
        "delete them as usual if you don't want them."
        % (n, "" if n == 1 else "s")
    )


def on_js_message(handled, message: str, context):
    if not isinstance(message, str) or not message.startswith(_CMD):
        return handled
    from aqt.reviewer import Reviewer

    if not isinstance(context, Reviewer):
        return handled
    try:
        data = json.loads(message[len(_CMD):])
    except ValueError:
        return (True, None)
    if isinstance(data, dict):
        record(data)
    return (True, None)


def add_menu_items(reviewer, menu) -> None:
    from aqt.utils import qconnect

    if reviewer.card is None:
        return
    menu.addSeparator()
    key = (config().get("missed_part_shortcut") or "").upper()
    action = menu.addAction(
        "🎯 I missed this bit (select it first)" + ("\t" + key if key else "")
    )
    action.setEnabled(reviewer.state == "answer")
    qconnect(action.triggered, mark_from_selection)
    note = reviewer.card.note()
    n = sum(missed.count_marks(v) for v in note.fields)
    if n:
        clear = menu.addAction(
            "Clear this card's missed-part highlights (%d)" % n
        )
        qconnect(clear.triggered, clear_current)
