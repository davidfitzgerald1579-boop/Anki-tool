"""Note type management and note creation.

This module only needs a `Collection` (no aqt), so it is fully testable
against a temporary collection outside of Anki's GUI.
"""

from __future__ import annotations

import json
import re
import uuid

from . import source_image as source_image_mod
from . import template
from .consts import (
    BASIC_FIELDS,
    BASIC_MODEL_NAME,
    CARD_NAME,
    FIELDS,
    MARKER_FIELDS,
    MODEL_NAME,
    SOURCE_FIELDS,
)
from .shapes import normalized_payload, shapes_from_payload, target_groups


def _by_name(models, name: str):
    getter = getattr(models, "by_name", None) or getattr(models, "byName")
    return getter(name)


def _save(models, nt) -> None:
    saver = getattr(models, "update_dict", None) or getattr(models, "save")
    saver(nt)


def ensure_note_type(col, mask_fill: str, target_fill: str):
    """Find or create the Snip Occlusion note type.

    An existing note type of ours that merely lacks newer fields (e.g.
    "Search Text" added in v0.4) is upgraded in place - existing notes keep
    working and simply gain the empty field. Only a name collision with an
    unrelated note type falls back to a suffixed variant.
    """
    mm = col.models
    name = MODEL_NAME
    for attempt in range(10):
        nt = _by_name(mm, name)
        if nt is None:
            break
        existing = {f["name"] for f in nt["flds"]}
        if all(f in existing for f in FIELDS):
            return nt
        if MARKER_FIELDS <= existing:
            for fname in FIELDS:
                if fname not in existing:
                    mm.add_field(nt, mm.new_field(fname))
            _save(mm, nt)
            return _by_name(mm, name)
        name = "%s %d" % (MODEL_NAME, attempt + 2)

    nt = mm.new(name)
    for fname in FIELDS:
        mm.add_field(nt, mm.new_field(fname))
    tmpl = mm.new_template(CARD_NAME)
    tmpl["qfmt"] = template.FRONT
    tmpl["afmt"] = template.BACK
    mm.add_template(nt, tmpl)
    nt["css"] = template.build_css(mask_fill, target_fill)
    mm.add(nt)
    return _by_name(mm, name)


def add_occlusion_notes(
    col,
    deck_id: int,
    image_fname: str,
    shapes: list,
    img_w: int,
    img_h: int,
    mode: str,
    header: str,
    footer: str,
    tags: str,
    mask_fill: str,
    target_fill: str,
    search_text: str = "",
) -> int:
    """Create one note (= one card) per target group. Returns notes added."""
    targets = target_groups(shapes)
    if not targets:
        return 0

    nt = ensure_note_type(col, mask_fill, target_fill)
    payload = json.dumps(
        normalized_payload(shapes, img_w, img_h), separators=(",", ":")
    )
    session_id = uuid.uuid4().hex[:8]
    tag_list = tags.split()

    for i, group in enumerate(targets, 1):
        note = col.new_note(nt)
        note["Occlusion ID"] = "%s-%d" % (session_id, i)
        note["Image"] = '<img src="%s">' % image_fname
        note["Header"] = header
        note["Footer"] = footer
        note["Masks"] = payload
        note["Target"] = group
        note["Mode"] = mode
        note["Search Text"] = search_text
        if tag_list:
            note.tags = list(tag_list)
        col.add_note(note, deck_id)
    return len(targets)


# ------------------------------------------------------ simple text cards


def _mod_schema(col) -> None:
    """Get the user's consent to a schema change (it forces a full sync).

    Inside Anki this shows the standard "requires a full upload"
    prompt and raises if the user declines; in a collection that has
    never synced (and in tests) it proceeds silently.
    """
    mod = getattr(col, "mod_schema", None) or getattr(col, "modSchema")
    mod(True)


