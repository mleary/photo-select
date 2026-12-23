# photo-select

Choose photos to print, share, or keep in a full-screen viewer.
The app runs locally for one person and listens only on `127.0.0.1`.
You can mirror your screen to a TV.

Mark photos **Keep** or **Maybe**. Leave the rest unmarked to skip them.
Each new round starts with just the previous round’s picks, ready to review again.
When you’re done, export copies. Your originals stay untouched.

## Quick start

Use Python 3.9 or newer. On macOS, the built-in `sips` tool makes previews.
On other systems, install Pillow with `python3 -m pip install Pillow` for faster previews.

```sh
git clone https://github.com/mleary/photo-select.git
cd photo-select
python3 app.py --photos ~/Pictures/MyAlbum
```

For one clone per collection, keep your originals **outside the clone** and
replace `~/Pictures/MyAlbum` with their location. Alternatively, put copies in
`photos/` inside the clone and run `python3 app.py`.

The app opens at http://127.0.0.1:8765. Use `--port 8790` to change the port or
`--no-browser` to skip opening a tab. Press Ctrl+C in the terminal to stop.
Restart and reload the page after changing files.

The app scans JPEG, PNG, WebP, HEIC and TIFF files, skipping hidden entries and
symlinks. If preview generation fails, the browser receives the original.
Some browsers cannot display HEIC or TIFF directly.

## Reviewing photos

Move the mouse to show the toolbar. Choose a folder to include its subfolders.
Filters and folder choices only affect what you see. Rounds and exports cover all folders.

| Key | Action |
|---|---|
| → or Space / ← | Next / previous photo |
| Home / End | First / last photo |
| K / M | Keep / Maybe. Press the same key again to clear |
| ↑ / ↓ | Keep / Maybe in single view, move between rows in the grid |
| [ / ] | Previous / next folder |
| G | Toggle grid |
| Enter or Esc | Return from grid to single view |
| F | Cycle through all, marked, Keep and Maybe |
| ? / Esc | Show help / close dialog |

**Start next round** uses the latest round’s picks. Revisit earlier rounds from
the round menu. Clearing a pick hides it from later rounds. Restoring the pick
also restores its later marks.

**Export** copies Keeps, optionally including Maybes, into a new timestamped
folder under `selected/`. Names include the folder path below the shared root.
Duplicate names get a numeric suffix.

## Finishing a collection

1. Export your picks. Copy the timestamped folder from `selected/` to a permanent
   location **outside the clone**. Check the count and open a few copies there.
2. Close the browser tab and stop the server with Ctrl+C. Wait for the terminal
   prompt to return.
3. Make sure any originals in `photos/` and any marks you want to keep are saved
   elsewhere. You can then delete the clone, including its preview cache.

**Deleting the clone also deletes everything still in `selected/`, `photos/`
and `.photo-select/`.** Originals stored outside the clone stay in place.

### Where previews live

The app generates JPEG thumbnails (480px) and large previews (2560px) in the
background. They stay in `.photo-select/previews/` or, for a custom folder,
`.photo-select/<folder-key>/previews/`. To free space while keeping your marks,
stop the app and delete only the relevant `previews/` directory. The app
rebuilds it next time.

The server asks browsers not to store responses. Deleting the clone removes
the app’s cache from the working folder. Copies in Trash, backups, synced
folders or an older browser cache may remain.

## Saving and starting over

Marks save automatically. Reopen the same folder to resume the latest round.
The terminal prints the path to the selections file at startup.

- The default `photos/` folder uses `.photo-select/selections.json`.
- Other folders use `.photo-select/<folder-key>/selections.json` based on their
  absolute path. Moving a folder changes its key. Replacing files at the same
  paths can carry over marks.
- To start over, stop the server and rename that collection’s selections file
  to a backup name.

**Upgrading from shared selections** — Older versions used the default file
for every folder. If it belongs to a custom folder, stop the app and back up
the file. Copy it to the path printed for that folder before marking photos.
Avoid replacing existing selections. Move the old shared file aside if it
doesn’t belong to the default collection.

Keep the input folder separate from `.photo-select/` and `selected/`.
Both output directories and `photos/` are ignored by Git.
