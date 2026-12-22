# photo-select
I wanted a lightweight tool to review a set of photos and select ones to print. This was that attempt to review photos full screen in rounds. 

Mark the ones you like **Keep** or **Maybe**; anything unmarked is skipped. Each new round shows only the last round's picks, until you're down to the set you want. Then export copies of them to a folder.

Works well mirrored to a TV.

## Quick start

```bash
git clone <repo-url> && cd photo-select
mkdir photos          # copy your photos (or folders of photos) in here
python3 app.py        # opens http://127.0.0.1:8765
```

Python 3.9+. No dependencies on macOS; elsewhere, `pip install Pillow` for faster previews.

## Keys

| Key | Action |
|---|---|
| `→` `←` | next / previous |
| `k` or `↑` | Keep |
| `m` or `↓` | Maybe |
| `[` `]` | previous / next folder |
| `g` | grid view |
| `f` | filter: all / marked / keep / maybe |
| `?` | help |

## Folders

Subfolders inside `photos/` show up in a folder menu (nested folders included). Pick one, or use `[` `]`, to review a folder at a time. The current folder name is shown at the bottom of the screen.

## Rounds and export

- **Start next round** carries forward that round's Keeps and Maybes, unmarked.
- Earlier rounds are saved and can be revisited from the round menu.
- **Export…** copies the chosen photos into `selected/<round>_<timestamp>/`.

Your photos are never modified. Marks are saved in `.photo-select/selections.json`. `photos/`, `selected/` and `.photo-select/` are git-ignored.

Use `--photos <path>` to review a different folder, `--port <n>` to change the port.