def _upgrade_basic_templates(mm, nt, install: bool) -> None:
    """Install the current "Reveal source" block and CSS, leaving
    everything the user customised untouched.

    The stock v0.26 (image-only) block is replaced in place wherever
    it appears. `install` says whether a template carrying no block
    at all should get one: True only when the Source field itself was
    just added (the note type never had the reveal feature); a v0.26
    note type gaining only "Source Text" but carrying no block had
    the block deleted on purpose, and the deletion must stick.
    Called only in the same pass that adds a missing source field.
    """
    for tmpl in nt["tmpls"]:
        if template.BASIC_SOURCE_BLOCK_V1 in tmpl["afmt"]:
            tmpl["afmt"] = tmpl["afmt"].replace(
                template.BASIC_SOURCE_BLOCK_V1, template.BASIC_SOURCE_BLOCK
            )
        elif install and "{{Source}}" not in tmpl["afmt"]:
            tmpl["afmt"] = (
                tmpl["afmt"].rstrip() + "\n" + template.BASIC_SOURCE_BLOCK
            )
    css = nt.get("css", "")
    if template.BASIC_SOURCE_CSS_V1 in css:
        nt["css"] = css.replace(
            template.BASIC_SOURCE_CSS_V1, template.BASIC_SOURCE_CSS
        )
    elif install and ".sn-source" not in css:
        nt["css"] = css + "\n" + template.BASIC_SOURCE_CSS
    # the current block cannot work without its rules (pane layout,
    # mode switching, highlight colours). When a template now carries
    # it but the CSS lacks them - e.g. the user customised the v0.26
    # CSS so the exact-match swap above could not fire - append the
    # current CSS; appending never edits the user's own rules.
    if any(
        template.BASIC_SOURCE_BLOCK in t["afmt"] for t in nt["tmpls"]
    ) and ".sn-source-panes" not in nt.get("css", ""):
        nt["css"] = nt.get("css", "") + "\n" + template.BASIC_SOURCE_CSS


def _install_basic_heading(nt) -> None:
    """Show the just-added Heading field above the question: its block
    goes at the top of every front template (the back repeats the
    front) and its rules join the CSS. Called only in the pass that
    adds the field, so a block the user later deletes stays deleted."""
    for tmpl in nt["tmpls"]:
        if "{{Heading}}" not in tmpl["qfmt"]:
            tmpl["qfmt"] = template.BASIC_HEADING_BLOCK + tmpl["qfmt"]
    if ".sn-heading" not in nt.get("css", ""):
        nt["css"] = nt.get("css", "") + "\n" + template.BASIC_HEADING_CSS


def ensure_basic_note_type(
    col, attach_source: bool = True, with_heading: bool = False
):
    """Find or create the simple Front/Back/Notes/Source note type.

    An existing note type of ours is upgraded in place with any
    missing fields - after the user consents to the full sync a field
    addition forces. On decline the note type is used as-is (cards
    still get added, just without the new fields) and the upgrade is
    offered again another time. attach_source False skips the Source
    upgrade entirely: the feature is off, so an untouched note type
    must stay untouched. A missing Heading field alone is only worth
    that full sync once a card has a heading to store (with_heading);
    otherwise it just rides along with any other upgrade.
    """
    mm = col.models
    name = BASIC_MODEL_NAME
    for attempt in range(10):
        nt = _by_name(mm, name)
        if nt is None:
            break
        existing = {f["name"] for f in nt["flds"]}
        if {"Front", "Back"} <= existing:
            missing = [f for f in BASIC_FIELDS if f not in existing]
            if not attach_source:
                missing = [f for f in missing if f not in SOURCE_FIELDS]
            if not missing or (missing == ["Heading"] and not with_heading):
                return nt
            try:
                _mod_schema(col)
            except Exception:
                return nt  # declined the full sync; upgrade another day
            for fname in missing:
                mm.add_field(nt, mm.new_field(fname))
            if any(f in SOURCE_FIELDS for f in missing):
                _upgrade_basic_templates(
                    mm, nt, install="Source" in missing
                )
            if "Heading" in missing:
                _install_basic_heading(nt)
            _save(mm, nt)
            return _by_name(mm, name)
        name = "%s %d" % (BASIC_MODEL_NAME, attempt + 2)

    nt = mm.new(name)
    for fname in BASIC_FIELDS:
        mm.add_field(nt, mm.new_field(fname))
    tmpl = mm.new_template("Card 1")
    tmpl["qfmt"] = template.BASIC_FRONT
    tmpl["afmt"] = template.BASIC_BACK
    mm.add_template(nt, tmpl)
    nt["css"] = template.BASIC_CSS
    mm.add(nt)
    return _by_name(mm, name)


