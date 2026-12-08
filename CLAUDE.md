# Working on this repository

## Shipping a change

- **Merge and deploy every change on GitHub, without asking first.**
  The owner asked for this for all changes to this repository: once
  a change is done and its tests pass, open a pull request into
  `main` and merge it. Deploying is that merge: CI
  (`.github/workflows/ci.yml`) tests `main` and builds the add-on.
- **Bring the branch up to date with `main` before building or
  merging** (`git fetch origin main && git merge origin/main`), and
  look for unmerged `claude/*` branches that touch the same files. An
  install file built from an out-of-date branch takes away features
  the owner already has: two branches once both shipped "v0.37.0",
  and installing one removed the other's 🤔 Don't get it button.
- **Give every release a new version**: `human_version` in
  `snip_occlusion/manifest.json`, higher than the one on `main` when
  you merge, with a matching section at the top of `CHANGELOG.md`.
- **Then give the owner the install file built from the merged
  `main`**: `python tools/build_ankiaddon.py` writes
  `dist/snip_occlusion.ankiaddon`. They install it in Anki with
  Tools → Add-ons → Install from file…, then restart Anki.

## Tests

`QT_QPA_PLATFORM=offscreen python -m pytest tests/ -q` runs the suite
against a real `anki` collection with `aqt` stubbed out.
