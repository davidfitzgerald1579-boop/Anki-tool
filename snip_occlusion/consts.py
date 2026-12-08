"""Shared constants for the Snip Occlusion add-on."""

ADDON_NAME = "Snip Occlusion"

# Note type
MODEL_NAME = "Snip Occlusion"
BASIC_MODEL_NAME = "Snip Occlusion Basic"
BASIC_FIELDS = [
    "Front",
    "Back",
    "Notes",
    "Source",  # the full snip the card came from; behind "Reveal source"
    # the source text with the card's origin sentences highlighted,
    # baked at add time; the other half of the "Reveal source" view
    "Source Text",
    # an optional topic heading, shown above the question
    "Heading",
]

# The reveal-source fields, upgraded (and switched off) together
SOURCE_FIELDS = ("Source", "Source Text")
FIELDS = [
    "Occlusion ID",
    "Image",
    "Header",
    "Footer",
    "Masks",
    "Target",
    "Mode",
    "Search Text",  # OCR of the card image; searchable, never displayed
]

# Fields that identify a note type as ours (for in-place field upgrades)
MARKER_FIELDS = {"Occlusion ID", "Masks", "Target", "Mode"}
CARD_NAME = "Occlusion Card"

# Card generation modes
MODE_HIDE_ALL = "hag1"  # Hide All, Guess One
MODE_HIDE_ONE = "hog1"  # Hide One, Guess One

# Shape kinds
KIND_RECT = "rect"
KIND_ELLIPSE = "ellipse"  # legacy: no longer drawable, still renders on old notes
KIND_ERASE = "erase"
KIND_PATCH = "patch"  # a pixel-exact cutout of the image, movable
KIND_HIGHLIGHT = "highlight"  # translucent highlighter band, baked in

# Kinds that become occlusion masks / cards (the rest are image surgery)
MASK_KINDS = (KIND_RECT, KIND_ELLIPSE)

# Editor tools
TOOL_SELECT = "select"
TOOL_PAN = "pan"  # grab the canvas and drag to reposition the image
TOOL_RECT = "rect"
TOOL_ERASE = "erase"
TOOL_PATCH = "patch"
TOOL_HIGHLIGHT = "highlight"

# Snap behaviours
SNAP_WORD = "word"  # rect created by double-clicking a word; resize snaps
                    # to whole words on its text line

# Quick colours offered in the highlighter's right-click menu (light tones
# multiply nicely: background takes the colour, dark text stays dark)
HIGHLIGHT_QUICK_COLORS = [
    ("Yellow", "#ffe94d"),
    ("Green", "#b9f6a5"),
    ("Pink", "#ffb3de"),
    ("Blue", "#a5d8ff"),
]

# Geometry
MIN_SHAPE_PX = 6  # shapes smaller than this on creation are discarded

DEFAULT_CONFIG = {
    "drag_threshold_px": 5,
    "mask_fill": "#FFEBA2",
    "target_fill": "#FF7E7E",
    "erase_color_mode": "majority",  # "majority" or "local"
    "highlight_fill": "#ffe94d",
    "shortcut_open": "Ctrl+Shift+O",
    "shortcut_text_card": "Ctrl+Shift+T",
    "close_after_add": False,
    "default_mode": MODE_HIDE_ALL,
    "nudge_step": 1,
    "nudge_step_large": 10,
    "ocr_backend": "auto",  # "auto" | "windows" | "tesseract" | "none"
    "tesseract_path": "",
    "tesseract_user_words": "",
    "ocr_corrections": {},
    # where the AI runs: "ollama" (this computer), a hosted preset from
    # qgen_providers ("groq", "cerebras", "openrouter", ...), or
    # "openai_compatible" (any other server)
    "qgen_provider": "ollama",
    "qgen_model": "llama3.1:8b",
    "qgen_ollama_url": "http://localhost:11434",
    "qgen_openai_base_url": "http://localhost:1234/v1",
    "qgen_api_key": "",  # for the provider above
    "qgen_api_keys": {},  # per-provider keys, kept by the Settings window
    "qgen_max_cards": 4,
    "qgen_timeout_seconds": 300,
    "qgen_prefetch": True,
    "qgen_keep_alive": "30m",
    "qgen_leave_cores_free": 1,
    "qgen_bakeoff": False,
    "qgen_bakeoff_models": ["llama3.1:8b", "llama3.2:3b"],
    "text_editor_sidebar": "keep",  # "keep" | "hide" the sidebar in text view
    # Image Editor sidebar sections the user has switched off in
    # Settings: any of "queue", "see_through", "text_preview",
    # "shortcuts". Text views always show only Load new snip + Added
    # cards, regardless of this.
    "sidebar_hidden": [],
    # how different (RGB distance, 0-441) a word's ink colour must be
    # from the page's dominant ink to be flagged to the LLM as a key
    # term; 0 turns the accent-colour detection off
    "ocr_accent_threshold": 110,
    "qgen_feedback": True,
    "qgen_feedback_examples": 4,
    # attach the full snip to text cards made from AI suggestions, shown
    # on the back behind a "Reveal source" button
    "text_card_attach_source": True,
    "text_card_stay_on_top": True,
    # the added-cards list on the right of the text card window
    "text_card_show_added": True,
    # a "🗑 Delete note" button in the top right of the review screen
    # (the Delete key does the same)
    "review_delete_button": True,
    # two "➕ Add to <deck>" buttons in the top left of the review
    # screen: each adds a fresh copy of the card (a new card, no review
    # history) to its deck. A deck is named in full ("SQE1::FLK1::FLK1
    # Numbers") or by its own name ("FLK1 Numbers"); the ▾ beside a
    # button picks it from all decks and saves it here
    "review_copy_buttons": True,
    "review_copy_deck_1": "FLK1 Numbers",
    "review_copy_deck_2": "FLK2 Numbers",
    # missed parts, while reviewing: select the bit of the answer you
    # got wrong and press this key (or the "🎯 I missed this" button
    # that appears by the selection, or the right-click menu)
    "missed_part_shortcut": "h",
    "missed_part_button": True,
    # also give each missed bit a gap-fill drill card of its own, first
    # in the new cards
    "missed_part_drill_card": True,
    # tag for notes with a missed part; their drill cards get
    # "<tag>::drill"
    "missed_part_tag": "missed-part",
    # cards you don't get: this key (or the "🤔 Don't get it" button,
    # or the right-click menu) sets the card being reviewed aside, out
    # of the reviews, until it is made sense of in the "Cards I don't
    # get yet" window (Tools menu)
    "dont_get_shortcut": "?",
    "dont_get_button": True,
    # suspend a card set aside (False: it stays in the reviews and is
    # only put on the list)
    "dont_get_suspend": True,
    # ask at the end of a review session, and link from the Decks
    # screen and deck overview, while any are waiting
    "dont_get_reminders": True,
    # the tag that puts a note on the list
    "dont_get_tag": "dont-get-it",
}

# Distinct colors used for group badges in the editor
GROUP_PALETTE = [
    "#e6194b",
    "#3cb44b",
    "#4363d8",
    "#f58231",
    "#911eb4",
    "#46f0f0",
    "#f032e6",
    "#008080",
    "#9a6324",
    "#800000",
    "#808000",
    "#000075",
]
