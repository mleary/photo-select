#!/usr/bin/env python3
"""photo-select: review photos in rounds on a big screen, mark Keep / Maybe, export copies.

Usage (from the repo root):
    python3 app.py                      # reviews ./photos
    python3 app.py --photos ~/somewhere # or any other folder
    python3 app.py --port 8765 --no-browser

Rules this app follows:
- Photos are only ever READ. Nothing is written, renamed or moved in the photos folder.
- Selections live in .photo-select/selections.json (plain JSON, one list per round).
- Export COPIES the chosen photos into selected/<round>_<timestamp>/.

Standard library only. Previews use macOS `sips`; Pillow is used if present elsewhere.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import shutil
import subprocess
import sys
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parent
STATIC = REPO / "static"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".webp"}
PREVIEW_SIZES = {"thumb": 480, "large": 2560}
MARKS = ("keep", "maybe")


class Project:
    def __init__(self, photos_dir: Path, state_dir: Path, selected_dir: Path):
        self.photos_dir = photos_dir.resolve()
        self.state_dir = state_dir
        self.selected_dir = selected_dir.resolve()
        self.preview_dir = state_dir / "previews"
        self.state_file = state_dir / "selections.json"
        self.preview_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.preview_locks: dict[str, threading.Lock] = {}
        self.photos = self._scan()
        self.by_rel = {p["rel"]: p for p in self.photos}
        self.rounds: list[dict] = self._load()

    # ---------------------------------------------------------------- photos
    def _scan(self) -> list[dict]:
        out = []
        for dirpath, dirnames, filenames in os.walk(self.photos_dir):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                if name.startswith(".") or Path(name).suffix.lower() not in IMAGE_EXTS:
                    continue
                rel = (Path(dirpath) / name).relative_to(self.photos_dir).as_posix()
                out.append({"id": len(out), "rel": rel})
        # Folders are shown relative to the deepest folder shared by every photo,
        # so photos/My Event/01 Ceremony/x.jpg shows as "01 Ceremony".
        parents = [posixpath.dirname(p["rel"]) for p in out]
        self.common_root = posixpath.commonpath(parents) if parents and all(parents) else ""
        for p in out:
            p["folder"] = _relative(posixpath.dirname(p["rel"]), self.common_root)
        return out

    # ---------------------------------------------------------------- state
    def _load(self) -> list[dict]:
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text())
                rounds = data.get("rounds") or []
                return [{"keep": list(r.get("keep", [])), "maybe": list(r.get("maybe", []))} for r in rounds] or [_empty()]
            except (json.JSONDecodeError, AttributeError):
                backup = self.state_file.with_name("selections.corrupt.json")
                shutil.copy2(self.state_file, backup)
                print(f"! selections.json unreadable; backed up to {backup}", file=sys.stderr)
        return [_empty()]

    def _save(self) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"rounds": self.rounds}, indent=2))
        os.replace(tmp, self.state_file)

    def pool(self, n: int) -> list[str]:
        """Photos shown in round n: everything for round 0, else round n-1's keep + maybe."""
        if n == 0:
            return [p["rel"] for p in self.photos]
        prev = self.rounds[n - 1]
        chosen = set(prev["keep"]) | set(prev["maybe"])
        return [rel for rel in self.pool(n - 1) if rel in chosen]

    def snapshot(self) -> dict:
        return {
            "photosDir": str(self.photos_dir),
            "commonRoot": self.common_root,
            "photos": self.photos,
            "rounds": [
                {"pool": [self.by_rel[r]["id"] for r in self.pool(i) if r in self.by_rel],
                 "keep": [self.by_rel[r]["id"] for r in rd["keep"] if r in self.by_rel],
                 "maybe": [self.by_rel[r]["id"] for r in rd["maybe"] if r in self.by_rel]}
                for i, rd in enumerate(self.rounds)
            ],
        }

    def mark(self, n: int, pid: int, mark: str | None) -> None:
        rel = self.photos[pid]["rel"]
        with self.lock:
            rd = self.rounds[n]
            for m in MARKS:
                if rel in rd[m]:
                    rd[m].remove(rel)
            if mark in MARKS:
                rd[mark].append(rel)
            self._save()

    def new_round(self) -> None:
        with self.lock:
            last = self.rounds[-1]
            if not (last["keep"] or last["maybe"]):
                raise ValueError("Mark some photos Keep or Maybe before starting a new round.")
            self.rounds.append(_empty())
            self._save()

    def drop_last_round(self) -> None:
        with self.lock:
            if len(self.rounds) == 1:
                raise ValueError("Round 1 can't be removed.")
            self.rounds.pop()
            self._save()

    def export(self, n: int, include_maybe: bool) -> tuple[Path, int]:
        rd = self.rounds[n]
        wanted = set(rd["keep"]) | (set(rd["maybe"]) if include_maybe else set())
        rels = [r for r in self.pool(n) if r in wanted]
        if not rels:
            raise ValueError("Nothing to export in this round yet.")
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        dest = self.selected_dir / f"round-{n + 1}{'-with-maybes' if include_maybe else ''}_{stamp}"
        if dest == self.photos_dir or self.photos_dir in dest.parents:
            raise ValueError("Export folder can't be inside the photos folder.")
        dest.mkdir(parents=True)
        for rel in rels:
            # flat folder; prefix with folder names so files sort in story order and can't collide
            name = " - ".join(_relative(rel, self.common_root).split("/"))
            shutil.copy2(self.photos_dir / rel, dest / name)
        return dest, len(rels)

    # ---------------------------------------------------------------- previews
    def preview(self, pid: int, size: str) -> Path:
        src = self.photos_dir / self.photos[pid]["rel"]
        if size not in PREVIEW_SIZES:
            return src
        key = hashlib.sha1(self.photos[pid]["rel"].encode()).hexdigest()[:16]
        out = self.preview_dir / f"{key}-{size}.jpg"
        if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
            return out
        lock = self.preview_locks.setdefault(out.name, threading.Lock())
        with lock:
            if not out.exists() and not make_preview(src, out, PREVIEW_SIZES[size]):
                return src
        return out

    def warm_previews(self) -> None:
        def work(pid: int) -> None:
            for size in ("thumb", "large"):
                try:
                    self.preview(pid, size)
                except Exception as e:
                    print(f"! preview failed for {self.photos[pid]['rel']}: {e}", file=sys.stderr)

        pool = ThreadPoolExecutor(max_workers=max(2, (os.cpu_count() or 4) // 2))
        for p in self.photos:
            pool.submit(work, p["id"])
        pool.shutdown(wait=False)


def _relative(path: str, root: str) -> str:
    if not root:
        return path
    return "" if path == root else posixpath.relpath(path, root)


def _empty() -> dict:
    return {"keep": [], "maybe": []}


def make_preview(src: Path, out: Path, max_px: int) -> bool:
    tmp = out.with_name(out.stem + ".part.jpg")
    if shutil.which("sips"):
        r = subprocess.run(
            ["sips", "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", "82",
             str(src), "--out", str(tmp)],
            capture_output=True,
        )
        if r.returncode == 0 and tmp.exists():
            os.replace(tmp, out)
            return True
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return False
    try:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((max_px, max_px))
            im.convert("RGB").save(tmp, "JPEG", quality=82)
        os.replace(tmp, out)
        return True
    except Exception:
        return False


CONTENT_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
                 ".heic": "image/heic", ".tif": "image/tiff", ".tiff": "image/tiff"}


def make_handler(proj: Project):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json", cache: bool = False):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj).encode())

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/state":
                return self._json(proj.snapshot())
            if url.path.startswith("/img/"):
                try:
                    pid = int(url.path.split("/")[2])
                    proj.photos[pid]
                except (ValueError, IndexError):
                    return self._json({"error": "not found"}, 404)
                size = parse_qs(url.query).get("size", ["large"])[0]
                path = proj.preview(pid, size)
                ctype = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
                return self._send(200, path.read_bytes(), ctype, cache=True)
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            url = urlparse(self.path)
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if url.path == "/api/mark":
                    proj.mark(int(data["round"]), int(data["id"]), data.get("mark"))
                    return self._json({"ok": True})
                if url.path == "/api/round/new":
                    proj.new_round()
                    return self._json({"ok": True, "state": proj.snapshot()})
                if url.path == "/api/round/drop":
                    proj.drop_last_round()
                    return self._json({"ok": True, "state": proj.snapshot()})
                if url.path == "/api/export":
                    dest, n = proj.export(int(data["round"]), bool(data.get("includeMaybe")))
                    return self._json({"ok": True, "copied": n, "dest": str(dest.relative_to(REPO)) if REPO in dest.parents else str(dest)})
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            except (KeyError, IndexError, json.JSONDecodeError):
                return self._json({"error": "bad request"}, 400)
            self._json({"error": "not found"}, 404)

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photos", default=str(REPO / "photos"), help="folder of photos (default: ./photos)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    photos_dir = Path(args.photos).expanduser()
    if not photos_dir.is_dir():
        sys.exit(f"No photos folder at {photos_dir}. Create it and copy your photo folders in.")
    proj = Project(photos_dir, REPO / ".photo-select", REPO / "selected")
    if not proj.photos:
        sys.exit(f"No photos found in {photos_dir}")
    print(f"{len(proj.photos)} photos · {len(proj.rounds)} round(s) so far")
    proj.warm_previews()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(proj))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Open {url}   (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
