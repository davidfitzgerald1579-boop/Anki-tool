"""Text-side pages: AI-suggested cards, and writing cards by hand.

Two widgets, matching the main window's three-view layout:

- SuggestionsPage ("Suggested Cards" view, also the ⧉ pop-out window):
  the AI suggestions at the top, and the source (OCR/pasted) text
  underneath. Clicking 🔎 on a card highlights, inline in that text,
  the sentences the card most likely came from - no popups.
- TextCardPanel ("Write Card" view, and the Use →/Ctrl+Shift+T window):
  an optional Heading (kept for the next cards on request), then
  Front/Back/Notes with simple formatting. In the main window it shows
  the source text at the top for reference; the standalone window has
  just the fields, with the session's added cards on its right.
"""

from __future__ import annotations

import re

from aqt import mw
from aqt.utils import showWarning

from .qtshim import *  # noqa: F401,F403
from . import added_cards, notes as notes_mod
from . import qgen, qgen_bakeoff, qgen_doc, qgen_feedback, qgen_prefetch
from . import qgen_providers
from . import source_image
from .consts import ADDON_NAME
from .dialog import (
    _STYLE,
    get_config,
    get_previous_snip,
    get_previous_snip_text,
)
from .newcard_panel import AddedCardsList
from .uitools import cream_tooltips, is_showing, notify as tooltip

_SIZES = ["10", "12", "14", "16", "18", "20", "24", "28", "32"]

# the heading "Keep heading" holds on to, shared by every card editor
# opened this Anki session - a reopened Ctrl+Shift+T window or a Use →
# window starts with it (and the box ticked); None while none is kept
_kept_heading: str | None = None


def _body_html(edit: QTextEdit) -> str:
    """The editor's content as field-ready HTML ('' when empty)."""
    if not edit.toPlainText().strip():
        return ""
    m = re.search(r"<body[^>]*>(.*)</body>", edit.toHtml(), re.S)
    return (m.group(1) if m else edit.toHtml()).strip()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


def _is_bold(fmt: QTextCharFormat) -> bool:
    return fmt.fontWeight() > QFont.Weight.Normal


def _is_italic(fmt: QTextCharFormat) -> bool:
    return fmt.fontItalic()


def _is_underline(fmt: QTextCharFormat) -> bool:
    return fmt.fontUnderline()


def _state_source_image(state):
    """The one SourceImage shared by everything shown from `state`.

    Cached on the prefetch state itself so the embedded panel and the
    ⧉ pop-out hand out the same object - the snip is then written to
    the media collection once, however many cards cite it."""
    if state is None or getattr(state, "image", None) is None:
        return None
    src = getattr(state, "_source_image", None)
    if src is None:
        src = state._source_image = source_image.SourceImage(state.image)
    return src


# a numbered line: optional indent, the number in round brackets - "(1)"
# - then the space(s) or tab before the text
_NUMBER_RE = re.compile(r"^([ \t]*)\((\d{1,3})\)([ \t]*)")
_PLAIN_KEY_MODS = (
    Qt.KeyboardModifier.ControlModifier
    | Qt.KeyboardModifier.ShiftModifier
    | Qt.KeyboardModifier.AltModifier
    | Qt.KeyboardModifier.MetaModifier
)


def _drop_trailing_empty_number(edit: QTextEdit) -> None:
    """Take a last line holding only its number ("(4) ", left by Enter
    after the final item) off the box, so it never reaches the card."""
    doc = edit.document()
    block = doc.lastBlock()
    while block.previous().isValid() and not block.text().strip():
        block = block.previous()  # past trailing blank lines
    m = _NUMBER_RE.match(block.text())
    if m is None or block.text()[m.end():].strip():
        return
    cursor = QTextCursor(doc)
    prev = block.previous()
    # from the end of the line above (taking the line break too)
    cursor.setPosition(
        prev.position() + prev.length() - 1 if prev.isValid() else 0
    )
    cursor.movePosition(
        QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor
    )
    cursor.removeSelectedText()


class _CardEdit(QTextEdit):
    """A field editor that pastes as plain text and numbers lines.

    Text copied from the source pane (or a web page) carries its
    colours and highlight backgrounds; pasted as-is they end up on the
    card. Inserting the plain text instead makes the paste take on the
    field's own font and style at the cursor - the B/I/U toolbar still
    formats normally afterwards.

    Numbering: on a line that starts "(1) ", Enter starts the next line
    with "(2) " (and moves any numbers below it on by one). Enter or
    Backspace on a line holding only its number takes the number away,
    ending the list. Shift+Enter breaks the line without a new number.
    """

    def insertFromMimeData(self, source) -> None:
        if source.hasText():
            self.insertPlainText(source.text())
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event) -> None:
        if not event.modifiers() & _PLAIN_KEY_MODS:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                handled = self._number_next_line()
            elif key == Qt.Key.Key_Backspace:
                handled = self._remove_empty_number(backspace=True)
            else:
                handled = False
            if handled:
                event.accept()
                return
        super().keyPressEvent(event)

    def _numbered_line(self):
        """(cursor, block, match) when the typing cursor sits after the
        number of a numbered line, with nothing selected; else None."""
        cursor = self.textCursor()
        if cursor.hasSelection():
            return None
        block = cursor.block()
        m = _NUMBER_RE.match(block.text())
        if m is None or cursor.positionInBlock() < m.end():
            return None  # not numbered, or typing inside the number
        return cursor, block, m

    def _remove_empty_number(self, backspace: bool = False) -> bool:
        """On a line holding only its number, take the number away."""
        found = self._numbered_line()
        if found is None:
            return False
        cursor, block, m = found
        if block.text()[m.end():].strip():
            return False  # the item has text
        if backspace and not (
            m.group(3) and cursor.positionInBlock() == len(block.text())
        ):
            return False  # "(4)" with no space yet: an ordinary backspace
        cursor.setPosition(block.position())
        cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock,
            QTextCursor.MoveMode.KeepAnchor,
        )
        cursor.removeSelectedText()
        self.setTextCursor(cursor)
        return True

    def _number_next_line(self) -> bool:
        """Enter on a numbered line: a new line with the next number."""
        found = self._numbered_line()
        if found is None:
            return False
        cursor, block, m = found
        if not block.text()[m.end():].strip():
            return self._remove_empty_number()  # Enter on "(4) ": done
        indent, number, gap = m.group(1), int(m.group(2)), m.group(3)
        # the new number looks like this line's; the text typed after it
        # keeps the style in use at the cursor
        number_fmt = QTextCursor(block)
        number_fmt.setPosition(block.position() + m.start(2))
        number_fmt = number_fmt.charFormat()
        typing_fmt = cursor.charFormat()
        cursor.beginEditBlock()  # one Ctrl+Z takes the whole Enter back
        cursor.insertBlock()
        cursor.insertText(
            "%s(%d)%s" % (indent, number + 1, gap or " "), number_fmt
        )
        cursor.setCharFormat(typing_fmt)
        self._renumber_below(cursor.block(), indent, number, number + 1)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        return True

    @staticmethod
    def _renumber_below(block, indent: str, old: int, new: int) -> None:
        """Move the numbers that followed `old` on by one, so a line
        added mid-list leaves no number twice. Stops at the first line
        that is not the next number of the same list."""
        block = block.next()
        while block.isValid():
            m = _NUMBER_RE.match(block.text())
            if (
                m is None
                or m.group(1) != indent
                or int(m.group(2)) != old + 1
            ):
                return
            old, new = old + 1, new + 1
            c = QTextCursor(block)
            c.setPosition(block.position() + m.start(2))
            c.setPosition(
                block.position() + m.end(2), QTextCursor.MoveMode.KeepAnchor
            )
            c.insertText(str(new), c.charFormat())
            block = block.next()


