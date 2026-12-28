"""The editor: a small web server on this computer that serves studio.html and its data."""

import hashlib
import json
import re
import secrets
import shutil
import threading
import traceback
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import isfinite
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import cv2

from . import background, compose, edit, looks, overlay, voice
from . import story as stories
from .config import PALETTES, SCENES, Config, ConfigError
from .edit import EditError, Library
from .sounds import SOUNDS
from .store import Store
from .typed import Editor

PAGE = Path(__file__).with_name("studio.html")
PREVIEW = (540, 960)
UPLOAD_LIMIT = 2 << 30
UPLOADS = edit.IMAGE_SUFFIXES | edit.MUSIC_SUFFIXES | background.VIDEO_SUFFIXES
TYPES = {".mp4": "video/mp4", ".ttf": "font/ttf", ".wav": "audio/wav"}


class NotFound(Exception):
    pass


class Session:
    """One open video: its project, and the preview made from it."""

    def __init__(self, studio: "Studio", post, project: dict, exported: dict):
        self.studio, self.post_id = studio, post["id"]
        self.library = studio.library(post["account"])
        self.project, self.exported = project, exported
        self.timeline = compose.Timeline(project, studio.narrator, self.library)
        self.picture: compose.Picture | None = None
        self.lock = threading.RLock()
        self.sound_lock = threading.Lock()
        self.export: dict = {"state": "idle", "done": 0.0, "error": ""}

    def change(self, project: dict) -> None:
        with self.lock:
            timeline = self.timeline
            if self._sound_parts(project) != self._sound_parts(self.project):
                timeline = compose.Timeline(project, self.studio.narrator, self.library)
            picture = compose.Picture(project, timeline, self.library)
            if self.picture:
                self.picture.close()
            self.project, self.timeline, self.picture = project, timeline, picture
            edit.save(self.studio.config.data_dir, self.post_id, project, self.exported)
            if self.unsaved():
                # A half-finished edit must not go out on schedule.
                self.studio.store().move(self.post_id, "approved", "review")

    def unsaved(self) -> bool:
        return self.project != self.exported

    @staticmethod
    def _sound_parts(project: dict) -> list:
        """Everything the mixed sound depends on."""
        return [
            project["voices"],
            project["speed"],
            project["format"],
            [{key: line[key] for key in line if key != "shot"} for line in project["lines"]],
            project["sound"],
            [item for item in project["items"] if item["kind"] == "sound"],
            project.get("recording", {}).get("file"),
        ]

    def sound_key(self) -> str:
        parts = json.dumps(self._sound_parts(self.project)).encode()
        return hashlib.sha256(parts).hexdigest()[:16]

    def state(self) -> dict:
        with self.lock:
            post = self.studio.store().get(self.post_id)
            names = self.library.names
            return {
                "project": self.project,
                "seconds": self.timeline.seconds,
                "lines": [
                    {"start": spoken.start, "end": spoken.end} for spoken in self.timeline.spoken
                ],
                "items": {i["id"]: self.timeline.span(i) for i in self.project["items"]},
                "sound_key": self.sound_key(),
                "unsaved": self.unsaved(),
                "post": {key: post[key] for key in ("id", "account", "status")},
                "choices": {
                    "palettes": {
                        name: [edit.to_hex(c) for c in background.PALETTES[name][2]]
                        for name in PALETTES
                    },
                    "voices": voice.voice_names(),
                    "sounds": SOUNDS,
                    "scenes": SCENES,
                    "looks": {
                        "places": looks.PLACES,
                        "moods": looks.MOODS,
                        "props": looks.PROPS,
                        "others": looks.OTHERS,
                        "hair": looks.HAIR,
                        "beards": looks.BEARDS,
                        "glasses": looks.GLASSES,
                        "clothes": looks.CLOTHES,
                        "builds": looks.BUILDS,
                    },
                    "hashtags": stories.HASHTAG_LIMIT,
                    "clips": names(background.VIDEO_SUFFIXES),
                    "pictures": names(edit.IMAGE_SUFFIXES),
                    "music": [
                        name
                        for name in names(edit.MUSIC_SUFFIXES)
                        if not name.startswith(edit.RECORDING)
                    ],
                },
                "boxes": self._picture().boxes,
                "safe": [overlay.SAFE_TOP, overlay.SAFE_BOTTOM],
            }

    def _picture(self) -> compose.Picture:
        if not self.picture:
            self.picture = compose.Picture(self.project, self.timeline, self.library)
        return self.picture

    def frame(self, t: float) -> bytes:
        with self.lock:
            last = round(self.timeline.seconds * background.FPS) - 1
            frame = self._picture().at(min(max(0, int(t * background.FPS)), last))
        small = cv2.resize(frame, PREVIEW, interpolation=cv2.INTER_AREA)
        done, data = cv2.imencode(".jpg", small[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not done:
            raise RuntimeError("The preview could not be drawn")
        return data.tobytes()

    def sound(self) -> Path:
        with self.sound_lock:
            with self.lock:
                project, timeline = self.project, self.timeline
                path = self.studio.scratch / f"{self.post_id}-{self.sound_key()}.wav"
            if not path.is_file():
                for old in self.studio.scratch.glob(f"{self.post_id}-*.wav"):
                    old.unlink(missing_ok=True)
                partial = path.with_name(f"part-{path.name}")
                compose.mix(project, timeline, self.library, partial)
                partial.replace(path)
            return path

    def command(self, text: str) -> str:
        with self.lock:
            before = self.project
            starts = {key: round(start, 2) for key, start in self.timeline.starts.items()}
        project, note = Editor().change(before, text, starts, self.library, voice.voice_names())
        with self.lock:
            if self.project != before:
                raise EditError("The video changed while that was being worked out. Try again.")
            self.change(project)
        return note

    # --- Saving the finished video ---

    def start_export(self, approve: bool) -> None:
        with self.lock:
            if self.export["state"] == "working":
                raise EditError("This video is already being saved")
            self.export = {"state": "working", "done": 0.0, "error": ""}
            project = self.project
        threading.Thread(target=self._export, args=(project, approve), daemon=True).start()

    def _export(self, project: dict, approve: bool) -> None:
        try:
            store = self.studio.store()
            post = store.get(self.post_id)
            video = old = Path(post["video"])
            before = {**self.exported, "post": None}
            if not old.is_file() or {**project, "post": None} != before:
                # A new name each time, because the old file may be open in a player.
                base = re.sub(r"-edit\w+$", "", old.stem)
                video = old.with_name(f"{base}-edit{secrets.token_hex(3)}.mp4")

                def progress(done: float) -> None:
                    self.export["done"] = done

                compose.export(project, self.library, video, self.studio.narrator, progress)
            if not store.revise(self.post_id, edit.to_story(project), video):
                if video != old:
                    video.unlink(missing_ok=True)
                raise EditError("This video was posted while you were editing, so nothing changed")
            with self.lock:
                self.exported = project
                edit.save(self.studio.config.data_dir, self.post_id, self.project, project)
                if approve and not self.unsaved():
                    store.move(self.post_id, "review", "approved")
            if video != old and "-edit" in old.stem:
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    pass  # open in a player on Windows; an extra file does no harm
            self.export = {"state": "done", "done": 1.0, "error": ""}
        except Exception as error:  # noqa: BLE001 - shown on the page
            self.export = {"state": "failed", "done": 0.0, "error": str(error)}


class Studio:
    def __init__(self, config: Config, narrator=None):
        self.config = config
        self.narrator = narrator or voice.CachedNarrator(config.data_dir / "voice")
        self.media = config.data_dir / "media"
        self.scratch = config.data_dir / "edits" / "preview"
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.sessions: dict[int, Session] = {}
        self.lock = threading.Lock()
        self.local = threading.local()

    def store(self) -> Store:
        # SQLite connections stay on the thread that made them.
        if not hasattr(self.local, "store"):
            self.local.store = Store(self.config.data_dir / "queue.db")
        return self.local.store

    def library(self, account: str) -> Library:
        return Library(self.config.account(account), self.media)

    def post(self, post_id: int):
        post = self.store().get(post_id)
        if post is None:
            raise NotFound(f"There is no video {post_id}")
        return post

    def session(self, post_id: int) -> Session:
        post = self.post(post_id)
        if post["status"] in ("publishing", "published"):
            raise EditError("This video is already posted, so it can no longer be changed")
        with self.lock:
            if post_id not in self.sessions:
                saved = edit.load(self.config.data_dir, post_id)
                if saved:
                    library = self.library(post["account"])
                    project, exported = edit.clean(saved[0], library), saved[1]
                else:
                    # Made before the editor existed, so saving it gives it a new background.
                    story = stories.parse(json.loads(post["story"]), check_length=False)
                    account = self.config.account(post["account"])
                    project = exported = edit.from_story(story, account, seed=post_id)
                self.sessions[post_id] = Session(self, post, project, exported)
            return self.sessions[post_id]

    def posts(self) -> list[dict]:
        keys = ("id", "account", "format", "title", "status", "link", "error")
        rows = [{key: post[key] for key in keys} for post in self.store().posts()]
        return rows[::-1]

    def thumbnail(self, post_id: int) -> bytes:
        video = cv2.VideoCapture(self.post(post_id)["video"])
        try:
            found, frame = video.read()
        finally:
            video.release()
        if not found:
            raise NotFound("The video file is missing")
        small = cv2.resize(frame, (270, 480), interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", small)[1].tobytes()

    def add_media(self, name: str, stream, size: int) -> str:
        suffix = Path(name).suffix.lower()
        if suffix not in UPLOADS:
            raise EditError(f"{suffix or 'That'} files cannot be used here")
        if not 0 < size <= UPLOAD_LIMIT:
            raise EditError("That file is empty or larger than 2 GB")
        stem = re.sub(r"[^\w-]+", "-", Path(name).stem).strip("-")[:60] or "file"
        self.media.mkdir(parents=True, exist_ok=True)
        with self.lock:
            path, number = self.media / f"{stem}{suffix}", 2
            while path.exists():
                path, number = self.media / f"{stem}-{number}{suffix}", number + 1
            path.touch()
        try:
            with path.open("wb") as out:
                while size > 0:
                    chunk = stream.read(min(size, 1 << 20))
                    if not chunk:
                        raise EditError("The upload was cut off")
                    out.write(chunk)
                    size -= len(chunk)
            background.probe(path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path.name

    def decide(self, post_id: int, verdict: str) -> None:
        moves = {
            "approve": (("review",), "approved"),
            "reject": (("review", "approved"), "rejected"),
        }
        if verdict not in moves:
            raise EditError("A video can be approved or rejected")
        self.post(post_id)
        sources, target = moves[verdict]
        session = self.sessions.get(post_id)
        if verdict == "approve" and session and session.unsaved():
            raise EditError("Save this video first, so that your changes are the version posted")
        if not any(self.store().move(post_id, source, target) for source in sources):
            raise EditError(f"This video could not be {target}")


class Handler(BaseHTTPRequestHandler):
    studio: Studio
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:
        pass

    # --- Replies ---

    def _send(self, data: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, value: object, status: int = 200) -> None:
        self._send(json.dumps(value).encode(), "application/json", status)

    def _file(self, path: Path) -> None:
        if not path.is_file():
            raise NotFound("The file is missing")
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        # Browsers ask for parts of a video so that you can skip around in it.
        if match := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")):
            start = int(match[1])
            end = min(int(match[2]), size - 1) if match[2] else size - 1
            if start > end:
                self._send(b"", "text/plain", 416)
                return
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", TYPES[path.suffix])
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as source:
            source.seek(start)
            left = end - start + 1
            while left and (chunk := source.read(min(left, 1 << 20))):
                self.wfile.write(chunk)
                left -= len(chunk)

    def _body(self) -> dict:
        size = int(self.headers.get("Content-Length") or 0)
        if size > 4 << 20:
            raise EditError("That request is too large")
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            raise EditError("The request is not JSON") from None
        if not isinstance(body, dict):
            raise EditError("The request is not an object")
        return body

    # --- Routes ---

    def _trusted(self) -> bool:
        """Only this page may use the server, not another website open in the same browser."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in hosts:
            return False
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return False
        if self.command == "GET":
            return origin is None or urlsplit(origin).netloc in hosts
        # Other sites cannot set this header without a permission that is never given.
        return self.headers.get("X-Studio") == "1" and (
            origin is None or urlsplit(origin).netloc in hosts
        )

    def _route(self) -> None:
        url = urlsplit(self.path)
        if not self._trusted():
            self.close_connection = True
            self._json({"error": "Not allowed"}, 403)
            return
        for method, pattern, action in ROUTES:
            if method == self.command and (match := re.fullmatch(pattern, url.path)):
                action(self, *match.groups())
                return
        raise NotFound("Not found")

    def _handle(self) -> None:
        self.query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        try:
            self._route()
        except NotFound as error:
            self._fail(error, 404)
        except (EditError, ConfigError, stories.StoryError) as error:
            self._fail(error, 400)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True  # the page moved on
        except Exception as error:  # noqa: BLE001 - shown on the page, details in the terminal
            traceback.print_exc()
            self._fail(error, 500)

    def _fail(self, error: Exception, status: int) -> None:
        # Part of the request may still be unread, so this connection cannot be used again.
        self.close_connection = True
        self._json({"error": str(error) or type(error).__name__}, status)

    do_GET = do_POST = do_PUT = _handle

    def page(self) -> None:
        self._send(PAGE.read_bytes(), "text/html; charset=utf-8")

    def font(self, name: str) -> None:
        self._file(overlay.FONTS / name)

    def posts(self) -> None:
        self._json(self.studio.posts())

    def thumbnail(self, post_id: str) -> None:
        self._send(self.studio.thumbnail(int(post_id)), "image/jpeg")

    def video(self, post_id: str) -> None:
        self._file(Path(self.studio.post(int(post_id))["video"]))

    def decide(self, post_id: str) -> None:
        self.studio.decide(int(post_id), str(self._body().get("verdict")))
        self._json({"ok": True})

    def state(self, post_id: str) -> None:
        self._json(self.studio.session(int(post_id)).state())

    def change(self, post_id: str) -> None:
        session = self.studio.session(int(post_id))
        session.change(edit.clean(self._body(), session.library))
        self._json(session.state())

    def typed(self, post_id: str) -> None:
        session = self.studio.session(int(post_id))
        text = str(self._body().get("text") or "").strip()[:2000]
        if not text:
            raise EditError("Type what you would like to change")
        note = session.command(text)
        self._json(session.state() | {"note": note})

    def frame(self, post_id: str) -> None:
        try:
            t = float(self.query.get("t", "0"))
        except ValueError:
            raise EditError("t must be a number") from None
        self._send(self.studio.session(int(post_id)).frame(t if isfinite(t) else 0), "image/jpeg")

    def sound(self, post_id: str) -> None:
        self._file(self.studio.session(int(post_id)).sound())

    def start_export(self, post_id: str) -> None:
        session = self.studio.session(int(post_id))
        session.start_export(self._body().get("approve") is True)
        self._json(session.export)

    def export_state(self, post_id: str) -> None:
        session = self.studio.sessions.get(int(post_id))
        self._json(session.export if session else {"state": "idle", "done": 0, "error": ""})

    def upload(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        self._json({"name": self.studio.add_media(self.query.get("name", ""), self.rfile, size)})


ROUTES: list[tuple[str, str, Callable]] = [
    ("GET", r"/", Handler.page),
    ("GET", r"/fonts/(Poppins-\w+\.ttf)", Handler.font),
    ("GET", r"/api/posts", Handler.posts),
    ("GET", r"/api/posts/(\d+)/thumbnail", Handler.thumbnail),
    ("GET", r"/api/posts/(\d+)/video", Handler.video),
    ("POST", r"/api/posts/(\d+)/decide", Handler.decide),
    ("GET", r"/api/edit/(\d+)", Handler.state),
    ("PUT", r"/api/edit/(\d+)", Handler.change),
    ("POST", r"/api/edit/(\d+)/typed", Handler.typed),
    ("GET", r"/api/edit/(\d+)/frame", Handler.frame),
    ("GET", r"/api/edit/(\d+)/sound", Handler.sound),
    ("POST", r"/api/edit/(\d+)/export", Handler.start_export),
    ("GET", r"/api/edit/(\d+)/export", Handler.export_state),
    ("POST", r"/api/media", Handler.upload),
]


def server(config: Config, port: int, narrator=None) -> ThreadingHTTPServer:
    studio = Studio(config, narrator)
    handler = type("StudioHandler", (Handler,), {"studio": studio})
    made = ThreadingHTTPServer(("127.0.0.1", port), handler)
    made.daemon_threads = True
    return made


def serve(config: Config, port: int, post_id: int | None, browser: bool) -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg is not installed")
    try:
        running = server(config, port)
    except OSError as error:
        raise RuntimeError(f"Port {port} is in use. Try --port {port + 1}") from error
    address = f"http://127.0.0.1:{running.server_address[1]}/" + (f"#{post_id}" if post_id else "")
    print(f"The editor is open at {address}\nPress Ctrl+C to stop it.", flush=True)
    if browser:
        webbrowser.open(address)
    try:
        running.serve_forever()
    finally:
        running.server_close()
