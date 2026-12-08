"""The "Cards I don't get yet" window: make sense of the cards set aside.

One card at a time, longest waiting first:

- the card itself (heading, question, answer, notes), and on request
  the source it was made from;
- a box for what doesn't make sense, and ✨ Explain it: the AI chosen
  in ⚙ Settings → AI model explains the card in plain English - what
  it says, why, a worked example, a line to remember it by - aimed at
  whatever was typed in the box;
- 📌 Keep it on the card: the explanation goes on the back of the
  card, folded under a "💡 Explanation" button;
- ✎ Edit card (opens it in the browser, to rewrite or split it) and
  ✅ Got it, which takes it off the list and puts it back into the
  reviews, due today.

The list itself is the notes tagged by dontget.set_aside, so it is the
same on every computer the collection syncs to.
"""

from __future__ import annotations

import html
import os
import re

from aqt import mw

from .qtshim import *  # noqa: F401,F403
from . import dontget, qgen, qgen_providers
from .consts import ADDON_NAME, DEFAULT_CONFIG
from .uitools import cream_tooltips, is_showing, notify

WINDOW_KEY = "_snip_occlusion_dontget_window"

_STYLE = """
* {
    font-family: "Segoe UI", "SF Pro Text", "Helvetica Neue", Arial,
                 sans-serif;
    font-size: 10.5pt;
    color: #3d3929;
}
QDialog { background: #faf6ef; }
QPushButton {
    background: #ffffff;
    border: 1px solid #e3dcd0;
    border-radius: 8px;
    padding: 6px 12px;
}
QPushButton:hover { background: #f6eee2; border-color: #d8cdbb; }
QPushButton:pressed { background: #f0e4d3; }
QPushButton:disabled { color: #b5ab9a; background: #f7f3ec; }
QPushButton#primary {
    background: #d97757;
    border-color: #c96543;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#primary:hover { background: #c96543; }
QPushButton#primary:disabled { background: #e8ddd2; color: #a99f8f; }
QLineEdit {
    background: #ffffff;
    border: 1px solid #e3dcd0;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #f0c9b0;
    selection-color: #3d3929;
}
QLineEdit:focus { border: 1px solid #d97757; }
QTextBrowser {
    background: #ffffff;
    border: 1px solid #e3dcd0;
    border-radius: 8px;
    padding: 6px;
    selection-background-color: #f0c9b0;
    selection-color: #3d3929;
}
QLabel#title { font-size: 13pt; font-weight: 600; }
QLabel#muted { color: #8a7f6a; }
QCheckBox { background: transparent; }
"""

_MUTED = "color:#8a7f6a;"
_BAD = "color:#b3261e;"

_EXPLAIN_HINT = (
    "<p style='%s'>Type what doesn't make sense in the box above (or "
    "leave it empty) and press <b>✨ Explain it</b>: the AI from ⚙ "
    "Settings → AI model explains the card in plain English, with a "
    "worked example and a line to remember it by.</p>"
    "<p style='%s'>Other ways in: <b>Show the source</b> for the slide "
    "the card came from, or <b>✎ Edit card</b> to rewrite it in your "
    "own words or split it into smaller cards.</p>" % (_MUTED, _MUTED)
)

_KEEP_TIP = (
    "Put this explanation on the back of the card, folded under a "
    "“💡 Explanation” button (Ctrl+Z undoes)"
)

