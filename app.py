#!/usr/bin/env python3
"""photo-select: review photos in rounds on a big screen, mark Keep / Maybe, export copies.

Usage (from the repo root):
    python3 app.py                      # reviews ./photos
    python3 app.py --photos ~/somewhere # or any other folder
    python3 app.py --port 8765 --no-browser

Rules this app follows:
- Photos are only ever READ. Nothing is written, renamed or moved in the photos folder.
- Selections live under .photo-select/ (plain JSON, one list per round).
- Export COPIES the chosen photos into selected/<round>_<timestamp>/.

Standard library only. Previews use macOS `sips`; Pillow is used if present elsewhere.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parent
STATIC = REPO / "static"
CONTENT_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
                 ".heic": "image/heic", ".tif": "image/tiff", ".tiff": "image/tiff"}
PREVIEW_SIZES = {"thumb": 480, "large": 2560}
MARKS = ("keep", "maybe")


class Project:
    def __init__(self, photos_dir: Path, state_dir: Path, selected_dir: Path):
        self.photos_dir = photos_dir.resolve()
        self.selected_dir = selected_dir.resolve()
        state_dir = state_dir.resolve()
        if self.photos_dir != (REPO / "photos").resolve():
            key = hashlib.sha256(os.fsencode(self.photos_dir)).hexdigest()[:16]
            state_dir = (state_dir / key).resolve()
        self.preview_dir = (state_dir / "previews").resolve()
        self.state_file = state_dir / "selections.json"
        for output in (state_dir, self.preview_dir, self.selected_dir):
            if output.is_relative_to(self.photos_dir):
                raise ValueError(f"Output folder cannot be inside the photos folder: {output}")
        self.preview_dir.mkdir(parents=True, exist_ok=True)
        self.session = secrets.token_hex(8)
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
                if name.startswith(".") or Path(name).suffix.lower() not in CONTENT_TYPES:
                    continue
                path = Path(dirpath) / name
                if path.is_symlink() or not path.is_file():
                    continue
                rel = path.relative_to(self.photos_dir).as_posix()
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
        if self.state_file.is_symlink():
            raise ValueError("Selections file cannot be a symlink.")
        if self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text())
                rounds = data.get("rounds") or []
                return [
                    {kind: list(rd.get(kind, [])) for kind in MARKS}
                    for rd in rounds
                ] or [_empty()]
            except (json.JSONDecodeError, AttributeError):
                backup = self.state_file.with_name(f"selections.corrupt-{self.session}.json")
                shutil.copy2(self.state_file, backup)
                print(f"! selections.json unreadable; backed up to {backup}", file=sys.stderr)
        return [_empty()]

    def _save(self, rounds: list[dict]) -> None:
        # Publish changes in memory only after the replacement succeeds.
        stream = tempfile.NamedTemporaryFile(mode="w", dir=self.state_file.parent,
                                             suffix=".tmp", delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                json.dump({"rounds": rounds}, stream, indent=2)
            os.replace(tmp, self.state_file)
        finally:
            tmp.unlink(missing_ok=True)
        self.rounds = rounds

    def effective_rounds(self) -> list[dict]:
        """Earlier edits can hide later picks. Keep them on disk in case they return."""
        pool = list(self.by_rel)
        result = []
        for saved in self.rounds:
            eligible = set(pool)
            keep = [r for r in saved["keep"] if r in eligible]
            maybe = [r for r in saved["maybe"] if r in eligible]
            result.append({"pool": pool, "keep": keep, "maybe": maybe})
            chosen = set(keep) | set(maybe)
            pool = [r for r in pool if r in chosen]
        return result

    def snapshot(self) -> dict:
        return {
            "session": self.session,
            "commonRoot": self.common_root,
            "photos": self.photos,
            "rounds": [
                {key: [self.by_rel[r]["id"] for r in paths] for key, paths in rd.items()}
                for rd in self.effective_rounds()
            ],
        }

    def mark(self, n: int, pid: int, mark: str | None) -> None:
        if mark is not None and mark not in MARKS:
            raise ValueError("Invalid mark.")
        if pid < 0 or n < 0:
            raise ValueError("Invalid photo or round.")
        rel = self.photos[pid]["rel"]
        with self.lock:
            rounds = deepcopy(self.rounds)
            rd = rounds[n]
            if n and rel not in self.effective_rounds()[n]["pool"]:
                raise ValueError("Photo is outside this round.")
            for kind in MARKS:
                if rel in rd[kind]:
                    rd[kind].remove(rel)
            if mark:
                rd[mark].append(rel)
            self._save(rounds)

    def new_round(self) -> None:
        with self.lock:
            last = self.effective_rounds()[-1]
            if not (last["keep"] or last["maybe"]):
                raise ValueError("Mark some photos Keep or Maybe before starting a new round.")
            self._save(self.rounds + [_empty()])

    def source(self, rel: str) -> Path:
        path = self.photos_dir / rel
        if not path.resolve().is_relative_to(self.photos_dir) or not path.is_file():
            raise ValueError("Photo unavailable. Restart to rescan.")
        return path

    def export(self, n: int, include_maybe: bool) -> tuple[Path, int]:
        if n < 0:
            raise ValueError("Invalid round.")
        rd = self.effective_rounds()[n]
        wanted = set(rd["keep"])
        if include_maybe:
            wanted.update(rd["maybe"])
        if not wanted:
            raise ValueError("Nothing to export in this round yet.")
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
        dest = self.selected_dir / f"round-{n + 1}{'-with-maybes' if include_maybe else ''}_{stamp}"
        if dest.resolve().is_relative_to(self.photos_dir):
            raise ValueError("Export folder can't be inside the photos folder.")
        dest.mkdir(parents=True)
        for rel in rd["pool"]:
            if rel not in wanted:
                continue
            name = " - ".join(_relative(rel, self.common_root).split("/"))
            target = dest / name
            suffix = 2
            while target.exists():
                target = dest / f"{Path(name).stem} ({suffix}){Path(name).suffix}"
                suffix += 1
            shutil.copy2(self.source(rel), target)
        return dest, len(wanted)

    # ---------------------------------------------------------------- previews
    def preview(self, pid: int, size: str) -> Path:
        rel = self.photos[pid]["rel"]
        src = self.source(rel)
        if size not in PREVIEW_SIZES:
            raise ValueError("Invalid preview size.")
        stat = src.stat()
        version = f"{rel}:{stat.st_mtime_ns}:{stat.st_size}"
        key = hashlib.sha256(os.fsencode(version)).hexdigest()[:24]
        out = self.preview_dir / f"{key}-{size}.jpg"
        lock = self.preview_locks.setdefault(out.name, threading.Lock())
        with lock:
            if out.is_symlink():
                raise ValueError("Preview cannot be a symlink.")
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

        pool = ThreadPoolExecutor(max_workers=min(4, max(2, (os.cpu_count() or 4) // 2)))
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
    tmp = out.with_name(f"{out.stem}.{secrets.token_hex(8)}.part.jpg")
    if shutil.which("sips"):
        try:
            result = subprocess.run(
                ["sips", "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", "82",
                 str(src), "--out", str(tmp)],
                capture_output=True, timeout=30,
            )
            if result.returncode == 0 and tmp.exists():
                os.replace(tmp, out)
                return True
        except subprocess.TimeoutExpired:
            pass  # Try Pillow below.
        tmp.unlink(missing_ok=True)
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
        tmp.unlink(missing_ok=True)
        return False


def make_handler(proj: Project):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj).encode())

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                return self._json({"error": "Invalid host"}, 403)
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/state":
                return self._json(proj.snapshot())
            if url.path.startswith("/img/"):
                try:
                    pid = int(url.path.split("/")[2])
                    if not 0 <= pid < len(proj.photos):
                        raise IndexError
                except (ValueError, IndexError):
                    return self._json({"error": "not found"}, 404)
                query = parse_qs(url.query)
                if "v" in query and query["v"] != [proj.session]:
                    return self._json({"error": "Server restarted. Reload the page."}, 409)
                size = query.get("size", ["large"])[0]
                try:
                    path = proj.preview(pid, size)
                    body = path.read_bytes()
                except (ValueError, OSError):
                    return self._json({"error": "Image unavailable"}, 404)
                return self._send(200, body, CONTENT_TYPES[path.suffix.lower()])
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            host = f"127.0.0.1:{self.server.server_port}"
            origin = self.headers.get("Origin")
            if self.headers.get("Host") != host or (origin and origin != f"http://{host}"):
                return self._json({"error": "Invalid origin"}, 403)
            # Scan-order IDs are only valid for the server run that issued them.
            if self.headers.get("X-Photo-Session") != proj.session:
                return self._json({"error": "Server restarted. Reload the page."}, 409)
            if self.headers.get_content_type() != "application/json":
                return self._json({"error": "Expected JSON"}, 415)
            url = urlparse(self.path)
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 4096:
                    raise ValueError("Invalid request size.")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Expected an object.")
                for field in ("round", "id"):
                    if field in data and type(data[field]) is not int:
                        raise ValueError("Expected an integer.")
                if url.path == "/api/mark":
                    proj.mark(data["round"], data["id"], data["mark"])
                    return self._json({"ok": True})
                if url.path == "/api/round/new":
                    proj.new_round()
                    return self._json({"ok": True, "state": proj.snapshot()})
                if url.path == "/api/export":
                    if type(data["includeMaybe"]) is not bool:
                        raise ValueError("Expected includeMaybe to be boolean.")
                    dest, n = proj.export(data["round"], data["includeMaybe"])
                    if REPO in dest.parents:
                        dest = dest.relative_to(REPO)
                    return self._json({"ok": True, "copied": n, "dest": str(dest)})
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            except OSError as e:
                return self._json({"error": f"File operation failed: {e.strerror}"}, 500)
            except (KeyError, IndexError):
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
    try:
        proj = Project(photos_dir, REPO / ".photo-select", REPO / "selected")
    except (ValueError, OSError) as error:
        sys.exit(str(error))
    print(f"Selections: {proj.state_file}")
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