class _ReturnLineEdit(QLineEdit):
    """A line edit whose Return key goes nowhere else.

    QLineEdit emits returnPressed but leaves the key event unaccepted,
    so it climbs to the host QDialog, which clicks its default push
    button ("Load new snip" in the main window, "📋 Snip text" in the
    text card window). Here Enter does what returnPressed is connected
    to ("answer it", "on to the Front") and nothing more.
    """

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.returnPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class TextCardPanel(QWidget):
    """Heading/Front/Back/Notes editor; optionally with the source text
    on top.

    share_heading False (fixing an added card) hides "Keep heading"
    and leaves the session's kept heading alone."""

    def __init__(
        self,
        parent=None,
        show_source: bool = False,
        standalone_shortcuts: bool = False,
        share_heading: bool = True,
    ):
        super().__init__(parent)
        self.show_source = show_source
        self._share_heading = share_heading
        self._active_edit: QTextEdit | None = None
        self.added_any = False  # did add_card() succeed at least once
        self.on_added = None  # callback(front, back, notes) after an add
        self.replaces_note_id = None  # set for a redeploy of this note
        # how a NEW card added here teaches the AI: qgen_feedback.OWN_FULL
        # (the student wrote it - the default), or None when the host
        # window handles learning itself (a suggestion being used) or
        # the card is not new (a redeploy). The "Exclude from LLM
        # teaching" box below overrides either for one card.
        self.teach_own = qgen_feedback.OWN_FULL
        # where the card came from, saved into the note's Source field:
        # a SourceImage (the snip; media-written on first add), ready
        # HTML (a redeploy keeping the original), or None
        self.source = None
        # the PLAIN source text the card was generated from (OCR or a
        # pasted lesson); highlighted against the final card content
        # at add time and saved into the Source Text field
        self.source_text = ""
        self._src_user_sized = False
        self._build_ui(standalone_shortcuts)

    def _build_ui(self, standalone_shortcuts: bool) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        deck_row = QHBoxLayout()
        deck_row.addWidget(QLabel("Deck:", self))
        self.deck_box = QComboBox(self)
        try:
            current_id = mw.col.decks.get_current_id()
        except AttributeError:
            current_id = mw.col.decks.current()["id"]
        for i, entry in enumerate(mw.col.decks.all_names_and_ids()):
            self.deck_box.addItem(entry.name, entry.id)
            if entry.id == current_id:
                self.deck_box.setCurrentIndex(i)
        deck_row.addWidget(self.deck_box, 1)
        outer.addLayout(deck_row)
        self.deck_row = deck_row  # host windows may add controls here

        if self.show_source:
            # source text on top, fields below, divider draggable
            source_host = QWidget(self)
            src_lay = QVBoxLayout(source_host)
            src_lay.setContentsMargins(0, 0, 0, 0)
            src_lay.setSpacing(4)
            src_lay.addWidget(
                QLabel(
                    "<b>📄 Source text</b> <span style='color:#8a8171'>"
                    "(from your snip or pasted lesson — select and copy "
                    "freely)</span>",
                    self,
                )
            )
            self.source_browser = QTextBrowser(self)
            self.source_browser.setMinimumHeight(80)
            self.source_browser.setPlaceholderText(
                "Snip a slide or paste a lesson — its text appears here."
            )
            src_lay.addWidget(self.source_browser)
            fields_host = QWidget(self)
            lay = QVBoxLayout(fields_host)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(8)
            self.vsplit = QSplitter(Qt.Orientation.Vertical, self)
            self.vsplit.setHandleWidth(7)
            self.vsplit.setChildrenCollapsible(False)
            self.vsplit.addWidget(source_host)
            self.vsplit.addWidget(fields_host)
            self.vsplit.setStretchFactor(0, 1)
            self.vsplit.setStretchFactor(1, 2)
            qconnect(self.vsplit.splitterMoved, self._src_splitter_dragged)
            outer.addWidget(self.vsplit, 1)
            min_front, min_back, min_notes = 44, 44, 32
        else:
            lay = outer
            min_front, min_back, min_notes = 110, 130, 70

        # --- the card's topic heading, shown above the question; "Keep
        # heading" holds it for the next cards instead of clearing it
        heading_row = QHBoxLayout()
        heading_row.addWidget(QLabel("<b>Heading</b>", self))
        self.heading_edit = _ReturnLineEdit(self)
        self.heading_edit.setPlaceholderText(
            "Optional — shown above the question"
        )
        self.heading_edit.setToolTip(
            "A topic heading for the card (e.g. Contract — "
            "Consideration), shown at the top of the question and the "
            "answer. Enter moves on to the Front."
        )
        self.heading_edit.setClearButtonEnabled(True)
        qconnect(self.heading_edit.returnPressed, self.focus_front)
        heading_row.addWidget(self.heading_edit, 1)
        self.keep_heading_box = QCheckBox("Keep heading", self)
        self.keep_heading_box.setToolTip(
            "Ticked, the heading stays after Add Card, so the next "
            "cards on the same topic get it too — and card windows you "
            "open later this session start with it. Unticked, it is "
            "cleared with the rest of the card."
        )
        self.keep_heading_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.keep_heading_box.setVisible(self._share_heading)
        heading_row.addWidget(self.keep_heading_box)
        lay.addLayout(heading_row)
        if self._share_heading:
            if _kept_heading is not None:
                self.heading_edit.setText(_kept_heading)
                self.heading_edit.setCursorPosition(0)  # show its start
                self.keep_heading_box.setChecked(True)
            # connected only now: the restore above must not count as
            # an edit (with the box still unticked it would drop the
            # kept heading)
            qconnect(
                self.keep_heading_box.toggled, self._keep_heading_toggled
            )
            qconnect(self.heading_edit.textChanged, self._heading_edited)

        # --- formatting bar (applies to whichever box you're typing in);
        # B / I / U light up while the text at the cursor has that style
        bar = QHBoxLayout()
        self._format_buttons = []  # (button, is_on) for _sync_format_buttons
        for label, tip, cb, is_on in [
            ("B", "Bold (Ctrl+B)", self._bold, _is_bold),
            ("I", "Italic (Ctrl+I)", self._italic, _is_italic),
            ("U", "Underline (Ctrl+U)", self._underline, _is_underline),
        ]:
            btn = QToolButton(self)
            btn.setText(label)
            btn.setToolTip(tip)
            btn.setObjectName("formatBtn")
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # keep typing focus
            f = btn.font()
            if label == "B":
                f.setBold(True)
            elif label == "I":
                f.setItalic(True)
            else:
                f.setUnderline(True)
            btn.setFont(f)
            qconnect(btn.clicked, lambda _=False, c=cb: c())
            bar.addWidget(btn)
            self._format_buttons.append((btn, is_on))
        bar.addSpacing(8)
        bar.addWidget(QLabel("Size:", self))
        self.size_box = QComboBox(self)
        self.size_box.addItems(_SIZES)
        self.size_box.setCurrentText("16")
        self.size_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        qconnect(self.size_box.textActivated, self._size)
        bar.addWidget(self.size_box)
        bar.addStretch(1)
        snip_btn = QPushButton("📋 Snip text", self)
        snip_btn.setToolTip(
            "Copy text from the previous snip: insert the OCR text of "
            "your most recent snip into the Front"
        )
        qconnect(snip_btn.clicked, self._copy_previous_snip)
        bar.addWidget(snip_btn)
        lay.addLayout(bar)

        def make_edit(min_h: int) -> QTextEdit:
            edit = _CardEdit(self)
            edit.setMinimumHeight(min_h)
            edit.setAcceptRichText(True)
            edit.installEventFilter(self)
            font = edit.font()
            font.setPointSize(12)
            edit.setFont(font)
            for signal in (
                edit.currentCharFormatChanged,
                edit.cursorPositionChanged,
                edit.selectionChanged,
            ):
                qconnect(
                    signal,
                    lambda *_a, e=edit: self._edit_format_changed(e),
                )
            return edit

        lay.addWidget(QLabel("<b>Front</b>", self))
        self.front = make_edit(min_front)
        lay.addWidget(self.front, 2)
        # Tab from the heading lands in the Front, not on "Snip text"
        QWidget.setTabOrder(self.heading_edit, self.front)
        lay.addWidget(QLabel("<b>Back</b>", self))
        self.back = make_edit(min_back)
        lay.addWidget(self.back, 3)
        lay.addWidget(QLabel("Notes <span style='color:#8a8171'>(shown "
                             "small under the answer)</span>", self))
        self.notes = make_edit(min_notes)
        lay.addWidget(self.notes, 1)

        bottom = QHBoxLayout()
        self.exclude_box = QCheckBox("Exclude from LLM teaching", self)
        self.exclude_box.setToolTip(
            "Normally every card you add here is remembered as an "
            "example of the style you like, and future AI suggestions "
            "imitate it. Tick this for a one-off card that should NOT "
            "teach the AI. Unticks itself after each add."
        )
        self.exclude_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bottom.addWidget(self.exclude_box)
        bottom.addStretch(1)
        self.add_btn = QPushButton("Add Card", self)
        self.add_btn.setObjectName("addBtn")
        self.add_btn.setDefault(False)
        self.add_btn.setAutoDefault(False)
        qconnect(self.add_btn.clicked, self.add_card)
        bottom.addWidget(self.add_btn)
        lay.addLayout(bottom)

        shortcuts = [
            ("Ctrl+B", self._bold),
            ("Ctrl+I", self._italic),
            ("Ctrl+U", self._underline),
            ("Ctrl+Tab", lambda: self._jump_box(1)),
            ("Ctrl+Shift+Tab", lambda: self._jump_box(-1)),
        ]
        if standalone_shortcuts:
            # embedded, the main window routes Ctrl+Return by active view
            shortcuts.append(("Ctrl+Return", self.add_card))
        for seq, cb in shortcuts:
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            qconnect(sc.activated, cb)
        self._sync_format_buttons()

    def set_source_text(self, text: str) -> None:
        if not self.show_source:
            return
        paragraphs = [
            _escape(" ".join(p.split()))
            for p in re.split(r"\n\s*\n", text or "")
            if p.strip()
        ]
        self.source_browser.setHtml(
            "<div style='color:#3d3929;font-size:13px;'>%s</div>"
            % "<br><br>".join(paragraphs)
        )
        self._src_user_sized = False  # new text auto-sizes again
        QTimer.singleShot(0, self._fit_source)

    def _src_splitter_dragged(self, *_args) -> None:
        self._src_user_sized = True  # a manual drag takes over

    def _fit_source(self) -> None:
        """Size the source pane to show the WHOLE text, no scrolling.

        The fields below compress as needed (they have small minimums);
        only when the text is taller than the window itself does the
        pane cap out and scroll. A manual splitter drag takes over
        until the next source text arrives.
        """
        if not self.show_source or self._src_user_sized:
            return
        sizes = self.vsplit.sizes()
        total = sum(sizes)
        if total <= 0:
            return  # not laid out yet; showEvent refits
        doc = self.source_browser.document()
        doc.setTextWidth(max(60, self.source_browser.viewport().width()))
        needed = int(doc.size().height()) + 20
        host_lay = self.vsplit.widget(0).layout()
        item = host_lay.itemAt(0)  # the "Source text" label
        if item is not None:
            needed += item.sizeHint().height() + host_lay.spacing()
        bottom_min = max(
            self.vsplit.widget(1).minimumSizeHint().height(), 200
        )
        top = max(60, min(needed, total - bottom_min))
        self.vsplit.setSizes([top, total - top])

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.show_source:
            QTimer.singleShot(0, self._fit_source)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.show_source:
            # width changes reflow the text, changing its height
            QTimer.singleShot(0, self._fit_source)

    def focus_front(self) -> None:
        self.front.setFocus()

    def _jump_box(self, step: int) -> None:
        """Ctrl+Tab: move the typing cursor down a box (Heading → Front
        → Back → Notes, then round to the Heading again);
        Ctrl+Shift+Tab goes up. Plain Tab still types a tab inside the
        Front, Back and Notes boxes."""
        boxes = [self.heading_edit, self.front, self.back, self.notes]
        focused = QApplication.focusWidget()
        current = focused if focused is self.heading_edit else self._target()
        if current not in boxes:
            self.front.setFocus()
            return
        boxes[(boxes.index(current) + step) % len(boxes)].setFocus()

    def _refocus_front(self) -> None:
        """Back to the Front box once an add has fully settled.

        add_card() already focuses it, but Anki redraws its own window
        after the add (mw.reset()), which can pull the keyboard away
        from this one; this runs after that, from the event loop."""
        try:
            window = self.window()
            if not window.isVisible():
                return  # a Use → window that closed itself after the add
            if not window.isActiveWindow():
                window.activateWindow()
            self.front.setFocus()
            self._sync_format_buttons(self.front)
        except RuntimeError:
            pass  # the window was deleted in the meantime

    def has_unsaved_text(self) -> bool:
        # the heading alone is no card (and a kept one is always there)
        return any(
            e.toPlainText().strip()
            for e in (self.front, self.back, self.notes)
        )

    def _keep_heading_toggled(self, on: bool) -> None:
        """Keep heading ticked: card windows opened later this session
        start with this heading; unticked, they start without one."""
        global _kept_heading
        _kept_heading = self.heading_edit.text() if on else None

    def _heading_edited(self, text: str) -> None:
        # only a window that keeps its heading updates the kept one -
        # another window's unkept heading (typed, or cleared after an
        # add) must not replace or drop it
        global _kept_heading
        if self.keep_heading_box.isChecked():
            _kept_heading = text

    # ---------------------------------------------------------- formatting

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.FocusIn and isinstance(obj, QTextEdit):
            self._active_edit = obj
            self._sync_format_buttons(obj)
        return super().eventFilter(obj, event)

    def _target(self) -> QTextEdit:
        w = QApplication.focusWidget()
        if isinstance(w, QTextEdit):
            return w
        return self._active_edit or self.front

    @staticmethod
    def _format_at_cursor(edit: QTextEdit) -> QTextCharFormat:
        """The format B / I / U act on: the first selected character's,
        or, with no selection, what typing at the cursor would get.

        Read from the document text itself, not from the cursor's
        current format - the cursor's format lags after an apply and
        reads the wrong side on a right-to-left selection, which made
        the second click fail to undo the first.
        """
        cursor = edit.textCursor()
        if cursor.hasSelection():
            probe = QTextCursor(cursor)
            probe.setPosition(
                min(cursor.anchor(), cursor.position()) + 1
            )
            return probe.charFormat()
        return edit.currentCharFormat()

    def _toggle_format(self, is_on, make_fmt) -> None:
        """Toggle a char format: on if it's off, OFF if it's already on."""
        e = self._target()
        cursor = e.textCursor()
        fmt = make_fmt(not is_on(self._format_at_cursor(e)))
        if cursor.hasSelection():
            cursor.mergeCharFormat(fmt)
        else:
            e.mergeCurrentCharFormat(fmt)
        e.setFocus()
        self._sync_format_buttons(e)

    def _edit_format_changed(self, edit: QTextEdit) -> None:
        # only the box being typed in drives the buttons (clearing the
        # other boxes after an add must not repaint them)
        if edit is (self._active_edit or self.front):
            self._sync_format_buttons(edit)

    def _sync_format_buttons(self, edit: QTextEdit | None = None) -> None:
        """Light up B / I / U for the styles in use at the cursor, so it
        is plain which ones the next keystroke (or a click) gets."""
        fmt = self._format_at_cursor(edit or self._active_edit or self.front)
        for btn, is_on in self._format_buttons:
            btn.setChecked(bool(is_on(fmt)))

    def _bold(self) -> None:
        def make(on: bool) -> QTextCharFormat:
            fmt = QTextCharFormat()
            fmt.setFontWeight(
                QFont.Weight.Bold if on else QFont.Weight.Normal
            )
            return fmt

        self._toggle_format(_is_bold, make)

    def _italic(self) -> None:
        def make(on: bool) -> QTextCharFormat:
            fmt = QTextCharFormat()
            fmt.setFontItalic(on)
            return fmt

        self._toggle_format(_is_italic, make)

    def _underline(self) -> None:
        def make(on: bool) -> QTextCharFormat:
            fmt = QTextCharFormat()
            fmt.setFontUnderline(on)
            return fmt

        self._toggle_format(_is_underline, make)

    def _size(self, value: str) -> None:
        e = self._target()
        try:
            e.setFontPointSize(float(value))
        except ValueError:
            pass
        e.setFocus()

    # ------------------------------------------------------------- actions

    def _copy_previous_snip(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            text = get_previous_snip_text()
        finally:
            QApplication.restoreOverrideCursor()
        if not text:
            tooltip(
                "No snip text available yet — snip a slide (or add its "
                "cards) first.",
                parent=self,
            )
            return
        cursor = self.front.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self.front.toPlainText().strip():
            cursor.insertText("\n")
        cursor.insertText(text)
        self.front.setTextCursor(cursor)
        self.front.setFocus()

    def add_card(self) -> None:
        for edit in (self.front, self.back, self.notes):
            _drop_trailing_empty_number(edit)
        front = _body_html(self.front)
        if not front:
            showWarning(
                "The front of the card is empty.",
                parent=self,
                title=ADDON_NAME,
            )
            return
        plain = (
            self.front.toPlainText().strip(),
            self.back.toPlainText().strip(),
            self.notes.toPlainText().strip(),
        )
        back_html = _body_html(self.back)
        notes_html = _body_html(self.notes)
        heading = " ".join(self.heading_edit.text().split())
        deck_id = self.deck_box.currentData()
        attach = bool(get_config().get("text_card_attach_source", True))
        src = self.source
        if not attach and not isinstance(src, str):
            # feature switched off: write no new slide images (ready
            # HTML - a redeploy keeping what the note already had - is
            # not a new image and survives the toggle)
            src = None
        src_text = (self.source_text or "").strip()
        source_text_html = ""
        # like the image above, text a redeployed note already carries
        # survives the feature toggle; only fresh adds respect it
        if src_text and (attach or self.replaces_note_id is not None):
            # highlight against the card AS ADDED (the user may have
            # corrected it since the suggestion), like the 🔎 trace
            try:
                source_text_html = notes_mod.source_trace_html(
                    plain[0], plain[1], plain[2], src_text
                )
            except Exception:
                source_text_html = ""  # a bonus; the card must go in
        note = notes_mod.add_text_note(
            mw.col, deck_id, front, back_html, notes_html, src,
            source_text=source_text_html, attach_source=attach,
            heading=_escape(heading),
        )
        source_html = note["Source"] if "Source" in note.keys() else ""
        replaces = getattr(self, "replaces_note_id", None)
        try:
            if replaces is not None:
                # redeploy: the new note is in; now retire the old one
                notes_mod.remove_note(mw.col, replaces)
                added_cards.replace(
                    replaces,
                    int(note.id),
                    deck_id,
                    front,
                    back_html,
                    notes_html,
                    plain[0],
                    source=source_html,
                    source_text=src_text,
                    heading=heading,
                )
                self.replaces_note_id = int(note.id)
            else:
                added_cards.record(
                    int(note.id), deck_id, front, back_html, notes_html,
                    plain[0], source=source_html, source_text=src_text,
                    heading=heading,
                )
        except Exception:
            pass  # the note was added; tracking it is best-effort
        mw.reset()
        self.added_any = True
        excluded = self.exclude_from_teaching()
        if replaces is None and self.teach_own and not excluded:
            # a card the student wrote themselves: the strongest style
            # signal there is (only NEW cards; a redeploy is an edit)
            try:
                lesson = {"front": plain[0], "back": plain[1]}
                if plain[2]:
                    lesson["notes"] = plain[2]
                qgen_feedback.record(
                    lesson, qgen_feedback.KEPT, own=self.teach_own
                )
            except Exception:
                pass
        if self.on_added is not None:
            try:
                self.on_added(*plain)
            except Exception:
                pass
        tooltip(
            "Card redeployed" if replaces is not None else "Card added",
            parent=self,
        )
        self.front.clear()
        self.back.clear()
        self.notes.clear()
        if not self.keep_heading_box.isChecked():
            self.heading_edit.clear()
        self.exclude_box.setChecked(False)  # one-off: back to teaching
        self.front.setFocus()
        QTimer.singleShot(0, self._refocus_front)

    def exclude_from_teaching(self) -> bool:
        """Is the "Exclude from LLM teaching" box ticked right now?"""
        try:
            return bool(self.exclude_box.isChecked())
        except Exception:
            return False


class SuggestionsPage(QWidget):
    """AI suggestions on top; the source text underneath.

    🔎 on a card highlights, inline in the source text below, the
    sentences the card (and separately its Notes line) most likely came
    from - yellow for question/answer, orange for notes.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._shown_state = None  # the prefetch whose cards are displayed
        self._shown_image = None  # SourceImage of the displayed snip
        self._busy = False
        self._doc_job = 0  # incremented to cancel a pasted-text run
        self._doc_running = False
        self._undo_stack: list = []  # (card, verdict|None, row index)
        self._batch_id = 0  # bumped when the row list is replaced
        self._current_source = ""
        self._picked: list = []  # (start, end, text) picked passages
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self.suggest_panel = QWidget(self)
        panel_lay = QVBoxLayout(self.suggest_panel)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        panel_lay.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.addWidget(QLabel("<b>✨ Suggested cards</b>", self))
        self.suggest_status = QLabel("", self)
        self.suggest_status.setStyleSheet("color:#8a8171;")
        title_row.addWidget(self.suggest_status, 1)
        title_row.addWidget(QLabel("Cards:", self))
        self.count_box = QComboBox(self)
        self.count_box.addItems([str(n) for n in range(1, 9)])
        try:
            configured = int(get_config().get("qgen_max_cards", 4) or 4)
        except Exception:
            configured = 4
        self.count_box.setCurrentText(str(min(max(configured, 1), 8)))
        self.count_box.setToolTip(
            "How many cards to ask for per slide (the AI may return "
            "fewer for thin slides). Takes effect from the next "
            "generation — press ↻ to redo the current one."
        )
        self.count_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        qconnect(self.count_box.currentTextChanged, self._count_changed)
        title_row.addWidget(self.count_box)
        self.undo_btn = QToolButton(self)
        self.undo_btn.setText("↶")
        self.undo_btn.setToolTip(
            "Undo the last Skip / ★ Great / ✗ Bad — bring the card "
            "back and forget the verdict"
        )
        self.undo_btn.setEnabled(False)
        qconnect(self.undo_btn.clicked, self._undo_verdict)
        title_row.addWidget(self.undo_btn)
        paste_btn = QPushButton("📄 Paste text…", self)
        paste_btn.setToolTip(
            "Paste a whole lesson or element text; cards are "
            "generated section by section and stream in above"
        )
        qconnect(paste_btn.clicked, self._open_paste_dialog)
        title_row.addWidget(paste_btn)
        self.regen_btn = QToolButton(self)
        self.regen_btn.setText("↻")
        self.regen_btn.setToolTip(
            "Regenerate suggestions from the current snip"
        )
        qconnect(self.regen_btn.clicked, self._regen_clicked)
        title_row.addWidget(self.regen_btn)
        panel_lay.addLayout(title_row)

        # on-demand card styles: each button writes another batch (the
        # Cards: count) from the current source and appends it
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        ask_lbl = QLabel("Ask for:", self)
        ask_lbl.setStyleSheet("color:#8a8171;")
        mode_row.addWidget(ask_lbl)
        self.mode_btns = {}
        for mode, text, tip in (
            (
                qgen.MODE_SCENARIOS,
                "🎭 Similar scenarios",
                "Write fresh one-or-two-sentence scenarios that turn on "
                "the same point of law as this text, each ending in a "
                "question; the answer gives the outcome and the rule. "
                "Ideal for a practice question and its explanation.",
            ),
            (
                qgen.MODE_PRINCIPLE,
                "⚖️ Principle, test or ratio",
                "Write cards that ask you to identify and state the "
                "legal rule, test or ratio decidendi this text applies "
                "— its name, elements and any exceptions.",
            ),
        ):
            btn = QPushButton(text, self)
            btn.setToolTip(
                tip + " Uses the Cards: count; with 🖍 picked passages, "
                "only those are used. New cards are added below the "
                "existing ones."
            )
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            qconnect(
                btn.clicked,
                lambda _=False, m=mode: self._generate_mode(m),
            )
            mode_row.addWidget(btn)
            self.mode_btns[mode] = btn
        mode_row.addStretch(1)
        panel_lay.addLayout(mode_row)

        # the student writes the front; the AI answers it from the source
        ask_row = QHBoxLayout()
        ask_row.setSpacing(6)
        q_lbl = QLabel("✍️ Your question:", self)
        q_lbl.setStyleSheet("color:#8a8171;")
        ask_row.addWidget(q_lbl)
        self.question_edit = _ReturnLineEdit(self)
        self.question_edit.setPlaceholderText(
            "Type the front of a card — the AI writes the back from "
            "the source text (Enter)"
        )
        self.question_edit.setClearButtonEnabled(True)
        qconnect(self.question_edit.returnPressed, self._answer_question)
        ask_row.addWidget(self.question_edit, 1)
        self.answer_btn = QPushButton("✨ Answer it", self)
        self.answer_btn.setToolTip(
            "Write the back of the card for the question you typed, "
            "from the source text (or from 🖍 picked passages). The "
            "card joins the list; Use → or ★ Great teaches the AI that "
            "questions like yours are what you want."
        )
        self.answer_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        qconnect(self.answer_btn.clicked, self._answer_question)
        ask_row.addWidget(self.answer_btn)
        panel_lay.addLayout(ask_row)
        self.suggest_scroll = QScrollArea(self)
        self.suggest_scroll.setWidgetResizable(True)
        self.suggest_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.suggest_scroll.setMinimumHeight(40)
        inner = QWidget(self)
        inner.setStyleSheet("background:transparent;")
        self.suggest_lay = QVBoxLayout(inner)
        self.suggest_lay.setContentsMargins(0, 0, 4, 0)
        self.suggest_lay.setSpacing(6)
        self.suggest_lay.addStretch(1)
        self.suggest_scroll.setWidget(inner)
        panel_lay.addWidget(self.suggest_scroll)

        # the source text lives directly below the suggestions
        source_host = QWidget(self)
        src_lay = QVBoxLayout(source_host)
        src_lay.setContentsMargins(0, 0, 0, 0)
        src_lay.setSpacing(4)
        self.source_legend = QLabel(
            "<b>📄 Source text</b> <span style='color:#8a8171'>— click "
            "🔎 on a card to highlight where it came from.</span>",
            self,
        )
        self.source_legend.setWordWrap(True)
        legend_row = QHBoxLayout()
        legend_row.addWidget(self.source_legend, 1)
        self.pick_btn = QToolButton(self)
        self.pick_btn.setText("🖍 Pick")
        self.pick_btn.setCheckable(True)
        self.pick_btn.setToolTip(
            "Pick sentences for the AI: turn this on, drag over each "
            "passage you want a card about (they stay marked), then "
            "press ✨ Make cards. Right-clicking a single selection "
            "works too."
        )
        qconnect(self.pick_btn.toggled, self._pick_mode_toggled)
        legend_row.addWidget(self.pick_btn)
        self.pick_count_box = QComboBox(self)
        self.pick_count_box.addItem("1 per pick")
        self.pick_count_box.addItems([str(n) for n in range(1, 9)])
        self.pick_count_box.setToolTip(
            "How many cards to make from the picked passages: "
            "'1 per pick' (default) writes one card per highlighted "
            "passage; a number writes that many cards in total across "
            "them."
        )
        self.pick_count_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pick_count_box.setVisible(False)
        legend_row.addWidget(self.pick_count_box)
        self.make_btn = QPushButton("✨ Make cards", self)
        self.make_btn.setToolTip(
            "Generate one card per picked passage — each card must "
            "teach exactly what its passage says"
        )
        self.make_btn.setVisible(False)
        self.make_btn.setEnabled(False)
        qconnect(self.make_btn.clicked, self._make_from_picks)
        legend_row.addWidget(self.make_btn)
        src_lay.addLayout(legend_row)
        self.source_browser = QTextBrowser(self)
        self.source_browser.setMinimumHeight(90)
        self.source_browser.setPlaceholderText(
            "Snip a slide or paste a lesson — its text appears here."
        )
        self.source_browser.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        qconnect(
            self.source_browser.customContextMenuRequested,
            self._source_menu,
        )
        self.source_browser.viewport().installEventFilter(self)
        src_lay.addWidget(self.source_browser)

        self.vsplit = QSplitter(Qt.Orientation.Vertical, self)
        self.vsplit.setHandleWidth(7)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.addWidget(self.suggest_panel)
        self.vsplit.addWidget(source_host)
        self.vsplit.setStretchFactor(0, 0)
        self.vsplit.setStretchFactor(1, 1)
        self._user_sized = False
        qconnect(self.vsplit.splitterMoved, self._splitter_dragged)
        outer.addWidget(self.vsplit, 1)
        self._set_suggest_status(
            "Snip a slide — suggestions appear here automatically."
        )

    # ------------------------------------------------------- source view

    def current_source(self) -> str:
        return self._current_source

    def set_snip_source(self, text: str, state=None, image=None) -> None:
        """Show a snip's text AND remember the snip image behind it.

        The text pane and the provenance image must always move
        together: cards are stamped with self._shown_image when their
        row is created, so a pane showing slide B's text while the
        image still points at slide A would write the wrong slide into
        a card's Source field. Callers that swap the displayed snip
        text must come through here, never set_source_text alone.
        """
        self.set_source_text(text)
        if not get_config().get("text_card_attach_source", True):
            image = None
        elif state is not None:
            image = _state_source_image(state)
        self._shown_image = image

    def set_source_text(self, text: str) -> None:
        """Show plain source text (no highlights) and remember it."""
        self._current_source = text or ""
        self._clear_picks()  # the marks' positions no longer apply
        paragraphs = [
            _escape(" ".join(p.split()))
            for p in re.split(r"\n\s*\n", self._current_source)
            if p.strip()
        ]
        self.source_browser.setHtml(
            "<div style='color:#3d3929;font-size:13px;'>%s</div>"
            % "<br><br>".join(paragraphs)
        )
        self.source_legend.setText(
            "<b>📄 Source text</b> <span style='color:#8a8171'>— click "
            "🔎 on a card to highlight where it came from.</span>"
        )

    def _show_card_source(self, card: dict) -> None:
        """🔎: highlight the card's origin inline in the browser below."""
        source = card.get("_source") or self._current_source
        if not source.strip():
            tooltip("No source text stored for this card.", parent=self)
            return
        self.pick_btn.setChecked(False)  # 🔎 rewrites the text below
        from . import qgen_trace

        body, matches, notes_matches = qgen_trace.highlight_html(
            card, source
        )
        # anchor the first highlight so the browser scrolls right to it
        first = body.find("<span")
        if first != -1:
            body = body[:first] + "<a name='hit'></a>" + body[first:]
        parts = []
        if matches:
            parts.append(
                "<span style='%s'>&nbsp;yellow&nbsp;</span> = "
                "question/answer" % qgen_trace.HIGHLIGHT_STYLE
            )
        else:
            parts.append(
                "<span style='color:#b3261e'>⚠ no close match for the "
                "question/answer — read with suspicion</span>"
            )
        if card.get("notes"):
            if notes_matches:
                parts.append(
                    "<span style='%s'>&nbsp;orange&nbsp;</span> = the "
                    "Notes line" % qgen_trace.NOTE_HIGHLIGHT_STYLE
                )
            else:
                parts.append(
                    "<span style='color:#b3261e'>⚠ NOTHING matches the "
                    "Notes line — likely invented (flag it with "
                    "⚠ Ref)</span>"
                )
        self.source_legend.setText(
            "<b>📄 Source of</b> “%s” <span style='color:#8a8171'>· "
            "%s</span>"
            % (_escape(card.get("front", ""))[:80], " · ".join(parts))
        )
        self.source_browser.setHtml(
            "<div style='color:#3d3929;font-size:13px;'>%s</div>" % body
        )
        self.source_browser.scrollToAnchor("hit")

    # --------------------------------------------------------- status/fit

    def _set_suggest_status(self, text: str) -> None:
        self.suggest_status.setText(text)

    def _splitter_dragged(self, *_args) -> None:
        # once the user drags the divider, stop auto-sizing this batch
        self._user_sized = True

    def _fit_suggestions_if_auto(self) -> None:
        if not self._user_sized:
            self._fit_suggestions()

    def _fit_suggestions(self) -> None:
        """Show every card without scrolling; the source pane shrinks."""
        sizes = self.vsplit.sizes()
        total = sum(sizes)
        if total <= 0:
            return  # not laid out yet (view not shown); showEvent refits
        inner = self.suggest_scroll.widget()
        if inner.layout() is not None:
            inner.layout().activate()
        needed = inner.sizeHint().height() + 6  # rows
        # plus every fixed row above the scroll area (the title row and
        # the "Ask for:" style buttons), each with its layout spacing
        panel_lay = self.suggest_panel.layout()
        for i in range(panel_lay.count()):
            item = panel_lay.itemAt(i)
            if item is None or item.widget() is self.suggest_scroll:
                continue
            needed += item.sizeHint().height() + panel_lay.spacing()
        bottom_min = 150  # keep a useful strip of source text visible
        top = max(60, min(needed, total - bottom_min))
        self.vsplit.setSizes([top, total - top])

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._fit_suggestions_if_auto)

    # -------------------------------------------- pasted-text generation

    # ------------------------------------------------- focused generation

    def eventFilter(self, obj, event):
        if (
            obj is self.source_browser.viewport()
            and event.type() == QEvent.Type.MouseButtonRelease
            and self.pick_btn.isChecked()
        ):
            # let Qt finalise the selection first, then capture it
            QTimer.singleShot(0, self._capture_pick)
        return super().eventFilter(obj, event)

    def _pick_mode_toggled(self, on: bool) -> None:
        if on and not self._current_source.strip():
            tooltip(
                "No source text yet — snip a slide first.", parent=self
            )
            self.pick_btn.setChecked(False)
            return
        if on:
            # start from clean text so the pick marks are unambiguous
            self.set_source_text(self._current_source)
        else:
            self._clear_picks()
        self.make_btn.setVisible(on)
        self.pick_count_box.setVisible(on)
        if on:
            self.pick_count_box.setCurrentIndex(0)  # back to 1 per pick
        self._update_pick_ui()

    def _capture_pick(self) -> None:
        cursor = self.source_browser.textCursor()
        text = " ".join(
            cursor.selectedText().replace(" ", " ").split()
        )
        if len(text) < 8:
            return  # a stray click, or too little to teach from
        span = (cursor.selectionStart(), cursor.selectionEnd())
        if any((s, e) == span for s, e, _ in self._picked):
            return
        self._picked.append((span[0], span[1], text))
        cursor.clearSelection()
        self.source_browser.setTextCursor(cursor)
        self._paint_picks()
        self._update_pick_ui()

    def _paint_picks(self) -> None:
        extras = []
        for start, end, _ in self._picked:
            sel = QTextEdit.ExtraSelection()
            cur = self.source_browser.textCursor()
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor = cur
            fmt = QTextCharFormat()
            fmt.setBackground(QColor("#cfe3ff"))
            sel.format = fmt
            extras.append(sel)
        self.source_browser.setExtraSelections(extras)

    def _clear_picks(self) -> None:
        self._picked = []
        try:
            self.source_browser.setExtraSelections([])
        except Exception:
            pass
        self._update_pick_ui()

    def _update_pick_ui(self) -> None:
        n = len(self._picked)
        self.make_btn.setEnabled(n > 0)
        self.make_btn.setText(
            "✨ Make cards (%d)" % n if n else "✨ Make cards"
        )

    def _make_from_picks(self) -> None:
        passages = [t for _, _, t in self._picked]
        chosen = self.pick_count_box.currentText()
        count = int(chosen) if chosen.isdigit() else None
        self.pick_btn.setChecked(False)  # exits pick mode, clears marks
        self._generate_focused(passages, count)

    def _source_menu(self, pos) -> None:
        menu = self.source_browser.createStandardContextMenu()
        sel = " ".join(
            self.source_browser.textCursor()
            .selectedText()
            .replace(" ", " ")
            .split()
        )
        if sel:
            menu.addSeparator()
            act = menu.addAction("✨ Make a card from this selection")
            qconnect(
                act.triggered,
                lambda _=False, s=sel: self._generate_focused([s]),
            )
            sub = menu.addMenu("✨ Make several cards from it…")
            for n in range(2, 9):
                sub_act = sub.addAction("%d cards" % n)
                qconnect(
                    sub_act.triggered,
                    lambda _=False, s=sel, n=n: self._generate_focused(
                        [s], n
                    ),
                )
        menu.exec(self.source_browser.viewport().mapToGlobal(pos))

    def _generate_focused(self, passages: list, count=None) -> None:
        """Cards about the passages only, appended to the suggestions.

        By default one card per passage; `count` asks for exactly that
        many cards in total instead."""
        passages = [p for p in passages if p.strip()]
        if not passages:
            return
        n = count or len(passages)
        self._append_batch(
            status="writing %d card%s for your highlighted text…"
            % (n, "" if n == 1 else "s"),
            label="Focused cards",
            empty_hint=(
                "The AI returned nothing for that selection — try a "
                "slightly longer passage."
            ),
            focus=passages,
            focus_cards=count,
        )

    def _generate_mode(self, mode: str) -> None:
        """A batch in a chosen style (🎭 scenarios / ⚖️ principle),
        appended to the suggestions.

        Works from the whole current source, or - when the student has
        🖍-picked passages - from those only; the Cards: count says
        how many either way. The picks are left in place so the other
        style button can be pressed for the same passages.
        """
        try:
            title = qgen.MODES[mode]["title"]
        except KeyError:
            return
        passages = [t for _, _, t in self._picked if t.strip()]
        config = self._config_with_count()
        n = int(config.get("qgen_max_cards", 4) or 4)
        kwargs = {"mode": mode}
        if passages:
            kwargs["focus"] = passages
            kwargs["focus_cards"] = n
        self._append_batch(
            status="writing %d %s%s…"
            % (n, title, " for your picked text" if passages else ""),
            label=title[:1].upper() + title[1:],
            empty_hint=(
                "The AI returned nothing in that style for this text — "
                "try again, or pick a passage that states a rule."
            ),
            config=config,
            **kwargs,
        )

    def _answer_question(self) -> None:
        """✍️: the student's own front, answered by the AI from the
        source (or the 🖍-picked passages), appended as a suggestion.

        The card is marked as the student's own question, so keeping
        it teaches the AI with the weight of a hand-written card.
        """
        question = " ".join(self.question_edit.text().split())
        if not question:
            tooltip("Type the front of the card first.", parent=self)
            self.question_edit.setFocus()
            return
        passages = [t for _, _, t in self._picked if t.strip()]
        kwargs = {}
        if passages:
            kwargs["focus"] = passages

        def work(source, config):
            return [qgen_bakeoff.answer(question, source, config, **kwargs)]

        def answered(cards) -> None:
            # the question is cleared only once its card is in the
            # list; on any failure it stays put, ready to retry or
            # rephrase
            if self.question_edit.text().strip() == question:
                self.question_edit.clear()

        self._append_batch(
            status="answering your question…",
            label="Your question",
            empty_hint=(
                "The source text does not seem to answer that question "
                "— rephrase it, or pick the passage the answer is in."
            ),
            work=work,
            on_success=answered,
        )

    def _append_batch(
        self,
        status: str,
        label: str,
        empty_hint: str,
        config=None,
        work=None,
        on_success=None,
        **kwargs,
    ) -> bool:
        """Generate extra cards from the current source in the
        background and append them to the list (the rows already shown
        stay). `kwargs` go to qgen_bakeoff.generate - or `work(source,
        config)` replaces that call entirely; `on_success(cards)` runs
        after the new rows are in. Returns whether a run started."""
        if self._busy or self._doc_running:
            tooltip("Still generating — one moment.", parent=self)
            return False
        source = self._current_source.strip()
        if not source:
            tooltip(
                "No source text yet — snip a slide first.", parent=self
            )
            return False
        if config is None:
            config = self._config_with_count()
        self._busy = True
        self._set_suggest_status(status)
        batch = self._batch_id
        # snapshot the provenance NOW, with the text the run uses: a
        # new snip landing mid-run moves _shown_image, and stamping at
        # completion time would cite the new slide for old-slide cards
        image = self._shown_image
        run = work

        def work():
            if run is not None:
                return run(source, config)
            return qgen_bakeoff.generate(source, config, **kwargs)

        def done(fut) -> None:
            if self._doc_running or self._batch_id != batch:
                # the list was replaced while generating (e.g. by a
                # pasted-lesson run, whose _busy this must not reset)
                return
            self._busy = False
            try:
                cards = fut.result()
            except qgen.EmptyReplyError:
                # the model answered "nothing here" - not a failure
                cards = []
            except Exception as exc:
                self._set_suggest_status("%s failed — retry" % label.lower())
                tooltip(
                    "%s: %s" % (label, exc), parent=self, period=6000
                )
                return
            self._set_suggest_status("")
            if not cards:
                tooltip(empty_hint, parent=self, period=6000)
                return
            for card in cards:
                card["_image"] = image
                self._add_card_row(card)
            QTimer.singleShot(0, self._fit_suggestions_if_auto)
            if on_success is not None:
                try:
                    on_success(cards)
                except Exception:
                    pass

        mw.taskman.run_in_background(work, done)
        return True

    def _count_changed(self, value: str) -> None:
        """Persist the Cards: selector; the next generation uses it."""
        try:
            count = int(value)
        except (TypeError, ValueError):
            return
        try:
            module = __name__.split(".")[0]
            user_cfg = mw.addonManager.getConfig(module) or {}
            user_cfg["qgen_max_cards"] = count
            mw.addonManager.writeConfig(module, user_cfg)
        except Exception:
            pass  # selector still shows the choice; config write failed

    def _regen_clicked(self) -> None:
        if self._doc_running:
            # the ↻ button reads ■ while a pasted-text run is going
            self._doc_job += 1  # workers see the change and bail
            self._doc_finish(self._doc_job, "stopped")
            return
        self.refresh_suggestions(force=True)

    def _open_paste_dialog(self) -> None:
        if self._busy or self._doc_running:
            tooltip("Still generating — one moment.", parent=self)
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(ADDON_NAME + " — Cards from pasted text")
        dlg.setMinimumSize(560, 420)
        dlg.setStyleSheet(_STYLE)
        cream_tooltips(dlg)
        lay = QVBoxLayout(dlg)
        info = QLabel(
            "Paste a whole lesson or element text below. It is split "
            "into sections and the cards stream in above as each "
            "section finishes — start reviewing them straight away.",
            dlg,
        )
        info.setWordWrap(True)
        lay.addWidget(info)
        edit = QPlainTextEdit(dlg)
        edit.setPlaceholderText("Paste the text here…")
        lay.addWidget(edit, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            dlg,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Generate cards"
        )
        qconnect(buttons.accepted, dlg.accept)
        qconnect(buttons.rejected, dlg.reject)
        lay.addWidget(buttons)
        edit.setFocus()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        text = edit.toPlainText().strip()
        if len(text) < 40:
            tooltip("Paste a longer piece of text first.", parent=self)
            return
        self._start_doc_job(text)

    def _config_with_count(self) -> dict:
        """get_config(), with the Cards: selector overriding the count
        (so the choice holds even if the config write failed)."""
        config = get_config()
        try:
            config["qgen_max_cards"] = int(self.count_box.currentText())
        except (TypeError, ValueError):
            pass
        return config

    def _start_doc_job(self, text: str) -> None:
        if self._doc_running:
            tooltip("Still generating — one moment.", parent=self)
            return
        # a snip generation in flight (it can start while the paste
        # dialog is open) is deliberately taken over rather than
        # refused - refusing here would discard the pasted text, while
        # the snip run's done() sees _doc_running/_batch_id change and
        # bails; ↻ can re-fetch that snip's cards later
        config = self._config_with_count()
        chunks = qgen_doc.split_into_chunks(text)
        if not chunks:
            tooltip("Nothing to work with in that text.", parent=self)
            return
        self._doc_job += 1
        job = self._doc_job
        self._doc_running = True
        self._busy = True  # blocks snip refreshes while this runs
        self._user_sized = False
        self._shown_image = None  # pasted text has no snip to cite
        self._clear_rows()
        self.set_source_text(text)
        self.regen_btn.setText("■")
        self.regen_btn.setToolTip("Stop generating")
        self._set_suggest_status("section 1/%d…" % len(chunks))

        def work():
            for i, chunk in enumerate(chunks):
                if self._doc_job != job:
                    return
                try:
                    cards = qgen_bakeoff.generate(
                        chunk, config, source="document"
                    )
                except qgen.EmptyReplyError:
                    cards = []  # a section with nothing card-worthy is fine
                except qgen.QGenError as exc:
                    mw.taskman.run_on_main(
                        lambda m=str(exc): self._doc_finish(
                            job, "failed — ↻ to retry", m
                        )
                    )
                    return
                mw.taskman.run_on_main(
                    lambda c=cards, done_count=i + 1: self._doc_progress(
                        job, c, done_count, len(chunks)
                    )
                )
            mw.taskman.run_on_main(lambda: self._doc_finish(job, ""))

        def done(future) -> None:
            try:
                future.result()
            except Exception as exc:
                self._doc_finish(job, "failed — ↻ to retry", str(exc))

        mw.taskman.run_in_background(work, done)

    def _doc_progress(
        self, job: int, cards: list, done_count: int, total: int
    ) -> None:
        if job != self._doc_job:
            return
        for card in cards:
            self._add_card_row(card)
        if done_count < total:
            self._set_suggest_status(
                "section %d/%d…" % (done_count + 1, total)
            )
        QTimer.singleShot(0, self._fit_suggestions_if_auto)

    def _doc_finish(
        self, job: int, status: str, detail: str | None = None
    ) -> None:
        # the job check keeps a stopped run's late "finished" callback
        # from marking a NEWLY started paste run as idle mid-stream
        if job != self._doc_job or not self._doc_running:
            return
        self._doc_running = False
        self._busy = False
        self.regen_btn.setText("↻")
        self.regen_btn.setToolTip(
            "Regenerate suggestions from the current snip"
        )
        self._set_suggest_status(status)
        # mark the current snip's prefetch as already shown so merely
        # toggling views doesn't clobber these results; a NEW snip (or ↻)
        # still takes the panel over
        self._shown_state = qgen_prefetch.current()
        if detail:
            tooltip("Card generation: %s" % detail, parent=self, period=6000)

    # ------------------------------------------------------ AI suggestions

    def refresh_suggestions(self, force: bool = False) -> None:
        """Show the pre-generated suggestions for the current snip.

        Generation starts when the snip is loaded (qgen_prefetch); this
        just displays the result - with a loading note while it's still
        in flight. Safe to call repeatedly: showing the same prefetch
        twice is a no-op unless force=True (the ↻ button), which
        regenerates from scratch.
        """
        if self._busy:
            return
        config = self._config_with_count()
        state = qgen_prefetch.current()
        if state is None and not force:
            return  # nothing snipped yet; keep the hint text
        if state is not None and state is self._shown_state and not force:
            return  # already showing (or loading) this snip's cards
        fallback_text = ""
        fallback_source = None  # SourceImage matching fallback_text
        if force and (state is None or not state.text.strip()):
            # OCR touches the canvas widget: main thread only
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                fallback_text, fallback_source = get_previous_snip()
            finally:
                QApplication.restoreOverrideCursor()
            if state is None and not fallback_text:
                self._set_suggest_status(
                    "no snip yet — snip a slide first"
                )
                return
        self._shown_state = state
        self._busy = True
        self._user_sized = False  # a fresh batch auto-sizes again
        self._clear_rows()
        batch = self._batch_id  # a pasted-lesson run bumps this
        self._set_suggest_status(
            "generating %s…" % qgen_providers.describe(config)
        )

        def work():
            # second value: did generation use the state's OWN text?
            # (False = the previous snip's remembered text - its cards
            # must not carry the current state's image as their source)
            emphasis = (getattr(state, "emphasis", None) or None) if state else None
            if force:
                text = (state.text if state else "").strip()
                used_state_text = bool(text)
                text = text or fallback_text
                if not text:
                    raise qgen.QGenError(
                        "No snip text available yet — snip a slide first."
                    )
                return (
                    qgen_bakeoff.generate(text, config, emphasis=emphasis),
                    used_state_text,
                )
            timeout = int(config.get("qgen_timeout_seconds") or 300) + 30
            try:
                return qgen_prefetch.wait_for_cards(state, timeout), True
            except qgen.QGenError:
                # e.g. Ollama wasn't running when the snip landed but is
                # now - retry live before giving up
                if state.text.strip():
                    return (
                        qgen_bakeoff.generate(
                            state.text, config, emphasis=emphasis
                        ),
                        True,
                    )
                raise

        def done(future) -> None:
            if self._doc_running or self._batch_id != batch:
                # a pasted-lesson run took the panel over mid-wait: its
                # text, image and rows must stay untouched (and _busy is
                # its now, so leave it alone; ↻ can refetch this snip)
                return
            self._busy = False
            try:
                cards, used_state_text = future.result()
            except Exception as exc:
                self._set_suggest_status("failed — ↻ to retry")
                tooltip("Suggestions: %s" % exc, parent=self, period=6000)
                return
            self._set_suggest_status("")
            # show the text the cards actually came from, paired with
            # the matching snip image (fallback text came from the live
            # canvas when fallback_source is set, from an older
            # remembered snip - so no image - otherwise)
            if used_state_text:
                self.set_snip_source(
                    (state.text if state else "").strip(), state=state
                )
            else:
                self.set_snip_source(fallback_text, image=fallback_source)
            for card in cards:
                self._add_card_row(card)
            QTimer.singleShot(0, self._fit_suggestions_if_auto)

        mw.taskman.run_in_background(work, done)

    def _clear_rows(self) -> None:
        self._batch_id += 1  # invalidates undo entries and Use-returns
        self._undo_stack.clear()
        self.undo_btn.setEnabled(False)
        while self.suggest_lay.count() > 1:
            item = self.suggest_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

    def _push_undo(
        self,
        row_card: dict,
        index: int,
        unrecord_card=None,
        tally: str | None = None,
        batch: int | None = None,
    ) -> None:
        """Remember how to reverse a verdict: which card comes back to
        the list, which feedback entry to forget, which tally to undo.

        `batch` is the list the verdict was given on. If a new snip has
        replaced that list since, nothing is remembered: ↶ on the new
        list must not bring back a card from the old one."""
        if batch is not None and batch != self._batch_id:
            return
        self._undo_stack.append((row_card, index, unrecord_card, tally))
        self.undo_btn.setEnabled(True)

    def _undo_verdict(self) -> None:
        if not self._undo_stack:
            return
        row_card, index, unrecord_card, tally = self._undo_stack.pop()
        self.undo_btn.setEnabled(bool(self._undo_stack))
        try:
            if unrecord_card is not None:
                qgen_feedback.unrecord(unrecord_card)
            if tally:
                qgen_bakeoff.tally(row_card, tally, undo=True)
        except Exception:
            pass
        self._add_card_row(row_card, index=index)
        QTimer.singleShot(0, self._fit_suggestions_if_auto)

    def _teach_correction(
        self, card: dict, corrected: dict, index: int, batch=None
    ) -> None:
        """Record the user's corrected card as the lesson (no card added).

        The model's original is recorded nowhere - its style was fine,
        so no negative example - but the correction counts as "fixed"
        against the generating model in the bake-off.
        """
        try:
            qgen_feedback.record(
                corrected, qgen_feedback.KEPT, own=card.get("_own")
            )
            qgen_bakeoff.tally(card, "fixed")
        except Exception:
            pass
        self._push_undo(
            card, index, unrecord_card=corrected, tally="fixed", batch=batch
        )
        tooltip(
            "Corrected version learned — future cards imitate yours.",
            parent=self,
        )

    def _open_fix_dialog(self, card: dict, index: int, batch=None) -> bool:
        """✎ Fix: edit the card's content purely to teach the AI.

        Returns True when a correction was saved (the row then clears).
        `batch` is the list the card was on (see _push_undo).
        """
        dlg = QDialog(self)
        dlg.setWindowTitle(ADDON_NAME + " — Correct this card")
        dlg.setMinimumSize(520, 420)
        dlg.setStyleSheet(_STYLE)
        cream_tooltips(dlg)
        lay = QVBoxLayout(dlg)
        info = QLabel(
            "Fix the content below (the style stays). Your corrected "
            "version is saved as an example for future generations — "
            "no flashcard is added.",
            dlg,
        )
        info.setWordWrap(True)
        lay.addWidget(info)
        edits = {}
        for key, label in (
            ("front", "Front"),
            ("back", "Back"),
            ("notes", "Notes (optional)"),
        ):
            lay.addWidget(QLabel("<b>%s</b>" % label, dlg))
            edit = QPlainTextEdit(dlg)
            edit.setPlainText(card.get(key, ""))
            edit.setMinimumHeight(56)
            lay.addWidget(edit, 1)
            edits[key] = edit
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            dlg,
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(
            "Teach corrected version"
        )
        qconnect(buttons.accepted, dlg.accept)
        qconnect(buttons.rejected, dlg.reject)
        lay.addWidget(buttons)
        edits["front"].setFocus()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        corrected = {
            "front": edits["front"].toPlainText().strip(),
            "back": edits["back"].toPlainText().strip(),
        }
        notes_value = edits["notes"].toPlainText().strip()
        if notes_value:
            corrected["notes"] = notes_value
        if not corrected["front"] or not corrected["back"]:
            tooltip("Front and Back can't be empty.", parent=self)
            return False
        if (
            corrected["front"] == card.get("front", "")
            and corrected["back"] == card.get("back", "")
            and notes_value == card.get("notes", "")
        ):
            tooltip(
                "No changes made — use ★ Great if the card is fine "
                "as-is.",
                parent=self,
            )
            return False
        self._teach_correction(card, corrected, index, batch=batch)
        return True

    def _add_suggestion_row(
        self,
        front: str,
        back: str,
        notes: str = "",
        index=None,
        model: str = "",
        warn: str = "",
    ) -> None:
        """Compatibility wrapper: build the card dict and add its row."""
        card = {"front": front, "back": back}
        if notes:
            card["notes"] = notes
        if model:
            card["_model"] = model
        if warn:
            card["_warn"] = warn
        self._add_card_row(card, index=index)

    def _add_card_row(self, source_card: dict, index=None) -> None:
        card = dict(source_card)
        # tie the card to the snip whose text it was generated from -
        # possibly "no snip" (None). The key is always materialised so
        # a row returned to the list later (undo, Use-window discard)
        # keeps the tie it was created with, even if the panel has
        # moved on to a different snip in the meantime.
        if "_image" not in card:
            card["_image"] = self._shown_image
        front = card.get("front", "")
        back = card.get("back", "")
        notes = card.get("notes", "")
        warn = card.get("_warn", "")
        row = QFrame(self)
        row.setStyleSheet(
            "QFrame{background:#ffffff;border:1px solid #e3dcd0;"
            "border-radius:8px;}"
        )
        row_lay = QHBoxLayout(row)
        row_lay.setContentsMargins(8, 6, 8, 6)
        body = "<b>Q:</b> %s<br><b>A:</b> %s" % (
            _escape(front),
            _escape(back),
        )
        if card.get("_own"):
            body = (
                "<span style='color:#8a8171;font-size:11px;'>✍️ your "
                "question · AI answer</span><br>" + body
            )
        if notes:
            body += (
                "<br><span style='color:#8a8272;font-size:11px;'>%s</span>"
                % _escape(notes)
            )
        if warn:
            body += (
                "<br><span style='color:#b3261e;font-size:11px;'>⚠ %s"
                "</span>" % _escape(warn)
            )
        text = QLabel(body, row)
        text.setWordWrap(True)
        # the preview text is selectable, so references etc. can be
        # copied out and checked against the source material
        text.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        row_lay.addWidget(text, 1)

        def row_index() -> int:
            return max(0, self.suggest_lay.indexOf(row))

        def remove_row() -> None:
            row.setParent(None)
            row.deleteLater()
            # shrink back to fit the remaining cards (unless hand-sized)
            QTimer.singleShot(0, self._fit_suggestions_if_auto)

        def use() -> None:
            try:
                qgen_feedback.record(
                    card, qgen_feedback.KEPT, own=card.get("_own")
                )
                qgen_bakeoff.tally(card, "use")
            except Exception:
                pass
            batch = self._batch_id
            index = row_index()

            def on_discard() -> None:
                # the Use window was closed without adding: the card
                # comes back, and the "kept" verdict is forgotten so a
                # ✗ Bad afterwards is what the learning loop remembers
                try:
                    qgen_feedback.unrecord(card)
                    qgen_bakeoff.tally(card, "use", undo=True)
                except Exception:
                    pass
                if self._batch_id == batch:
                    self._add_card_row(card, index=index)
                    QTimer.singleShot(0, self._fit_suggestions_if_auto)
                    tooltip(
                        "Card returned to the suggestions — no longer "
                        "counted as kept.",
                        parent=self,
                    )

            open_text_card_dialog(
                front_text=front,
                back_text=back,
                notes_text=notes,
                on_discard=on_discard,
                original_card=card,
            )
            remove_row()

        def skip() -> None:
            try:
                qgen_bakeoff.tally(card, "skip")
            except Exception:
                pass
            self._push_undo(card, row_index(), tally="skip")
            remove_row()

        def great() -> None:
            try:
                qgen_feedback.record(
                    card, qgen_feedback.KEPT, own=card.get("_own")
                )
                qgen_bakeoff.tally(card, "great")
            except Exception:
                pass
            self._push_undo(
                card, row_index(), unrecord_card=card, tally="great"
            )
            remove_row()

        def bad() -> None:
            try:
                qgen_feedback.record(card, qgen_feedback.BAD)
                qgen_bakeoff.tally(card, "bad")
            except Exception:
                pass
            self._push_undo(
                card, row_index(), unrecord_card=card, tally="bad"
            )
            remove_row()

        # ⚠ Ref and ✎ Fix wait on a modal box, but the clipboard still
        # reaches the Snip Occlusion window: a snip taken meanwhile
        # replaces the list and deletes its rows, this one included.
        # The verdict still counts; the gone row is left alone, and no
        # undo is kept for the old list (see _push_undo).

        def fix() -> None:
            batch = self._batch_id
            if self._open_fix_dialog(card, row_index(), batch=batch):
                if self._batch_id == batch:
                    remove_row()

        def fake_ref() -> None:
            batch = self._batch_id
            index = row_index()
            detected = qgen._citations(
                " ".join([notes or "", back, front])
            )
            value, ok = QInputDialog.getText(
                self,
                ADDON_NAME,
                "Which reference did it invent? Paste/edit the exact "
                "text — it will be stripped from all future cards:",
                text=detected[0] if detected else "",
            )
            if not ok or not value.strip():
                return
            try:
                qgen_feedback.record_phantom(value)
                qgen_feedback.record(card, qgen_feedback.BAD)
                qgen_bakeoff.tally(card, "bad")
            except Exception:
                pass
            if self._batch_id == batch:
                self._push_undo(
                    card, index, unrecord_card=card, tally="bad"
                )
                remove_row()
            tooltip(
                "Noted — that reference is now blocklisted and will be "
                "stripped from future suggestions.",
                parent=self,
            )

        def show_source() -> None:
            self._show_card_source(card)

        # buttons sit in a compact 2-wide, 3-tall grid so the card text
        # keeps most of the width even at half-screen
        grid = QGridLayout()
        grid.setSpacing(4)
        buttons = [
            (
                "Use →",
                "Open this card in its own window to tweak and add — and "
                "teach the AI to write more like this",
                use,
                "",
            ),
            (
                "Skip",
                "Discard — you just don't want this card (teaches the AI "
                "nothing)",
                skip,
                "",
            ),
            (
                "★ Great",
                "Not using this card, but it's well written — teach the "
                "AI to write more like this",
                great,
                "color:#2e7d32;",
            ),
            (
                "✗ Bad",
                "Discard — this card is badly written; teach the AI to "
                "write less like this",
                bad,
                "color:#b3261e;",
            ),
            (
                "⚠ Ref",
                "It invented a reference (case, statute, year…) — tell "
                "me which, and it will be stripped from every future "
                "card. Also counts as Bad for the learning loop.",
                fake_ref,
                "color:#b3261e;",
            ),
            (
                "✎ Fix",
                "The style is right but the content is wrong — correct "
                "it, and the AI learns YOUR version instead. No "
                "flashcard is added.",
                fix,
                "color:#8a5a00;",
            ),
        ]
        if card.get("_source"):
            buttons.append(
                (
                    "🔎",
                    "Highlight, in the source text below, the sentences "
                    "this card most likely came from",
                    show_source,
                    "",
                )
            )
        for i, (label, tip, cb, style) in enumerate(buttons):
            btn = QPushButton(label, row)
            btn.setToolTip(tip)
            css = "QPushButton{padding:4px 8px;%s}" % style
            btn.setStyleSheet(css)
            qconnect(btn.clicked, lambda _=False, c=cb: c())
            grid.addWidget(btn, i // 2, i % 2)
        row_lay.addLayout(grid)
        row_lay.setAlignment(grid, Qt.AlignmentFlag.AlignTop)
        last = self.suggest_lay.count() - 1  # keep the stretch at the end
        if index is None or not (0 <= index < last):
            index = last
        self.suggest_lay.insertWidget(index, row)


class PoppedTextEditor(QDialog):
    """The Suggested Cards page in its own window.

    For side-by-side work: snap this to one half of the screen and the
    source material to the other, and check the suggested cards'
    references against it while reviewing.
    """

    def __init__(self, parent=None):
        super().__init__(parent or mw)
        self.setWindowTitle(ADDON_NAME + " — Suggested Cards")
        self.setMinimumSize(520, 560)
        self.resize(680, 880)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.setStyleSheet(_STYLE)
        cream_tooltips(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        self.panel = SuggestionsPage(self)
        lay.addWidget(self.panel)


_GEOM_KEY = "snipOcclusionTextCard"  # remembered size and position
_DEFAULT_SIZE = (660, 520)  # the fields + added cards, first time only
_STAY_ON_TOP_KEY = "text_card_stay_on_top"
_SHOW_ADDED_KEY = "text_card_show_added"
_ADDED_WIDTH = 210  # the added-cards column until you drag it


def _write_user_config(**changes) -> None:
    """Persist a few keys into the add-on's user config, best-effort."""
    try:
        module = __name__.split(".")[0]
        user_cfg = mw.addonManager.getConfig(module) or {}
        user_cfg.update(changes)
        mw.addonManager.writeConfig(module, user_cfg)
    except Exception:
        pass


class TextCardDialog(QDialog):
    """Standalone window with just the card fields (no suggestions).

    Built to sit BESIDE your notes: it is its own top-level window
    (not owned by Anki's main window, so it neither hides when Anki is
    minimised nor has to stay above it), it can be shrunk to a small
    box, it remembers its size and position, and 📌 keeps it above
    every other application while you read.

    📌 also decides what happens once a card is added from a window
    that "Use →" opened for an AI suggestion: pinned, the window stays
    put with cleared fields, ready for the next card; unpinned, it
    closes itself the moment the card is in, leaving only the "Card
    added" notice. The setting is remembered either way. The blank
    Ctrl+Shift+T window is for writing card after card, so it always
    stays open.

    On the right, the session's added cards (the same tray as the main
    window's sidebar): click one to fix and redeploy it, or delete it.
    The ⟩ handle tucks the list away - the window narrows by its width,
    back to the small box - and ⟨ brings it back; remembered.
    """

    def __init__(
        self,
        parent=None,
        front_text: str = "",
        back_text: str = "",
        notes_text: str = "",
        on_discard=None,
        original_card=None,
    ):
        # deliberately parentless: an owned window follows the owner
        # (minimises with Anki on Windows, always floats above it) and
        # cannot be parked next to another program's window
        super().__init__(None)
        self._on_discard = on_discard
        # opened by "Use →" for an AI suggestion (rather than the blank
        # Ctrl+Shift+T window): may close itself after the add, below
        self._from_suggestion = bool(original_card)
        self._learn_corrected = None  # one-shot learning hook, see below
        self.setWindowTitle(ADDON_NAME + " — Text Card")
        # the width minimum comes from the layout, so it follows the
        # added-cards list in and out (about 410 px without it)
        self.setMinimumHeight(360)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.setStyleSheet(_STYLE)
        cream_tooltips(self)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)

        # fields on the left, added cards on the right; the divider
        # drags, and the thin handle beside it tucks the list away
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setHandleWidth(7)
        self.splitter.setChildrenCollapsible(False)
        lay.addWidget(self.splitter)
        fields_host = QWidget(self)
        fields_lay = QHBoxLayout(fields_host)
        fields_lay.setContentsMargins(0, 0, 0, 0)
        fields_lay.setSpacing(4)
        self.panel = TextCardPanel(
            self, show_source=False, standalone_shortcuts=True
        )
        # compact minimums so the box can be small next to the notes
        self.panel.front.setMinimumHeight(48)
        self.panel.back.setMinimumHeight(56)
        self.panel.notes.setMinimumHeight(32)
        fields_lay.addWidget(self.panel, 1)
        self.added_btn = QToolButton(self)
        self.added_btn.setToolTip(
            "Hide / show the cards added this session (drag the divider "
            "to resize them)"
        )
        self.added_btn.setFixedWidth(18)
        self.added_btn.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding
        )
        self.added_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.added_btn.setStyleSheet(
            "QToolButton{border:none;background:#f2ece1;border-radius:4px;"
            "padding:0;}QToolButton:hover{background:#e8dfd0;}"
        )
        qconnect(self.added_btn.clicked, self._toggle_added_list)
        fields_lay.addWidget(self.added_btn)
        self.splitter.addWidget(fields_host)
        self.added_list = AddedCardsList(self)
        self.added_list.setMinimumWidth(150)
        self.added_list.open_added_handler = self._open_added_card
        self.splitter.addWidget(self.added_list)
        # a wider window goes to the fields; the list keeps its width
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self._added_width = _ADDED_WIDTH
        self._shown_once = False
        self.pin_btn = QToolButton(self)
        self.pin_btn.setText("📌 Stay on top")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pin_btn.setToolTip(
            "Keep this window above every other program, so it stays "
            "visible beside your notes while you read. Unticked, a "
            "window opened with Use → closes itself as soon as the card "
            "is added. Remembered for next time."
        )
        self.panel.deck_row.addWidget(self.pin_btn)
        on_top = bool(get_config().get(_STAY_ON_TOP_KEY, True))
        self.pin_btn.setChecked(on_top)
        self._apply_stay_on_top(on_top)
        qconnect(self.pin_btn.toggled, self._pin_toggled)
        self._restore_geometry()
        show_added = bool(get_config().get(_SHOW_ADDED_KEY, True))
        self.added_list.setVisible(show_added)
        self.added_btn.setText("⟩" if show_added else "⟨")
        self.layout().activate()
        self.splitter.setSizes([
            self.splitter.width() - self.splitter.handleWidth()
            - _ADDED_WIDTH,
            _ADDED_WIDTH,
        ])
        if front_text:
            self.panel.front.insertPlainText(front_text)
        if back_text:
            self.panel.back.insertPlainText(back_text)
        if notes_text:
            self.panel.notes.insertPlainText(notes_text)
        if front_text or back_text:
            self.panel.back.setFocus()
        else:
            self.panel.focus_front()
        if original_card:
            # the suggested card remembers the snip it came from (the
            # note's Source field then carries the full slide) and the
            # source text it was generated from (highlighted into the
            # Source Text field at add time)
            self.panel.source = original_card.get("_image")
            self.panel.source_text = original_card.get("_source") or ""
            # the learning loop should remember the card AS ADDED, not
            # as suggested: if the user corrects wrong content before
            # adding, the corrected version replaces the original in
            # the kept-examples store. "Use →" already recorded the
            # original, so the panel's own learning stays off here.
            self.panel.teach_own = None
            orig = dict(original_card)

            def learn_corrected(front, back, notes) -> None:
                # if the window stays open after the add, any further
                # card typed into it is the student's own, from scratch
                self.panel.teach_own = qgen_feedback.OWN_FULL
                if self.panel.exclude_from_teaching():
                    # a one-off: forget what "Use →" recorded, learn
                    # nothing from the added card
                    try:
                        qgen_feedback.unrecord(orig)
                    except Exception:
                        pass
                    return
                edited = {"front": front, "back": back}
                if notes:
                    edited["notes"] = notes
                if (
                    edited["front"] == orig.get("front", "")
                    and edited["back"] == orig.get("back", "")
                    and notes == orig.get("notes", "")
                ):
                    return  # unchanged - the original example stands
                try:
                    qgen_feedback.unrecord(orig)
                    qgen_feedback.record(
                        edited, qgen_feedback.KEPT, own=orig.get("_own")
                    )
                except Exception:
                    pass

            self._learn_corrected = learn_corrected
        self.panel.on_added = self._card_added

    # ------------------------------------------------- window behaviour

    def auto_closes(self) -> bool:
        """Will this window close itself once a card has been added?

        Only a window "Use →" opened for a suggestion, and only while
        📌 Stay on top is unticked: pinned, it stays beside the notes
        for the next card, like the hand-written one always does.
        """
        return self._from_suggestion and not self.pin_btn.isChecked()

    def _card_added(self, front: str, back: str, notes: str) -> None:
        """After add_card() succeeded: teach the AI, then maybe leave."""
        learn, self._learn_corrected = self._learn_corrected, None
        if learn is not None:  # first add only
            try:
                learn(front, back, notes)
            except Exception:
                pass
        if self.auto_closes():
            # not this instant: add_card() has still to show its "Card
            # added" notice and clear the fields (closing before the
            # clear would ask "discard the unsaved card?"). The notice
            # is its own little window, so it outlives this one.
            QTimer.singleShot(0, self.close)

    def _open_added_card(self, note_id: int) -> None:
        # owned by this window, so it opens above it even when 📌 keeps
        # this one on top of everything
        open_added_card_editor(note_id, parent=self)

    def _toggle_added_list(self) -> None:
        show = self.added_list.isHidden()
        self._show_added_list(show)
        _write_user_config(**{_SHOW_ADDED_KEY: show})

    def _show_added_list(self, show: bool) -> None:
        """Show or tuck away the added cards, widening or narrowing the
        window by the list's width so the fields keep theirs."""
        if show == (not self.added_list.isHidden()):
            return
        geo = self.geometry()
        if not show:
            self._added_width = self.added_list.width()  # as dragged
        delta = self._added_width + self.splitter.handleWidth()
        self.added_btn.setText("⟩" if show else "⟨")
        self.added_list.setVisible(show)
        # take the change in now rather than from the event queue, so
        # the window's minimum width is already right for the resize
        QApplication.sendPostedEvents(
            self.splitter, QEvent.Type.LayoutRequest
        )
        self.layout().activate()
        if self.isMaximized() or self.isFullScreen():
            return  # the splitter re-divides the fixed width itself
        # the list comes back at its last width (the splitter keeps it
        # and gives any extra window width to the fields)
        new_w = geo.width() + (delta if show else -delta)
        x = self._on_screen_x(geo.x(), new_w)
        self.setGeometry(x, geo.y(), new_w, geo.height())

    def _on_screen_x(self, x: int, width: int) -> int:
        """x, moved left as far as `width` needs to stay on screen."""
        screen = self.screen()
        if screen is None:
            return x
        avail = screen.availableGeometry()
        right = avail.x() + avail.width()
        return max(avail.x(), right - width) if x + width > right else x

    def _settle_on_screen(self) -> None:
        # a size saved before the list existed opens widened to fit it
        # (the layout's minimum), which may hang off a screen edge the
        # window was parked against
        geo = self.geometry()
        x = self._on_screen_x(geo.x(), geo.width())
        if x != geo.x():
            self.setGeometry(x, geo.y(), geo.width(), geo.height())

    def _apply_stay_on_top(self, on: bool) -> None:
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        if was_visible:
            self.show()  # changing flags recreates the native window

    def _pin_toggled(self, on: bool) -> None:
        self._apply_stay_on_top(on)
        _write_user_config(**{_STAY_ON_TOP_KEY: bool(on)})

    def _restore_geometry(self) -> None:
        """Reopen where it was last parked (per Anki profile)."""
        try:
            from aqt.utils import restoreGeom

            try:
                restoreGeom(self, _GEOM_KEY, default_size=_DEFAULT_SIZE)
            except TypeError:  # older Anki: no default_size parameter
                self.resize(*_DEFAULT_SIZE)
                restoreGeom(self, _GEOM_KEY)
        except Exception:
            self.resize(*_DEFAULT_SIZE)

    def _save_geometry(self) -> None:
        try:
            from aqt.utils import saveGeom

            saveGeom(self, _GEOM_KEY)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            QTimer.singleShot(0, self._settle_on_screen)

    def hideEvent(self, event) -> None:
        # covers close, minimise-then-quit and Anki shutting the
        # window itself - the last position always wins
        self._save_geometry()
        super().hideEvent(event)

    def reject(self) -> None:
        # Esc ends up here. Since Qt 6.3 reject() hides a dialog without
        # a close event, which would skip closeEvent below: no "discard
        # the unsaved card?" prompt, a Use → card never handed back, and
        # the closed window left listening (and so never freed). Close
        # it like the X button instead; closeEvent can still say no.
        # (No return value: PyQt rejects one from reject().)
        self.close()

    def closeEvent(self, event) -> None:
        if self.panel.has_unsaved_text():
            resp = QMessageBox.question(
                self,
                ADDON_NAME,
                "Close and discard the unsaved card?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if resp != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        event.accept()
        # a closed window is never reopened (a new one is made), so its
        # list stops listening - else every closed window lives on,
        # rebuilding its hidden list on each add
        added_cards.remove_listener(self.added_list.refresh)
        # closed without ever adding: hand the card back to the caller
        # (the suggestions panel restores it and forgets the verdict)
        if self._on_discard is not None and not self.panel.added_any:
            try:
                self._on_discard()
            except Exception:
                pass


def open_text_card_dialog(
    front_text: str = "",
    back_text: str = "",
    notes_text: str = "",
    on_discard=None,
    original_card=None,
) -> None:
    if mw.col is None:
        showWarning("Open a profile first.", title=ADDON_NAME)
        return
    if not front_text and not back_text:
        # the plain dialog is a singleton; prefilled ones (from AI
        # suggestions) each open their own window
        existing = getattr(mw, "_snip_occlusion_text_dialog", None)
        if is_showing(existing):
            existing.raise_()
            existing.activateWindow()
            return
    dlg = TextCardDialog(
        mw,
        front_text=front_text,
        back_text=back_text,
        notes_text=notes_text,
        on_discard=on_discard,
        original_card=original_card,
    )
    if not front_text and not back_text:
        mw._snip_occlusion_text_dialog = dlg  # keep a reference (GC gotcha)
    else:
        refs = getattr(mw, "_snip_occlusion_text_dialogs", None)
        if refs is None:
            refs = mw._snip_occlusion_text_dialogs = []
        refs[:] = [d for d in refs if is_showing(d)]
        refs.append(dlg)
    dlg.show()


class AddedCardDialog(QDialog):
    """Review a card added this session: fix it and redeploy, or delete.

    Redeploy adds the corrected note first, then removes the old one -
    "delete and release a new one in its place" - so a failure can
    never lose the card. The registry entry then tracks the new note.
    """

    def __init__(self, entry: dict, parent=None):
        super().__init__(parent or mw)
        # Qt deletes this window along with its owner. A text card
        # window is parentless, so it lasts only while Python holds
        # it, and a closed one is let go when the next one opens.
        # Holding it here keeps it, and so this window, alive for as
        # long as this one is open. Otherwise reopening Ctrl+Shift+T
        # would wipe out a half-done fix.
        self._opener = parent
        self.entry = entry
        self.setWindowTitle(ADDON_NAME + " — Added card")
        self.setMinimumSize(560, 600)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.setStyleSheet(_STYLE)
        cream_tooltips(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        info = QLabel(
            "This card is already in your deck. Edit it and press "
            "Redeploy to swap in the corrected version, or delete it.",
            self,
        )
        info.setWordWrap(True)
        info.setStyleSheet("color:#8a8171;")
        lay.addWidget(info)
        self.panel = TextCardPanel(
            self,
            show_source=False,
            standalone_shortcuts=True,
            share_heading=False,
        )
        lay.addWidget(self.panel)
        self.panel.heading_edit.setText(entry.get("heading", ""))
        self.panel.front.setHtml(entry.get("front", ""))
        self.panel.back.setHtml(entry.get("back", ""))
        self.panel.notes.setHtml(entry.get("notes", ""))
        # a redeploy keeps the original note's source snip (the media
        # file already exists; its HTML is reused verbatim) and its
        # source text (re-highlighted against the corrected card)
        self.panel.source = entry.get("source") or None
        self.panel.source_text = entry.get("source_text") or ""
        i = self.panel.deck_box.findData(entry.get("deck_id"))
        if i >= 0:
            self.panel.deck_box.setCurrentIndex(i)
        self.panel.replaces_note_id = entry["note_id"]
        self.panel.teach_own = None  # an edit of an existing card
        self.panel.exclude_box.setVisible(False)
        self.panel.add_btn.setText("Redeploy")
        self.panel.add_btn.setToolTip(
            "Replace the card in your deck with this corrected version "
            "(the old one is deleted)"
        )
        self.panel.on_added = lambda *a: self.accept()
        delete_btn = QPushButton("🗑 Delete card", self)
        delete_btn.setStyleSheet("QPushButton{color:#b3261e;}")
        delete_btn.setToolTip(
            "Remove this card from your deck entirely"
        )
        qconnect(delete_btn.clicked, self._delete_card)
        lay.addWidget(delete_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.panel.focus_front()

    def _delete_card(self) -> None:
        resp = QMessageBox.question(
            self,
            ADDON_NAME,
            "Delete this card from your deck?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if resp != QMessageBox.StandardButton.Yes:
            return
        try:
            notes_mod.remove_note(mw.col, self.entry["note_id"])
            mw.reset()
        except Exception as exc:
            showWarning(
                "Could not delete the card: %s" % exc,
                parent=self,
                title=ADDON_NAME,
            )
            return
        added_cards.forget(self.entry["note_id"])
        tooltip("Card deleted.", parent=self.parentWidget() or self)
        self.accept()


def open_added_card_editor(note_id: int, parent=None) -> None:
    entry = added_cards.get(note_id)
    if entry is None:
        return
    if mw.col is None:
        showWarning("Open a profile first.", title=ADDON_NAME)
        return
    dlg = AddedCardDialog(entry, parent=parent)
    refs = getattr(mw, "_snip_occlusion_added_dialogs", None)
    if refs is None:
        refs = mw._snip_occlusion_added_dialogs = []
    # a closed fix window may already be gone (deleted along with the
    # window it was opened from), so ask safely
    refs[:] = [d for d in refs if is_showing(d)]
    refs.append(dlg)
    dlg.show()