def source_trace_html(
    front: str, back: str, notes: str, source_text: str
) -> str:
    """Field-ready HTML for "Source Text": the source with the
    sentences the card most likely came from highlighted.

    Takes PLAIN text (the trace matches on words; HTML tags would
    pollute the match). Baked once at add time, so the highlights
    render at review time with no add-on on the device.
    """
    if not (source_text or "").strip():
        return ""
    from . import qgen_trace

    body, _matches, _notes_matches = qgen_trace.highlight_html(
        {"front": front, "back": back, "notes": notes}, source_text
    )
    return '<div class="sn-source-ocr">%s</div>' % body


def add_text_note(
    col,
    deck_id: int,
    front: str,
    back: str,
    notes: str,
    source=None,
    source_text: str = "",
    attach_source: bool = True,
    heading: str = "",
    tags=None,
):
    """`source` is where the card came from: None, ready field HTML
    (a redeploy keeping the original note's source), or a
    source_image.SourceImage. The image is written to the media
    collection only once the note type is confirmed to store it, so a
    declined upgrade (or the feature switched off) leaves no orphaned
    media file - the card is simply added without a source.
    `source_text` is ready field HTML for the highlighted source text
    (see source_trace_html); stored only when the field exists.
    `heading` is ready field HTML for the topic heading above the
    question. `tags` is a list of tags for the new note."""
    nt = ensure_basic_note_type(
        col, attach_source=attach_source, with_heading=bool(heading)
    )
    note = col.new_note(nt)
    fields = set(note.keys())
    if heading and "Heading" not in fields:
        # the Heading field is missing (upgrade declined): the heading
        # must not vanish - put it at the top of the front instead,
        # styled inline as the note type's CSS has no rule for it
        front = (
            '<div class="sn-heading" style="font-size:0.75em;'
            'font-weight:bold;margin-bottom:14px;">%s</div>%s'
            % (heading, front)
        )
    source_html = ""
    if source is not None and "Source" in fields:
        try:
            source_html = source_image_mod.as_field_html(source, col)
        except Exception:
            source_html = ""  # a bonus; the card must still go in
    if notes and "Notes" not in fields:
        # the Notes field is gone (upgrade declined): typed text must
        # not vanish - fold it into the back the way the template would
        back = (
            '%s<div class="sn-notes">%s</div>' % (back, notes)
            if back
            else notes
        )
    note["Front"] = front
    note["Back"] = back
    if "Notes" in fields:
        note["Notes"] = notes
    if "Source" in fields:
        note["Source"] = source_html
    if "Source Text" in fields:
        note["Source Text"] = source_text
    if "Heading" in fields:
        note["Heading"] = heading
    if tags:
        note.tags = list(tags)
    col.add_note(note, deck_id)
    return note


def remove_note(col, note_id: int) -> None:
    """Delete one note (and its cards) by id."""
    try:
        col.remove_notes([note_id])
    except AttributeError:  # pre-2.1.28 API
        col.remNotes([note_id])


# ------------------------------------------------- bulk delete by image


def image_filenames(note) -> list:
    """Every media filename referenced by any field of the note (works for
    Snip Occlusion notes and other image tools, e.g. IOE)."""
    out = []
    seen = set()
    for text in note.fields:
        for m in re.findall(r"src=[\"']([^\"']+)[\"']", text):
            if m not in seen:
                seen.add(m)
                out.append(m)
    return out