_IMG_RE = re.compile(r"<img\b([^>]*)>", re.I)
_SRC_RE = re.compile(r"""\bsrc\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def _config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(mw.addonManager.getConfig(__name__.split(".")[0]) or {})
    except Exception:
        pass
    return cfg


def _tag() -> str:
    return dontget.clean_tag(_config().get("dont_get_tag"))


def _media_dir() -> str:
    try:
        return mw.col.media.dir()
    except Exception:
        return ""


def fit_images(text: str, media_dir: str, max_width: int) -> str:
    """Give each image wider than max_width a width that fits (Qt's
    text view has no max-width; it would show a slide at full size)."""
    if not media_dir:
        return text

    def fix(m):
        attrs = m.group(1)
        if re.search(r"\bwidth\s*=", attrs, re.I):
            return m.group(0)
        src = _SRC_RE.search(attrs)
        if not src:
            return m.group(0)
        path = os.path.join(media_dir, html.unescape(src.group(2)))
        size = QImageReader(path).size()
        if not size.isValid() or size.width() <= max_width:
            return m.group(0)
        return '<img width="%d"%s>' % (max_width, attrs)

    return _IMG_RE.sub(fix, text)


class DontGetWindow(QDialog):
    """See the module docstring."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cards I Don't Get Yet — " + ADDON_NAME)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.setStyleSheet(_STYLE)
        cream_tooltips(self)
        self.resize(760, 780)
        self._nids: list = []
        self._index = 0
        self._explanations: dict = {}  # nid -> explanation HTML
        self._confusions: dict = {}  # nid -> what was typed in the box
        self._asking: dict = {}  # nid -> request number, while asking
        self._seq = 0
        self._shown = None  # what the card view shows, see _show_card
        self._build()
        self.reload()

    # ------------------------------------------------------------ layout

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        self.pages = QStackedWidget(self)
        outer.addWidget(self.pages)

        # the list
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.title = QLabel("🤔 Cards you don't get yet")
        self.title.setObjectName("title")
        top.addWidget(self.title)
        top.addStretch(1)
        self.position = QLabel("")
        self.position.setObjectName("muted")
        top.addWidget(self.position)
        self.prev_btn = QPushButton("‹ Previous")
        self.next_btn = QPushButton("Next ›")
        self.prev_btn.setToolTip("The card before this one on the list")
        self.next_btn.setToolTip(
            "Leave this one for later and look at the next"
        )
        top.addWidget(self.prev_btn)
        top.addWidget(self.next_btn)
        lay.addLayout(top)

        self.card_view = QTextBrowser()
        self.card_view.setOpenLinks(False)
        lay.addWidget(self.card_view, 3)

        meta = QHBoxLayout()
        self.meta = QLabel("")
        self.meta.setObjectName("muted")
        meta.addWidget(self.meta, 1)
        self.source_box = QCheckBox("Show the source")
        self.source_box.setToolTip(
            "Show the slide and text this card was made from"
        )
        meta.addWidget(self.source_box)
        lay.addLayout(meta)

        ask = QHBoxLayout()
        self.confusion = QLineEdit()
        self.confusion.setPlaceholderText(
            "What doesn't make sense? (optional) — e.g. why is the "
            "exempt amount “wasted”?"
        )
        ask.addWidget(self.confusion, 1)
        self.explain_btn = QPushButton("✨ Explain it")
        self.explain_btn.setObjectName("primary")
        self.explain_btn.setToolTip(
            "Ask the AI (⚙ Settings → AI model) to explain this card in "
            "plain English, with an example (Enter)"
        )
        ask.addWidget(self.explain_btn)
        lay.addLayout(ask)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setVisible(False)
        lay.addWidget(self.status)

        self.explanation = QTextBrowser()
        self.explanation.setOpenLinks(False)
        lay.addWidget(self.explanation, 4)

        bottom = QHBoxLayout()
        self.keep_btn = QPushButton("📌 Keep it on the card")
        self.keep_btn.setToolTip(_KEEP_TIP)
        bottom.addWidget(self.keep_btn)
        self.edit_btn = QPushButton("✎ Edit card")
        self.edit_btn.setToolTip(
            "Open the card in the browser: rewrite it in your own words, "
            "or split it into smaller cards"
        )
        bottom.addWidget(self.edit_btn)
        bottom.addStretch(1)
        self.got_btn = QPushButton("✅ Got it — back into reviews")
        self.got_btn.setObjectName("primary")
        self.got_btn.setToolTip(
            "Take it off this list and put it back into your reviews, "
            "due today (Ctrl+Z undoes)"
        )
        bottom.addWidget(self.got_btn)
        lay.addLayout(bottom)
        self.pages.addWidget(page)

        # nothing waiting
        empty = QWidget()
        elay = QVBoxLayout(empty)
        elay.addStretch(1)
        self.empty_label = QLabel(
            "<p style='font-size:15pt;'>🎉 Nothing set aside</p>"
            "<p style='%s'>While reviewing, press <b>?</b> or click "
            "<b>🤔 Don't get it</b> on a card that makes no sense. It "
            "leaves your reviews and waits here until you have made "
            "sense of it.</p>" % _MUTED
        )
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        elay.addWidget(self.empty_label)
        close = QPushButton("Close")
        qconnect(close.clicked, self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        row.addStretch(1)
        elay.addLayout(row)
        elay.addStretch(2)
        self.pages.addWidget(empty)

        qconnect(self.prev_btn.clicked, lambda: self._step(-1))
        qconnect(self.next_btn.clicked, lambda: self._step(1))
        qconnect(self.source_box.toggled, lambda _on: self._show_card())
        qconnect(self.explain_btn.clicked, self.explain)
        qconnect(self.confusion.returnPressed, self.explain)
        qconnect(self.confusion.textEdited, self._remember_confusion)
        qconnect(self.keep_btn.clicked, self.keep)
        qconnect(self.edit_btn.clicked, self.edit)
        qconnect(self.got_btn.clicked, self.got_it)

    # ------------------------------------------------------------ the list

    def current_nid(self):
        if 0 <= self._index < len(self._nids):
            return self._nids[self._index]
        return None

    def _note(self, nid):
        try:
            return mw.col.get_note(nid)
        except Exception:
            return None  # deleted meanwhile

    def reload(self) -> None:
        """Re-read the list (it may have changed while reviewing, or
        the card been edited in the browser), staying on the card shown
        if it is still waiting. Nothing is redrawn when nothing
        changed, so the explanation keeps its scroll position."""
        keep = self.current_nid()
        try:
            self._nids = dontget.waiting(mw.col, _tag())
        except Exception:
            self._nids = []
        if keep in self._nids:
            self._index = self._nids.index(keep)
        else:
            self._index = min(self._index, max(len(self._nids) - 1, 0))
        self._show_card(only_if_changed=True)

    def _step(self, delta: int) -> None:
        if not self._nids:
            return
        self._index = (self._index + delta) % len(self._nids)
        self._show_card()

    def _show_card(self, only_if_changed: bool = False) -> None:
        nid = self.current_nid()
        note = self._note(nid) if nid is not None else None
        if note is None:
            if nid is not None:  # gone from the collection: drop it
                self._nids.remove(nid)
                self._index = min(self._index, max(len(self._nids) - 1, 0))
                self._show_card()
                return
            self._shown = None
            self.pages.setCurrentIndex(1)
            return
        shown = (
            nid,
            note.mod,
            tuple(self._nids),
            self.source_box.isChecked(),
        )
        if only_if_changed and shown == self._shown:
            return
        self._shown = shown
        self.pages.setCurrentIndex(0)
        n = len(self._nids)
        self.position.setText("%d of %d" % (self._index + 1, n))
        self.prev_btn.setEnabled(n > 1)
        self.next_btn.setEnabled(n > 1)
        card = dontget.card_for(mw.col, nid)
        has_source = dontget.has_source(note)
        self.source_box.setVisible(has_source)
        body = dontget.view_html(
            note, card, with_source=has_source and self.source_box.isChecked()
        )
        media = _media_dir()
        if media:
            self.card_view.setSearchPaths([media])
        width = max(320, self.card_view.viewport().width() - 30)
        self.card_view.setHtml(fit_images(body, media, width))
        self.meta.setText(self._meta_text(card))
        self.confusion.setText(self._confusions.get(nid, ""))
        self._show_explanation()

    def _meta_text(self, card) -> str:
        if card is None:
            return ""
        try:
            deck = mw.col.decks.name(card.odid or card.did)
        except Exception:
            deck = ""
        state = (
            "out of your reviews"
            if card.queue == -1
            else "still in your reviews"
        )
        return " · ".join(p for p in (deck, state) if p)

    def _remember_confusion(self, text: str) -> None:
        nid = self.current_nid()
        if nid is not None:
            self._confusions[nid] = text

    # ------------------------------------------------------------ explaining

    def _set_status(self, text: str, style: str = _MUTED) -> None:
        self.status.setText(
            "<span style='%s'>%s</span>" % (style, text) if text else ""
        )
        self.status.setVisible(bool(text))

    def _show_explanation(self) -> None:
        nid = self.current_nid()
        done = self._explanations.get(nid)
        asking = nid in self._asking
        self.explain_btn.setEnabled(not asking)
        self.explain_btn.setText(
            "✨ Explain it again" if done and not asking else "✨ Explain it"
        )
        note = self._note(nid) if nid is not None else None
        field = dontget.keep_field(note) if note is not None else None
        self.keep_btn.setEnabled(bool(done) and field is not None)
        if note is not None and field is None:
            self.keep_btn.setToolTip(
                "This card's note type has no field shown only on the "
                "back - select the explanation and copy it instead"
            )
        else:
            self.keep_btn.setToolTip(_KEEP_TIP)
        if done:
            self.explanation.setHtml(done)
            if not asking:
                self._set_status("")
        else:
            self.explanation.setHtml(_EXPLAIN_HINT)
            if not asking:
                self._set_status("")
        if asking:
            self._set_status(
                "Asking the AI %s…" % qgen_providers.describe(_config())
            )

    def explain(self) -> None:
        nid = self.current_nid()
        if nid is None or nid in self._asking:
            return
        note = self._note(nid)
        if note is None:
            return
        confusion = self.confusion.text()
        self._confusions[nid] = confusion
        prompt = dontget.explain_prompt(note, confusion)
        cfg = _config()
        self._seq += 1
        seq = self._asking[nid] = self._seq
        self._show_explanation()

        def work():
            return qgen.complete(prompt, cfg, reply_cards=4)

        def done(fut) -> None:
            if self._asking.get(nid) != seq:
                return
            del self._asking[nid]
            try:
                reply = fut.result()
                body = dontget.explanation_html(reply)
                if not body.strip():
                    raise qgen.QGenError(
                        "The AI's reply had no explanation in it - try again."
                    )
            except Exception as exc:
                if nid == self.current_nid():
                    self._show_explanation()
                    self._set_status(
                        "Couldn't explain it: %s" % html.escape(str(exc)),
                        _BAD,
                    )
                return
            self._explanations[nid] = body
            if nid == self.current_nid():
                self._show_explanation()

        mw.taskman.run_in_background(work, done)

    # ------------------------------------------------------------ actions

    def keep(self) -> None:
        nid = self.current_nid()
        body = self._explanations.get(nid)
        note = self._note(nid) if nid is not None else None
        if not body or note is None:
            return
        try:
            field = dontget.keep_explanation(mw.col, note, body)
        except Exception as exc:
            notify("Couldn't keep it: %s" % exc, parent=self)
            return
        if field is None:
            notify("This card has no field to keep it in.", parent=self)
            return
        # the card is out of the reviews: no screen needs refreshing,
        # and a reset would make a review in progress start the card over
        try:
            mw.update_undo_actions()
        except Exception:
            pass
        self._show_card()
        notify(
            "📌 Kept on the back of the card (%s), under “💡 Explanation”."
            % field,
            parent=self,
        )

    def edit(self) -> None:
        nid = self.current_nid()
        if nid is None:
            return
        try:
            import aqt

            aqt.dialogs.open("Browser", mw, search=("nid:%d" % nid,))
        except Exception as exc:
            notify("Couldn't open the browser: %s" % exc, parent=self)

    def got_it(self) -> None:
        nid = self.current_nid()
        if nid is None:
            return
        try:
            outcome = dontget.got_it(mw.col, nid, _tag())
        except Exception as exc:
            notify("Couldn't put it back: %s" % exc, parent=self)
            return
        self._explanations.pop(nid, None)
        self._confusions.pop(nid, None)
        self._asking.pop(nid, None)
        self._nids.remove(nid)
        self._index = min(self._index, max(len(self._nids) - 1, 0))
        self._after_change()
        self._show_card()
        where = {
            "due": "it's due in today's reviews",
            "new": "it's first in your new cards",
            "learning": "it's back in your learning cards",
        }.get(outcome, "it's off the list")
        notify("✅ Back into your reviews: %s. Ctrl+Z undoes." % where, parent=self)

    def _after_change(self) -> None:
        """Let Anki's screens catch up (counts, the reviewer's queue)."""
        try:
            mw.reset()
        except Exception:
            pass

    # ------------------------------------------------------------ Qt

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # back from the browser (or reviewing): show the card as edited
        # and the list as it is now
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
            and self.isVisible()
        ):
            self.reload()


def open_window() -> None:
    """Open the window, or bring the open one forward with the list
    re-read."""
    if getattr(mw, "col", None) is None:
        return
    win = getattr(mw, WINDOW_KEY, None)
    if is_showing(win):
        win.reload()
        win.raise_()
        win.activateWindow()
        return
    parent = mw if isinstance(mw, QWidget) else None
    win = DontGetWindow(parent)
    setattr(mw, WINDOW_KEY, win)  # keep a reference (GC gotcha)
    win.show()
    win.raise_()
    win.activateWindow()
