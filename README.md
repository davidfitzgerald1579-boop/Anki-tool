# Snip Occlusion

**Clipboard-first image occlusion for Anki, built for studying from slide decks
(BPP Adapt, PowerPoint, any presentation you can screenshot).**

Snip a slide → it lands in the editor automatically → draw boxes over the
facts you need to recall → erase the irrelevant text → one click adds the
cards.

![The editor](docs/editor.png)

*The editor: opaque masks (groups share a bold outline colour), a selected
box (blue outline with a white halo; resize handles appear on hover), a
cover-up box (grey dashed outline) that has erased a line of irrelevant
text by filling it with the slide's background colour, and a snip patch
(blue dashed outline) — a pixel-perfect cutout of that erased sentence,
parked outside the slide while rearranging.*

## Why this exists

[Image Occlusion Enhanced](https://github.com/glutanimate/image-occlusion-enhanced)
is brilliant, but day-to-day slide studying runs into a few walls. Snip
Occlusion keeps everything that works and fixes what doesn't:

| Kept from IOE | Fixed in Snip Occlusion |
| --- | --- |
| Clipboard image auto-loads when the editor opens | **Grouping is by explicit selection, not position** — shift-click any combination of boxes and press **G**. A box sandwiched between two grouped boxes stays independent. |
| Click-and-drag occlusion boxes | **Shift-click never moves a shape.** It only toggles selection, and no shape moves until the cursor travels a threshold (default 5 px, configurable) — so building up a selection can't nudge your boxes. |
| "Hide All, Guess One" and "Hide One, Guess One" card generation | **Dragging one shape moves only that shape**, even when several are selected. Hold **Ctrl** while dragging to move the whole selection deliberately. |
| Grouped shapes hidden/revealed together | **A cover-up (text eraser) tool**: draw a box over irrelevant slide text and it is filled with the slide's auto-detected majority colour, then baked into the image when cards are created. Right-click a cover-up box to sample the local background instead (for text on coloured callouts) or pick any colour. |
| | **A snip-patch tool**: cut out the one sentence you want to *keep* as a movable, pixel-perfect patch — drag it aside, cover up the rest of the paragraph, drag it back on top. Patches are copied from the original image with no rescaling, so there is zero quality loss. |
| | **Searchable image cards (OCR)**: when cards are added, the text on the image is read (Windows' built-in OCR, or Tesseract) and stored invisibly in a "Search Text" field, so Anki's browser and deck-search add-ons can find them. A "Text preview" button shows what was read; an `ocr_corrections` config map fixes recurring misreads permanently. |
| | **A new-card queue**: spin a sentence off to its own card — drag a snip patch off the canvas onto a queued card (or right-click → "Send to new card"). Multiple snips stack on a background matching the slide colour; queued cards load into the editor for masking after you add the current slide's cards. |
| | **A highlighter (H)**: perfectly straight highlight bands, drawn and edited exactly like boxes, painted in multiply mode so text stays readable underneath. Right-click for colours. Baked into the image, never a card. |
| | **Double-click word occlusion**: double-click any word to occlude exactly that word (hyphenated words count as one) — the box covers it fully and never touches neighbours. Dragging its side handles snaps whole-word-by-whole-word. Pixel analysis, no OCR. |
| | **Copy/paste boxes**: Ctrl+C / Ctrl+V duplicates selected shapes beside the originals, never overlapping; repeated pastes chain sideways. |

Plus editor quality-of-life: a left-hand toolbar, fully opaque masks, the
image always fits the window (until you zoom yourself), smooth high-quality
image display at any zoom, resize handles that appear only on hover, and a
maximizable window with **F11** full-screen for precise editing.

## How the cards look

| Hide All, Guess One — question | — answer |
| --- | --- |
| ![front](docs/front_hag1.png) | ![back](docs/back_hag1.png) |

The red boxes are the target group (note they skip the yellow box between
them). On the answer the target is revealed with a dashed outline; other
masks stay in place and can be clicked to peek underneath.

| Hide One, Guess One — question | — answer |
| --- | --- |
| ![front](docs/front_hog1.png) | ![back](docs/back_hog1.png) |

Cards are rendered with plain HTML/CSS/JS positioned by percentages, so they
scale to any window and **review correctly on AnkiDroid and AnkiMobile with
no add-on installed on the device**.

## Install

Requires Anki 2.1.50 or later (tested against Anki 26.08, works on both Qt5
and Qt6 builds — all Qt imports go through `aqt.qt`).

**From the packaged file:**

1. `python3 tools/build_ankiaddon.py` (or download `snip_occlusion.ankiaddon`
   from the CI artifacts).
2. In Anki: Tools → Add-ons → Install from file… → pick the `.ankiaddon`.
3. Restart Anki.

**For development:** copy (or symlink) the `snip_occlusion/` folder into your
Anki add-ons folder (Tools → Add-ons → View Files) and restart Anki.

## Workflow

1. In Anki, press **Ctrl+Shift+O** (or Tools → Snip Occlusion).
2. Snip your slide (**Win+Shift+S** on Windows). The image appears in the
   editor automatically. If you snip again mid-edit, the
   "Load new snip" button lights up instead of interrupting you.
3. Draw:
   - **R** — rectangle mask. Click-drag to draw.
   - **C** — cover-up box: erases slide text by covering it with the
     background colour. Never becomes a card — it permanently edits the
     image.
   - **P** — snip patch: cut out a sentence you want to keep, drag it
     aside, cover-up the paragraph it came from, then drag it back over
     the covered area. Right-click a patch to snap it back to where it
     was cut from.
   - **S** — back to select.
4. Group facts that should be revealed together: shift-click each box
   (anywhere on the slide, in any order), press **G**. Boxes in the same
   group share a bold outline colour. **U** ungroups.
5. Pick a deck, tags, header/footer, and a mode:
   - **Hide All, Guess One** — everything masked, target highlighted.
   - **Hide One, Guess One** — only the target masked.
6. **Add Cards** (or Ctrl+Enter). One card per group (ungrouped boxes are
   their own cards). The workspace clears, ready for the next snip.

### All shortcuts

| Keys | Action |
| --- | --- |
| S / R / H / C / P | Select / Rectangle / Highlighter / Cover-up / Snip patch |
| Double-click a word | Occlude that word — or highlight it, in the Highlighter tool |
| Ctrl+C / Ctrl+V | Copy selected shapes / paste beside them |
| T | See-through mode: outlines only, text visible underneath |
| Right-click a box | Peek underneath just that box (and group/colour options) |
| Click | Select a shape |
| Shift+click | Add/remove shape from selection (never moves it) |
| Drag on empty area | Rubber-band select |
| Drag a shape | Move **only that shape** |
| Ctrl+drag | Move all selected shapes |
| Arrows / Shift+arrows | Nudge 1 px / 10 px |
| G / U | Group / ungroup selection |
| Del | Delete selection |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+wheel, +/-, F | Zoom, fit |
| Middle-drag | Pan |
| F11 | Full screen |
| Ctrl+Enter | Add cards |

**Editing existing cards:** open the card in Anki's editor (Browse, or
Edit during review) and click the **✂** button — the slide reopens with
all its boxes and groups for reworking; Save Changes updates every card
sharing that slide, adds cards for new boxes, and asks before deleting
cards whose boxes were removed.

**AI-suggested cards:** in the text card dialog, "✨ Suggest cards"
drafts Q/A pairs from your last snip's OCR text using an
**open-source AI model**. **No download needed:** the quickest way is
a free [Groq](https://console.groq.com/keys) account (no card) —
paste the key into ⚙ Settings → "A hosted service", press Test
connection, and cards arrive in a second or two. Groq's free tier
covers over a hundred slides a day; beyond that you pay Groq a
fraction of a cent per slide. OpenRouter, Together, Hugging Face,
Ollama Cloud and others are offered the same way. Choosing a hosted
service means the slide *text* (never the image) is sent to it, and
the Settings window says so next to the option.
**Have Claude API credits?** Pick "Anthropic (Claude)" in the same list,
paste your Claude API key, and choose the model (Opus, Sonnet or
Haiku), how hard it thinks (effort), a cap on each reply and an
optional monthly budget; the window shows this month's tokens and
estimated cost ([details](docs/hosted-llm.md#using-claude-with-your-claude-api-credits)).
Prefer everything on your own machine? Switch to "On this computer":
install [Ollama](https://ollama.com/download) and run
`ollama pull llama3.1:8b` (~5 GB) — no account, no key, nothing sent
anywhere, but a laptop CPU takes a minute or more per slide. The
add-on itself is free either way.
**[Step-by-step guide (PDF)](docs/Snip-Occlusion-Getting-Started.pdf)**
with screenshots, from install to your first AI cards;
[`docs/hosted-llm.md`](docs/hosted-llm.md) explains how the "server"
side works, what it costs, and the third option — renting a GPU box
and running the model there yourself.
Two buttons under the title ask for a particular kind of card from
the same text: **🎭 Similar scenarios** writes fresh one-or-two-sentence
fact patterns that turn on the same point of law (ideal for a snipped
practice question and its explanation), and **⚖️ Principle, test or
ratio** writes cards that ask you to identify and state the rule, test
or ratio decidendi the text applies. Each adds a batch below the cards
already shown. Know the question you want? Type it into **✍️ Your
question** and press Enter: the AI writes the back from the source
text, keeping your wording, and the card joins the list.
Every card you write yourself — a question the AI answered, or a whole
card from the Write Card view or Ctrl+Shift+T — teaches the AI with
more weight than a kept suggestion; tick **Exclude from LLM teaching**
next to Add Card for a one-off that shouldn't.
Each "Use →" opens the draft in its own window; the list stays behind
so you can pick several. Cards added this way carry their source with
them: while reviewing, a **🔍 Reveal source** button on the card back
opens a split view below the card — the whole slide on one side, the
source text with the card's origin sentences highlighted on the other,
with Image / Text / Both buttons to switch (cards from pasted text
show the highlighted text with a "No image to display" placeholder).
Works on AnkiDroid and AnkiMobile too; switch off with
`text_card_attach_source` in the config.
Prefer a different local runner? Any OpenAI-compatible server (LM
Studio, llama.cpp, Jan, vLLM) works too — see
[`snip_occlusion/config.md`](snip_occlusion/config.md) for the
`qgen_*` settings.

**Text cards in your own words:** press **Ctrl+Shift+T** (or the 📝
button in the editor) for a minimal Front/Back/Notes card with
bold/italic/underline and font size; "📋 Snip text" drops your last
snip's OCR text onto the front to rephrase. An optional **Heading**
(the card's topic, e.g. "Contract — Consideration") shows as a small
strip at the top of the question and answer; tick **Keep heading** and
it stays for the next cards instead of clearing, so a run of cards on
one topic needs it typed once. B / I / U light up while
the text at the cursor uses that style. **Ctrl+Tab** moves the typing
cursor down to the next box (Heading → Front → Back → Notes, then
round to the Heading; **Ctrl+Shift+Tab** goes up), and after **Add
Card** it is back in the Front, ready for the next card. Numbered
points number themselves: start a line with **(1)** and Enter begins
the next with **(2)**, and so on; Enter (or Backspace) on a line
holding only its number ends the list, and **Shift+Enter** breaks a
line without a new number. The cards you have added this
session are listed down the right: click one to fix and redeploy it,
or delete it; the thin ⟩ handle tucks the list away. The window is
made to sit beside your notes: it is independent of Anki's main
window, shrinks to a small box, remembers where you parked it, and
**📌 Stay on top** (on by default) keeps it above every other program
while you read.
The same window opens when you press **Use →** on a suggested card.
There the pin also decides what happens after you add the card: pinned,
the window stays for the next one; unpinned, it closes itself as soon
as the card is in (the "Card added" notice still shows). Untick it once
and every Use → window after that behaves the same way.

**During review:** click **🗑 Delete note** in the top right corner
(or press **Delete**, or right-click → "Delete this note") to remove a
bad or too-easy card instantly; **Shift+Delete** removes ALL
cards made from the same slide image (after a confirmation) — including
cards created by other occlusion tools like IOE. Ctrl+Z undoes either.

**Want a card in a second deck too?** Two buttons in the top left
corner of the review screen, **➕ Add to FLK1 Numbers** and **➕ Add to
FLK2 Numbers**, each add a copy of the card you're reviewing to that
deck as a brand new card. None of the original's review history comes
with it, and the original stays where it is with its progress intact.
Click the **▾** beside a button to point it at any other deck (type to
filter; the chooser can add a new deck too). The choice is saved, so
the button keeps it after Anki restarts. If the deck already has that
card, you're asked before a second copy goes in. Ctrl+Z undoes a copy.
The same entries, plus a one-off "Add a copy to another deck…", are in
the right-click / More menu.

**Got most of a card right but one bit wrong?** On the answer side,
select the words you missed and press **H** (or click the
**🎯 I missed this** button that pops up above the selection, or
right-click → "🎯 I missed this bit"). That bit is highlighted on the
card from then on — amber, then orange, then red the more often you
miss it — so it is the first thing you check next time. It also gets
a **drill card** of its own: the same question and the rest of the
answer with the missed part as a gap, first in your new cards. The
weak spot gets its own schedule while the main card keeps the
progress you've earned on the rest, so rate the main card on what you
did remember. Missing the same bit again counts it up and brings its
drill back rather than making another. Works on this add-on's text
cards and on Anki's own Basic and Cloze cards; highlights show on
AnkiDroid and AnkiMobile too. Cards with a missed part are tagged
`missed-part` (drills `missed-part::drill`), so a filtered deck on
`tag:missed-part` goes over all your weak spots before the exam.
Ctrl+Z undoes a mark.

**Don't understand a card at all?** Rereading won't fix that, so
don't keep failing it: press **?** (or click **🤔 Don't get it** next
to 🗑 Delete note) and the card is set aside, out of your reviews.
When the session ends you're offered the cards you set aside, and
until each is dealt with the Decks screen links to them ("🤔 2 cards
you don't get yet"); they are also under Tools → Snip Occlusion —
Cards I Don't Get Yet…. That window shows one card at a time with a
box for what doesn't make sense: **✨ Explain it** has your AI model
explain it in plain English, with a worked example and a line to
remember it by, and **📌 Keep it on the card** saves that on the back
under a "💡 Explanation" button. **✅ Got it** puts the card back into
your reviews, due today; **✎ Edit card** lets you rewrite or split it.
Cards on the list carry the tag `dont-get-it`.

## Configuration

Tools → Add-ons → Snip Occlusion → Config. Options include the drag
threshold, mask colours, the default cover-up fill strategy
(`majority` / `local`), the opening shortcut, and the default card mode.
See [`snip_occlusion/config.md`](snip_occlusion/config.md) for details.

## Architecture

```
snip_occlusion/
├── __init__.py       # Anki entry point: Tools menu + shortcut
├── dialog.py         # main dialog: clipboard watching, deck/tags/mode, add
├── editor_canvas.py  # QGraphicsView editor: all mouse/keyboard handling
├── shapes.py         # pure-Python shape model (no Qt) + normalisation
├── color_utils.py    # majority-colour and local-background detection
├── notes.py          # note type management + note creation (no aqt)
├── review_delete.py  # the 🗑 Delete note button on the review screen
├── copy_card.py      # copy a card into another deck as a fresh card (no aqt)
├── review_copy.py    # the two ➕ Add to <deck> buttons on the review screen
├── missed.py         # missed parts: highlight + drill card (no aqt)
├── missed_review.py  # missed parts in the reviewer: H, 🎯 button, menu
├── dontget.py        # cards you don't get: set aside, explain (no aqt)
├── dontget_review.py # 🤔 button, ? key, end-of-session reminder, links
├── dontget_window.py # the "Cards I don't get yet" window
├── template.py       # card templates: % -positioned mask divs + CSS
├── qgen.py           # AI card drafts: prompt, parsing, HTTP to the model
├── qgen_providers.py # where the model runs: local Ollama / hosted presets
├── qgen_usage.py     # tokens and estimated cost per month; the budget
├── qgen_settings.py  # the AI section of the ⚙ Settings window
└── qtshim.py         # aqt.qt in Anki, PyQt6 in tests
```

Design notes:

- Shapes are plain dataclasses; the canvas paints them all from one overlay
  item. That is what makes the interaction rules (drag thresholds,
  move-one-not-all, explicit groups) straightforward to implement and test.
- Mask geometry is stored **normalised (0–1)** in a JSON field on the note,
  so cards don't depend on image resolution or the add-on at review time.
- One note = one card = one target group. The occluded image is shared.
- `shapes.py`, `notes.py`, and `color_utils.py` have no `aqt` dependency and
  are tested against a real temporary Anki collection.

## Tests

```bash
pip install PyQt6 anki pytest
QT_QPA_PLATFORM=offscreen python -m pytest tests/ -v
```

27 tests cover the shape model, colour detection, note/card creation against
a real collection, and — via synthesised mouse events on the offscreen
canvas — every interaction fix: the drag threshold, shift-click safety,
single-shape moves, arbitrary grouping, rubber-band selection, undo/redo,
and cover-up baking. `tools/render_preview.py` additionally renders the card
templates in headless Chromium and verifies mask positions land on the image
where the payload says they should.

## Licence

Apache License 2.0 (see [LICENSE](LICENSE)).
