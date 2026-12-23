# AGENTS.md

Guidance for coding agents working in this repo.

## What this is
A local, single-user photo review app. A stdlib Python HTTP server (`app.py`) serves one vanilla-JS page (`static/index.html`). The user reviews photos in rounds, marks Keep/Maybe, and exports copies.

## Hard rules
- **Never write to the photos folder** (`photos/` or the `--photos` path). Read only: no renames, moves, metadata/EXIF edits, or sidecar files. All output goes to `.photo-select/` or `selected/`.
- **Standard library only** in `app.py`. Pillow is an optional fallback for previews; import it lazily and degrade gracefully. Don't add frameworks or a build step to the frontend.
- **Bind to 127.0.0.1 only.** No network exposure, no auth layer.
- **Export copies, never moves**, into a new timestamped folder each time; refuse destinations inside the photos folder.
- **Don't commit.** Leave changes in the working tree for the owner to review; they push themselves.

## Layout
| Path | Purpose |
|---|---|
| `app.py` | server: scanning, state, previews, export, HTTP API |
| `static/index.html` | entire UI (HTML/CSS/JS in one file) |
| `photos/` | input (git-ignored, read-only) |
| `selected/` | export output (git-ignored) |
| `.photo-select/selections.json` | default state (git-ignored) |
| `.photo-select/previews/` | cached JPEG previews, disposable (git-ignored) |
| `.photo-select/<folder-key>/` | separate state and previews for each custom photos path |

## Data model
```json
{ "rounds": [ { "keep": ["<rel path>"], "maybe": ["<rel path>"] } ] }
```
- Paths are relative to the photos folder, POSIX separators.
- Round 0's pool is every photo; round N's pool is round N-1's keep ∪ maybe, in scan order (derived, not stored).
- No mark = skip. A photo is in at most one of keep/maybe per round.
- Writes are atomic (`.tmp` + `os.replace`). Keep the file human-readable and backward compatible.

## API
| Method | Path | Body | Notes |
|---|---|---|---|
| GET | `/api/state` | | `session`, `commonRoot`, photos `[{id, rel, folder}]`, rounds `[{pool, keep, maybe}]` as ids |
| GET | `/img/<id>?size=thumb\|large` | | 480px / 2560px, original fallback if conversion fails |
| POST | `/api/mark` | `{round, id, mark: "keep"\|"maybe"\|null}` | |
| POST | `/api/round/new` | `{}` | 400 if the last round has no marks |
| POST | `/api/export` | `{round, includeMaybe}` | returns `{copied, dest}` |

Send the `session` from `/api/state` in the `X-Photo-Session` header on every JSON POST. The UI also passes it as `v` on image requests. Reload after a 409.

Ids are scan-order indexes and only valid for one server run; persist relative paths, not ids.

`commonRoot` is the deepest folder shared by every photo (e.g. `My Event` when everything is under `photos/My Event/...`). `folder` is the photo's parent folder relative to it, and is what the UI shows and filters on. Export file names are the path relative to `commonRoot` joined with ` - `.

## UI conventions
- Designed for a TV via AirPlay mirroring: black background, photo maximized, large Keep/Maybe tag, small always-visible status line, top bar that auto-hides.
- Folder navigation: folder menu (tree, with per-round counts), `[` `]` to step folders, current folder in the status line, a brief folder-name card when crossing folders, folder headers in the grid. Rounds and export always span all folders.
- Keyboard first. Keys: `→`/space next, `←` prev, `k`/`↑` keep, `m`/`↓` maybe (toggle), `[` `]` folder, `g` grid, `f` filter, `?` help. Keep `README.md` and the in-app help in sync when keys change.

## Testing
Run `python3 -m unittest discover -s tests` for project tests. For manual checks:
1. Create sample images in a scratch folder outside the repo (e.g. with Pillow) in a couple of subfolders.
2. Run `python3 app.py --photos <scratch> --no-browser --port 8790`.
3. Exercise the API with curl (mark, new round, export) and confirm source file checksums are unchanged.
4. For UI changes, load the page (e.g. headless Playwright), press keys, check for console errors and take a screenshot.