def find_notes_sharing_image(col, note):
    """(filename, note_ids) for the image this note shares with the most
    other notes.

    A card generated from a slide references the slide image (shared by
    every sibling) and possibly per-card files like IOE's mask SVGs
    (unique to one note) - so the filename matching the most notes is the
    shared slide, and its matches are the whole family.
    """
    best_fname = None
    best_nids: list = []
    for fname in image_filenames(note):
        escaped = fname.replace("\\", "\\\\").replace('"', '\\"')
        nids = list(col.find_notes('"%s"' % escaped))
        if len(nids) > len(best_nids):
            best_fname, best_nids = fname, nids
    return best_fname, best_nids


# --------------------------------------------------- editing existing cards


def is_occlusion_note(note) -> bool:
    return MARKER_FIELDS <= set(note.keys())


def parse_image_fname(note) -> str | None:
    m = re.search(r'src="([^"]+)"', note["Image"])
    return m.group(1) if m else None


def shapes_from_note(note, img_w: int, img_h: int) -> list:
    try:
        payload = json.loads(note["Masks"])
    except ValueError:
        return []
    return shapes_from_payload(payload, img_w, img_h)


def session_prefix(note) -> str:
    return note["Occlusion ID"].rsplit("-", 1)[0]


def _sibling_notes(col, note):
    """All notes generated from the same editing session (same image)."""
    prefix = session_prefix(note)
    nids = col.find_notes('"Occlusion ID:%s-*"' % prefix)
    return [col.get_note(nid) for nid in nids]


def count_missing_targets(col, base_note, shapes: list) -> int:
    """Sibling cards whose target group no longer exists in `shapes`."""
    targets = set(target_groups(shapes))
    return sum(
        1 for n in _sibling_notes(col, base_note) if n["Target"] not in targets
    )


def update_occlusion_notes(
    col,
    base_note,
    deck_id: int,
    shapes: list,
    img_w: int,
    img_h: int,
    mode: str,
    header: str,
    footer: str,
    tags: str,
    mask_fill: str,
    target_fill: str,
    search_text: str = "",
    delete_missing: bool = False,
):
    """Save an edited layout back onto every sibling card of `base_note`.

    Existing cards keep their identity (and review history): their shared
    Masks/Mode/Header/Footer/Search Text fields are updated in place. New
    groups become new notes (in `deck_id`); cards whose target group was
    deleted are removed only when delete_missing is True.
    Returns (updated, added, removed).
    """
    payload = json.dumps(
        normalized_payload(shapes, img_w, img_h), separators=(",", ":")
    )
    targets_now = target_groups(shapes)
    siblings = _sibling_notes(col, base_note)
    prefix = session_prefix(base_note)
    fname = parse_image_fname(base_note)

    existing_targets = set()
    max_index = 0
    to_remove = []
    updated = 0
    for note in siblings:
        try:
            max_index = max(
                max_index, int(note["Occlusion ID"].rsplit("-", 1)[1])
            )
        except ValueError:
            pass
        if note["Target"] not in targets_now and delete_missing:
            to_remove.append(note.id)
            continue
        existing_targets.add(note["Target"])
        note["Masks"] = payload
        note["Mode"] = mode
        note["Header"] = header
        note["Footer"] = footer
        note["Search Text"] = search_text
        col.update_note(note)
        updated += 1
    if to_remove:
        col.remove_notes(to_remove)

    nt = ensure_note_type(col, mask_fill, target_fill)
    tag_list = tags.split()
    added = 0
    for group in targets_now:
        if group in existing_targets:
            continue
        max_index += 1
        note = col.new_note(nt)
        note["Occlusion ID"] = "%s-%d" % (prefix, max_index)
        note["Image"] = '<img src="%s">' % fname
        note["Header"] = header
        note["Footer"] = footer
        note["Masks"] = payload
        note["Target"] = group
        note["Mode"] = mode
        note["Search Text"] = search_text
        if tag_list:
            note.tags = list(tag_list)
        col.add_note(note, deck_id)
        added += 1
    return updated, added, len(to_remove)
