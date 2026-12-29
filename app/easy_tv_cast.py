"""Easy TV Cast: show videos, music, photos or the computer's screen on a TV.

Works with Chromecast, Google TV and Android TV (Google Cast), and with Roku
(using the free "Media Assistant" channel).

The control window only listens on this computer. A second, separate server lets
the TV fetch the item being shown, at a random address, and nothing else.
"""
import ctypes, hashlib, ifaddr, json, os, re, secrets, shutil, socket, subprocess, sys
import tempfile, threading, time, uuid, webbrowser
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pychromecast
from pychromecast.controllers.dashcast import DashCastController
import zeroconf

import screen_share
import web_tools

ROKU_CHANNEL = "782875"          # Media Assistant, Roku Channel Store
ROKU_PORT = 8060
HLS = "application/x-mpegURL"
UI_PORT, MEDIA_PORT = int(os.environ.get("EASYTVCAST_PORT", 8775)), 8776      # tests use their own port
WINDOWS = sys.platform == "win32"
NO_WINDOW = {"creationflags": 0x08000000} if WINDOWS else {}
HERE = Path(__file__).resolve().parent
LOGS = HERE.parent / "logs"
WORK = None                                # temporary folder, made when the app starts

MIME = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".wmv": "video/x-ms-wmv",
    ".ts": "video/mp2t", ".mts": "video/mp2t", ".m2ts": "video/mp2t", ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg", ".flv": "video/x-flv", ".3gp": "video/3gpp",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
    ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".wma": "audio/x-ms-wma",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp",
    ".m3u8": "application/x-mpegURL", ".mpd": "application/dash+xml",
}


CastError = web_tools.WebError            # a problem worth showing to the person in plain words


def kind_of(mime):
    head = mime.split("/")[0]
    return head if head in ("audio", "image") else "video"


def local_ip_for(host):
    """The address of this computer as seen from the TV's network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((host, 9))
        return s.getsockname()[0]


# ---------------------------------------------------------------- TVs

class RokuTV:
    kind = "roku"

    def __init__(self, host, port=ROKU_PORT):
        self.host, self.base = host, f"http://{host}:{port}"
        info = ET.fromstring(self._call("/query/device-info", method="GET", timeout=4))
        get = lambda tag: (info.findtext(tag) or "").strip()
        self.id = "roku-" + (get("serial-number") or host)
        self.name = get("user-device-name") or get("friendly-device-name") or "Roku TV"
        self.model = " ".join(x for x in (get("vendor-name"), get("model-name")) if x)
        self.seen_playing, self.last = False, (0, 0)

    def _call(self, path, method="POST", timeout=8):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=b"" if method == "POST" else None)
        # The TV is on the local network, so never go through a proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise CastError(
                    "The Roku TV refused the command. On the TV, open Settings > System > Advanced "
                    "system settings > Control by mobile apps > Network access and choose Enabled.")
            raise CastError(f"The Roku TV answered with error {e.code}.")
        except OSError:
            raise CastError(f"Couldn't reach the TV at {self.host}. Is it on and on the same network?")

    def _has_channel(self):
        try:
            apps = ET.fromstring(self._call("/query/apps", method="GET"))
        except (CastError, ET.ParseError):
            return True          # Can't tell; let the launch itself decide.
        return any(a.get("id") == ROKU_CHANNEL for a in apps)

    def play(self, url, mime, title, live=False):
        if not self._has_channel():
            try:
                self._call(f"/install/{ROKU_CHANNEL}")
            except CastError:
                pass
            raise CastError("This Roku TV needs the free Media Assistant channel. Its page should now be "
                            "open on the TV: choose Add with the remote, then cast again.")
        ext = {"application/x-mpegURL": "hls", "application/dash+xml": "dash", "audio/mpeg": "mp3",
               "audio/mp4": "m4a", "audio/aac": "aac", "audio/flac": "flac", "audio/wav": "wav",
               "audio/ogg": "ogg", "video/x-matroska": "mkv"}.get(mime, "mp4")
        if kind_of(mime) == "audio":
            q = {"u": url, "t": "a", "songName": title, "songFormat": ext}
        else:
            q = {"u": url, "t": "v", "videoName": title, "videoFormat": ext}
        self.seen_playing, self.last = False, (0, 0)
        self._call(f"/launch/{ROKU_CHANNEL}?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote))

    def command(self, name):
        key = {"toggle": "Play", "back": "Rev", "forward": "Fwd", "stop": "Home",
               "volup": "VolumeUp", "voldown": "VolumeDown", "mute": "VolumeMute"}[name]
        self._call(f"/keypress/{key}")

    def status(self):
        ms = lambda tag: int((re.match(r"\d+", p.findtext(tag) or "") or [0])[0]) / 1000
        p = ET.fromstring(self._call("/query/media-player", method="GET", timeout=3))
        state = p.get("state", "")
        if state in ("play", "pause"):
            self.seen_playing, self.last = True, (ms("position"), ms("duration"))
        pos, dur = self.last
        ended = (state in ("close", "stop", "none", "finished") and self.seen_playing
                 and dur > 0 and pos >= dur - 6)
        name = {"play": "playing", "pause": "paused", "buffer": "buffering",
                "startup": "buffering"}.get(state, "idle")
        return {"state": "ended" if ended else name, "position": pos, "duration": dur,
                "failed": p.get("error") == "true"}

    def close(self):
        pass


class PageViewer(DashCastController):
    """DashCast never answers, so success means it launched and the address went out."""

    def __init__(self):
        super().__init__()
        self.sent = threading.Event()

    def send_message(self, *args, **kwargs):
        super().send_message(*args, **kwargs)
        self.sent.set()


class GoogleTV:
    kind = "cast"

    def __init__(self, host, name=None, model=None, uid=None, port=8009):
        self.host, self.port = host, port
        self.uid = uid or uuid.uuid5(uuid.NAMESPACE_DNS, host)
        self.id, self.name, self.model = f"cast-{self.uid}", name or f"TV at {host}", model or "Google Cast"
        self.cast, self.fresh = None, False

    def _connect(self):
        if self.cast and self.cast.socket_client.is_connected:
            return self.cast
        self.close()
        cast = pychromecast.get_chromecast_from_host(
            (self.host, self.port, self.uid, self.model, self.name), tries=2, retry_wait=1, timeout=8)
        try:
            cast.wait(timeout=12)
        except Exception:
            cast.disconnect(timeout=1)
            raise CastError(f"Couldn't connect to {self.name}. Check that the TV is on and awake.")
        self.cast = cast
        return cast

    def play(self, url, mime, title, live=False):
        mc = self._connect().media_controller
        done, result = threading.Event(), {}

        def loaded(sent, response):
            result.update(sent=sent, response=response or {})
            done.set()
        self.fresh = False
        mc.status.idle_reason = None        # the library keeps the previous item's reason
        mc.play_media(url, mime, title=title, stream_type="LIVE" if live else "BUFFERED", callback_function=loaded)
        if done.wait(25):
            kind = result["response"].get("type")
            if not result["sent"] or kind in ("LOAD_FAILED", "LOAD_CANCELLED", "INVALID_REQUEST"):
                raise CastError("The TV couldn't open this. Try once more. If it keeps happening, run the Easy TV Cast "
                                "setup file again and choose Yes when Windows asks for permission.")
        self.fresh = True

    def play_page(self, url, force):
        """Open a web page with DashCast, a free public cast app for showing pages."""
        cast = self._connect()
        self.fresh = False
        page = PageViewer()
        cast.register_handler(page)
        try:
            page.load_url(url, force=force)
            if not page.sent.wait(20):
                raise CastError("The TV couldn't open its web page viewer.")
        finally:
            cast.unregister_handler(page)

    def command(self, name):
        cast = self._connect()
        mc = cast.media_controller
        if name == "toggle":
            mc.play() if mc.status.player_is_paused else mc.pause()
        elif name in ("back", "forward"):
            now = mc.status.adjusted_current_time or 0
            mc.seek(max(0, now + (-10 if name == "back" else 30)))
        elif name == "stop":
            cast.quit_app()
        elif name == "mute":
            cast.set_volume_muted(not cast.status.volume_muted)
        else:
            cast.volume_up(0.05) if name == "volup" else cast.volume_down(0.05)

    def seek(self, seconds):
        self._connect().media_controller.seek(seconds)

    def status(self):
        idle = {"state": "idle", "position": 0, "duration": 0, "failed": False}
        if not self.cast or not self.fresh:
            return idle
        s = self.cast.media_controller.status
        state = {"PLAYING": "playing", "PAUSED": "paused", "BUFFERING": "buffering"}.get(s.player_state, "idle")
        if state == "idle" and s.idle_reason == "FINISHED":
            state = "ended"
        return {"state": state, "position": s.adjusted_current_time or 0, "duration": s.duration or 0,
                "failed": state == "idle" and s.idle_reason == "ERROR"}

    def close(self):
        if self.cast:
            self.cast.disconnect(timeout=1)
            self.cast = None


# ---------------------------------------------------------------- discovery

class Finder:
    def __init__(self):
        self.tvs, self.lock = {}, threading.Lock()
        self.zconf = self.browser = None
        self.scanning = False

    def add(self, tv):
        with self.lock:
            old = self.tvs.get(tv.id)
            if old and old.host == tv.host:      # keep the live connection
                old.name, old.model = tv.name, tv.model
                return old
            self.tvs[tv.id] = tv
        if old:
            old.close()
        return tv

    def _cast_seen(self, uid, _service=None):
        i = self.browser.devices.get(uid)
        if i and i.cast_type != "group":
            maker = i.manufacturer if i.manufacturer and i.manufacturer not in (i.model_name or "") else ""
            self.add(GoogleTV(i.host, i.friendly_name, f"{maker} {i.model_name or ''}".strip(), uid, i.port))

    def start(self):
        try:
            self.zconf = zeroconf.Zeroconf(ip_version=zeroconf.IPVersion.V4Only)
            listener = pychromecast.discovery.SimpleCastListener(self._cast_seen, None, self._cast_seen)
            self.browser = pychromecast.discovery.CastBrowser(listener, self.zconf)
            self.browser.start_discovery()
        except OSError as e:
            print("Google Cast discovery is unavailable:", e)
        self.scan()

    def scan(self):
        if not self.scanning:
            self.scanning = True
            threading.Thread(target=self._scan_roku, daemon=True).start()

    def _scan_roku(self):
        msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
               "MX: 2\r\nST: roku:ecp\r\n\r\n").encode()
        ips = [ip.ip for a in ifaddr.get_adapters() for ip in a.ips
               if ip.is_IPv4 and not ip.ip.startswith("169.254.")]
        socks, hosts = [], {}
        for ip in ips:                           # ask on every adapter (Wi-Fi, Ethernet...)
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.bind((ip, 0))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                s.settimeout(0.05)
                for _ in range(2):
                    s.sendto(msg, ("239.255.255.250", 1900))
                socks.append(s)
            except OSError:
                s.close()
        end = time.time() + 4
        while socks and time.time() < end:
            for s in socks:
                try:
                    data, addr = s.recvfrom(4096)
                except OSError:
                    continue
                if b"roku" in data.lower():
                    hosts[addr[0]] = True
        for s in socks:
            s.close()
        for host in hosts:
            try:
                self.add(RokuTV(host))
            except (CastError, ET.ParseError):
                pass
        self.scanning = False

    def add_by_ip(self, host):
        if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
            raise CastError("Enter the TV's IP address, such as 192.168.1.42.")
        try:
            return self.add(RokuTV(host))
        except (CastError, ET.ParseError):
            pass
        try:
            socket.create_connection((host, 8009), timeout=3).close()
        except OSError:
            raise CastError(f"No Roku or Google TV answered at {host}. Check the address and that the TV is on.")
        for tv in self.tvs.values():
            if tv.host == host:
                return tv
        return self.add(GoogleTV(host))


# ---------------------------------------------------------------- conversion

def find_ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


FFMPEG = find_ffmpeg()


def probe(path):
    """Video codec, audio codec, pixel format and length, read from ffmpeg's own report."""
    out = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, **NO_WINDOW).stderr
    video = next((m for m in re.finditer(r"Stream #.*?Video: (\w+)(.*)", out)
                  if "attached pic" not in m[2]), None)
    audio = re.search(r"Stream #.*?Audio: (\w+)", out)
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    return {"v": video[1] if video else None, "pix": video[2] if video else "",
            "a": audio[1] if audio else None,
            "secs": int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0}


def conversion_for(path, tv_kind):
    """(ffmpeg arguments, output suffix, seconds), or None when the TV can play the file as it is."""
    ext = path.suffix.lower()
    kind = kind_of(MIME[ext])
    if kind == "image":
        if tv_kind == "cast":
            return None
        # The Roku channel has no photo mode, so a photo becomes a 10-minute still video.
        fit = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
        return (["-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-vf", fit,
                 "-r", "5", "-t", "600"], ".mp4", 600)
    if kind == "audio":
        if ext in (".mp3", ".m4a", ".aac", ".flac", ".wav") or (tv_kind == "cast" and ext in (".ogg", ".opus")):
            return None
        need = FFMPEG and probe(path)
        return ["-vn", "-c:a", "libmp3lame", "-q:a", "2"], ".mp3", need["secs"] if need else 0
    if not FFMPEG:
        return None if ext in (".mp4", ".m4v", ".webm") else ([], ".mp4", 0)
    p = probe(path)
    if ext == ".webm" and tv_kind == "cast" and p["v"] in ("vp8", "vp9"):
        return None
    ten_bit_h264 = p["v"] == "h264" and ("10le" in p["pix"] or "yuv422" in p["pix"] or "yuv444" in p["pix"])
    video_ok = p["v"] in ("h264", "hevc") and not ten_bit_h264
    audio_ok = p["a"] in (None, "aac", "mp3")
    if ext in (".mp4", ".m4v") and video_ok and audio_ok:
        return None
    args = ["-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn"]
    if video_ok:
        args += ["-c:v", "copy"] + (["-tag:v", "hvc1"] if p["v"] == "hevc" else [])
    else:
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                 "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"]
    args += ["-c:a", "copy"] if audio_ok else ["-c:a", "aac", "-ac", "2", "-b:a", "192k"]
    return args + ["-movflags", "+faststart"], ".mp4", p["secs"]


# ---------------------------------------------------------------- the app

class App:
    def __init__(self):
        self.finder = Finder()
        self.items, self.shared = [], {}          # the list; address token -> file for the TV
        self.current = self.tv = None
        self.phase, self.progress, self.error = "idle", 0, ""
        self.unseen = 0                           # seconds since the window last checked in
        self.job, self.proc = 0, None             # job number lets a newer cast cancel an older one
        self.lock = threading.RLock()
        self.fetched, self.sent_at, self.live = 0, 0, {}      # fetched: when the TV last asked for data
        self.screens = screen_share.monitors()
        threading.Thread(target=self._watch, daemon=True).start()

    # -- list
    def add(self, source):
        path = Path(source)
        if not path.is_file():
            raise CastError(f"That file can't be found: {path.name}")
        mime = MIME.get(path.suffix.lower())
        if not mime or path.suffix.lower() in (".m3u8", ".mpd"):
            raise CastError(f"{path.name} isn't a video, music or photo file.")
        item = {"path": path}
        item.update(id=secrets.token_hex(4), name=path.stem, mime=mime, kind=kind_of(mime))
        with self.lock:
            self.items.append(item)
        return item

    def show_files(self, files, tv_id):
        """Replace the list with these files and start the first one."""
        if not files:
            return
        if tv_id not in self.finder.tvs:
            raise CastError("The TV isn't ready yet. Press Look again.")
        old, self.items = self.items, []
        try:
            for f in files:
                self.add(f)
        except CastError:
            self.items = old
            raise
        self.play(self.items[0]["id"], tv_id)

    def show_page(self, url, tv_id):
        """Put a web page, or a link to a video, on the TV."""
        url = web_tools.normal(url)
        u = urllib.parse.urlparse(url)
        if any(h in u.netloc.lower() for h in ("youtube.", "youtu.be", "netflix.", "hulu.", "disneyplus.")):
            raise CastError("This site can't be sent straight to the TV. Open it on this computer, then use "
                            "Show my computer on the TV.")
        web_tools.require_safe(url)
        mime, force = MIME.get(Path(u.path).suffix.lower()), False
        if not mime:
            mime, force = self._inspect(url)
        self.play(None, tv_id, {"id": "web", "name": urllib.parse.unquote(Path(u.path).name) or u.netloc, "mime": mime,
                                "path": None, "url": url, "force": force,
                                "kind": "web" if mime == "text/html" else kind_of(mime)})

    @staticmethod
    def _inspect(url):
        """(type, force). Force means the page refuses to be shown inside another page."""
        headers = None
        for method in ("HEAD", "GET"):
            try:
                req = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0"})
                with web_tools.open_page(req, 8) as r:
                    headers = r.headers
                break
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    raise CastError("That address doesn't exist. Check the link.")
                if 300 <= e.code < 400:
                    raise CastError("This site keeps sending the app in circles, so it can't be opened here.")
            except CastError:
                raise
            except (OSError, ValueError):
                raise CastError("Couldn't open that link to check what it is.")
        if headers is None:
            return "text/html", True             # it won't talk to this app; let the TV try
        mime = headers.get_content_type().lower()
        if mime in ("application/vnd.apple.mpegurl", "application/x-mpegurl"):
            return "application/x-mpegURL", False
        if mime.split("/")[0] in ("video", "audio", "image"):
            return mime, False
        if mime in ("text/html", "application/xhtml+xml"):
            blocks = headers.get("X-Frame-Options") or "frame-ancestors" in (
                headers.get("Content-Security-Policy") or "").lower()
            return "text/html", bool(blocks) or url.lower().startswith("http:")
        raise CastError("That link isn't a web page, video, audio or photo.")

    def step(self, by):
        ids = [i["id"] for i in self.items]
        if self.tv and self.current and self.current["id"] in ids:
            at = ids.index(self.current["id"]) + by
            if 0 <= at < len(ids):
                self.play(ids[at], self.tv.id)

    # -- casting
    def share_screen(self, index, tv_id):
        self.play(None, tv_id, {"id": "screen", "name": "Your computer screen", "kind": "screen",
                                "path": None, "index": int(index)})

    def play(self, item_id, tv_id, item=None):
        item = item or next((i for i in self.items if i["id"] == item_id), None)
        tv = self.finder.tvs.get(tv_id)
        if not item:
            raise CastError("That item is no longer in the list.")
        if not tv:
            raise CastError("Choose a TV first.")
        with self.lock:
            self._cancel()
            self.current, self.tv = item, tv
            self.phase, self.progress, self.error, self.fetched, self.live = "preparing", 0, "", 0, {}
            job = self.job
        threading.Thread(target=self._run, args=(job, item, tv), daemon=True).start()

    def _cancel(self):
        self.job += 1
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def _run(self, job, item, tv):
        try:
            if item["kind"] == "screen":
                return self._run_screen(job, item, tv)
            if item.get("url"):
                return self._run_link(job, item, tv)
            path = self._prepare(job, item["path"], tv.kind)
            if job != self.job:
                return
            mime = MIME[path.suffix.lower()]
            token = secrets.token_urlsafe(12) + path.suffix.lower()
            self.shared = {token: path}          # only the current item is reachable
            url = f"http://{local_ip_for(tv.host)}:{self.media_port}/{token}"
            with self.lock:
                if job != self.job:
                    return
                self.phase, self.sent_at = "sending", time.time()
            tv.play(url, mime, item["name"])
            with self.lock:
                if job == self.job:
                    self.phase = "casting"
        except Exception as e:
            if not isinstance(e, CastError):
                print("Cast failed:", repr(e))
            with self.lock:
                if job == self.job:
                    self.phase = "error"
                    self.error = str(e) if isinstance(e, CastError) else "Something went wrong. Please try again."

    def _run_link(self, job, item, tv):
        if item["kind"] in ("web", "image") and tv.kind == "roku":
            raise CastError("Roku TVs can't open web pages by themselves. Open the page on this computer, then use "
                            "Show my computer on the TV.")
        with self.lock:
            if job != self.job:
                return
            self.phase, self.sent_at = "sending", time.time()
        if item["kind"] == "web":
            tv.play_page(item["url"], item["force"])
        else:
            tv.play(item["url"], item["mime"], item["name"])
        with self.lock:
            if job == self.job:
                self.phase = "casting"

    def _run_screen(self, job, item, tv):
        if not FFMPEG:
            raise CastError("Screen sharing needs ffmpeg, which isn't installed.")
        folder = Path(tempfile.mkdtemp(prefix="screen_", dir=WORK))
        with open(LOGS / "screen-log.txt", "wb") as log:
            proc, sound = screen_share.start(FFMPEG, folder, item["index"], log)
        if not proc:
            raise CastError("Windows didn't let this app show your screen. Restart the computer and try again.")
        with self.lock:
            if job != self.job:
                proc.kill()
                return
            self.proc = proc
            token = secrets.token_urlsafe(12)
            self.shared = {token: folder}
            self.phase, self.sent_at = "sending", time.time()
            item["name"] = "Your computer screen" if sound else "Your computer screen (no sound)"
        try:
            tv.play(f"http://{local_ip_for(tv.host)}:{self.media_port}/{token}/live.m3u8", HLS, "Computer screen", live=True)
        except Exception:
            proc.kill()
            raise
        with self.lock:
            if job == self.job:
                self.phase = "casting"

    def _prepare(self, job, path, tv_kind):
        plan = conversion_for(path, tv_kind)
        if not plan:
            return path
        if not FFMPEG:
            raise CastError("This format has to be converted first, and the converter (ffmpeg) isn't installed.")
        args, suffix, secs = plan
        st = path.stat()
        key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime}|{args}".encode()).hexdigest()[:16]
        done, part = WORK / (key + suffix), WORK / f"{key}.{job}.part{suffix}"
        if done.exists():
            return done
        with self.lock:
            if job != self.job:
                return path
            self.phase = "converting"
            loop = ["-loop", "1", "-framerate", "5"] if kind_of(MIME[path.suffix.lower()]) == "image" else []
            log = open(WORK / "ffmpeg.log", "wb")
            proc = self.proc = subprocess.Popen(
                [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y",
                 *loop, "-i", str(path), *args, str(part)],
                stdout=subprocess.PIPE, stderr=log, stdin=subprocess.DEVNULL, text=True, **NO_WINDOW)
        with log:
            for line in proc.stdout:
                m = re.match(r"out_time_us=(\d+)", line)
                if m and secs and job == self.job:
                    self.progress = min(99, int(int(m[1]) / 1e4 / secs))
            code = proc.wait()
        if job != self.job:
            part.unlink(missing_ok=True)
            return path
        if code:
            part.unlink(missing_ok=True)
            raise CastError("This file can't be shown. It may be damaged or copy-protected.")
        part.replace(done)
        return done

    def command(self, name, value=None):
        if name == "stop":
            with self.lock:
                self._cancel()
                was, self.phase, self.error = self.phase, "idle", ""
            if self.tv and was not in ("preparing", "converting"):
                self.tv.command("stop")
        elif not self.tv:
            raise CastError("Nothing is casting yet.")
        elif name == "seek":
            if self.tv.kind == "cast":
                self.tv.seek(float(value))
        else:
            self.tv.command(name)

    def _watch(self):
        """Follow playback, explain silent failures and move to the next item."""
        while True:
            time.sleep(1)
            tv, item, job = self.tv, self.current, self.job
            if self.phase != "casting":
                continue
            try:
                live = tv.status()
            except Exception:
                continue
            with self.lock:
                if job != self.job:
                    continue
                self.live = live
                screen = item["kind"] == "screen"
                if screen and self.proc.poll() is not None:
                    self.phase, self.error = "error", "Showing your screen stopped. Press the button to start it again."
                elif screen and self.fetched and time.time() - self.fetched > 45:
                    self._cancel()               # the TV moved on, so stop recording the screen
                    self.phase = "idle"
                elif live["failed"]:
                    if screen:
                        self._cancel()
                    self.phase, self.error = "error", "The TV stopped with an error while playing this item."
                elif (item["path"] or screen) and not self.fetched and time.time() - self.sent_at > 12:
                    self.phase = "error"
                    self.error = ("The TV can't reach this computer. Run the Easy TV Cast setup file again and "
                                  "choose Yes when Windows asks for permission.")
                elif live["state"] == "ended" and not screen:
                    ids = [i["id"] for i in self.items]
                    at = ids.index(item["id"]) + 1 if item["id"] in ids else len(ids)
                    if at < len(ids) and item["kind"] != "image":
                        self.play(ids[at], tv.id)
                    else:
                        self.phase = "idle"

    def state(self):
        with self.lock:
            tvs = sorted(self.finder.tvs.values(), key=lambda t: t.name.lower())
            return {"tvs": [{"id": t.id, "name": t.name, "model": t.model, "kind": t.kind, "host": t.host} for t in tvs],
                    "scanning": self.finder.scanning,
                    "screens": [f"{w} × {h}" for _, _, w, h in self.screens],
                    "items": [{"id": i["id"], "name": i["name"], "kind": i["kind"],
                               "at": n} for n, i in enumerate(self.items)],
                    "current": self.current and {k: self.current[k] for k in ("id", "name", "kind")},
                    "tv": self.tv and {"id": self.tv.id, "name": self.tv.name, "kind": self.tv.kind},
                    "phase": self.phase, "progress": self.progress, "error": self.error, "live": self.live}


APP = None
TOKEN = secrets.token_urlsafe(16)
# ---------------------------------------------------------------- servers

class MediaHandler(BaseHTTPRequestHandler):
    """Serves the item being cast to the TV, with the byte ranges TVs need for seeking."""
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self._serve(False)

    def do_GET(self):
        self._serve(True)

    def _head(self, code, headers):
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, str(v))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def _serve(self, body):
        token, _, name = self.path.split("?")[0].lstrip("/").partition("/")
        path = APP.shared.get(token)
        if path and path.is_dir():
            path = path / name if re.fullmatch(r"live\.m3u8|s\d+\.ts", name) else None
        elif name:
            path = None
        if not path or not path.is_file():
            return self._head(404, {"Content-Length": 0})
        APP.fetched = time.time()
        if path.suffix == ".m3u8":               # rewritten every second, so read it in one go
            data = path.read_bytes()
            self._head(200, {"Content-Type": HLS, "Content-Length": len(data), "Cache-Control": "no-store"})
            if body:
                self.wfile.write(data)
            return
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
            else:
                start = max(0, size - int(m[2]))
            if start > end or start >= size:
                return self._head(416, {"Content-Range": f"bytes */{size}", "Content-Length": 0})
            code = 206
        headers = {"Content-Type": MIME[path.suffix.lower()], "Accept-Ranges": "bytes",
                   "Content-Length": end - start + 1}
        if code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        self._head(code, headers)
        if not body:
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 18, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except OSError:
            self.close_connection = True       # the TV hung up, which is normal when seeking


class PanelHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, code, body, mime="application/json"):
        data = body if isinstance(body, bytes) else body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self, need_token):
        # Stops websites open in the browser from driving the TV.
        port = self.server.server_address[1]
        return (self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
                and (not need_token or self.headers.get("X-Token") == TOKEN))

    def do_GET(self):
        if self.path == "/" and self._allowed(False):
            page = (HERE / "panel.html").read_text(encoding="utf-8")
            self._reply(200, page.replace("__TOKEN__", TOKEN), "text/html; charset=utf-8")
        elif self.path == "/icon.ico" and self._allowed(False):
            self._reply(200, (HERE / "icon.ico").read_bytes(), "image/x-icon")
        elif self.path == "/api/hello" and self._allowed(False):
            self._reply(200, {"app": APP_NAME})
        elif self.path == "/api/state" and self._allowed(True):
            APP.unseen = 0
            self._reply(200, APP.state())
        else:
            self._reply(404, {"error": "Not found"})

    def do_POST(self):
        if not self._allowed(True):
            return self._reply(403, {"error": "Close this window and open Easy TV Cast again."})
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            out = {}
            if self.path == "/api/files":
                APP.show_files(pick_files(), d.get("tv"))
            elif self.path == "/api/screen":
                APP.share_screen(d["index"], d.get("tv"))
            elif self.path == "/api/scan":
                APP.finder.scan()
            elif self.path == "/api/tv":
                out["id"] = APP.finder.add_by_ip(d["host"].strip()).id
            elif self.path == "/api/step":
                APP.step(1 if d["by"] > 0 else -1)
            elif self.path == "/api/command":
                APP.command(d["name"], d.get("value"))
            elif self.path == "/api/open":
                webbrowser.open(BIRDS[d["name"]])
            elif self.path == "/api/visit":
                url = web_tools.normal(d["url"])
                web_tools.require_safe(url)
                webbrowser.open(url)
            elif self.path == "/api/page":
                APP.show_page(d["url"], d.get("tv"))
            elif self.path == "/api/games":
                out["games"], out["missing"] = web_tools.all_games()
            elif self.path == "/api/site":
                out = web_tools.safety_demo() if d.get("demo") else web_tools.read_site(d["url"])
            elif self.path == "/api/sites":
                if d.get("save"):
                    web_tools.save_site(d["save"], d.get("title") or "")
                if d.get("forget"):
                    web_tools.forget_site(d["forget"])
                out["sites"], out["filter"] = web_tools.load_sites(), web_tools.filter_on()
            else:
                return self._reply(404, {"error": "Not found"})
            self._reply(200, out)
        except CastError as e:
            self._reply(400, {"error": str(e)})
        except Exception as e:
            print("Error:", repr(e))
            self._reply(500, {"error": "Something went wrong. Please try again."})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS         # on Windows this would let two copies share a port

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def serve(host, port, handler):
    for p in (port, 0):
        try:
            server = Server((host, p), handler)
            break
        except OSError:
            if p == 0:
                raise
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


# ---------------------------------------------------------------- Windows pieces

APP_NAME = "Easy TV Cast"
BIRDS = {"explore": "https://explore.org/livecams/birds",
         "cornell": "https://www.youtube.com/@CornellBirdCams",
         "eagles": "https://www.nps.gov/chis/learn/photosmultimedia/bald-eagle-webcam.htm"}


def split_picked(text):
    """Windows returns one full path, or a folder followed by file names."""
    parts = text.split("\0\0")[0].split("\0")
    return [p for p in parts if p] if len(parts) == 1 else [os.path.join(parts[0], p) for p in parts[1:]]


def pick_files():
    """The normal Windows 'Open' window. Returns [] when it's cancelled."""
    from ctypes import wintypes as w

    class OpenFileName(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("owner", w.HWND), ("instance", w.HINSTANCE), ("filter", ctypes.c_void_p),
                    ("custom", w.LPWSTR), ("custom_size", w.DWORD), ("filter_index", w.DWORD),
                    ("file", ctypes.c_void_p), ("file_size", w.DWORD), ("title_out", w.LPWSTR),
                    ("title_size", w.DWORD), ("folder", w.LPCWSTR), ("title", w.LPCWSTR), ("flags", w.DWORD),
                    ("offset", w.WORD), ("ext_offset", w.WORD), ("def_ext", w.LPCWSTR), ("data", w.LPARAM),
                    ("hook", ctypes.c_void_p), ("template", w.LPCWSTR), ("reserved", ctypes.c_void_p),
                    ("reserved2", w.DWORD), ("flags_ex", w.DWORD)]
    exts = ";".join("*" + e for e in MIME if e not in (".m3u8", ".mpd"))
    kinds = ctypes.create_unicode_buffer(f"Videos, music and photos\0{exts}\0")
    picked = ctypes.create_unicode_buffer(65536)
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = w.HWND
    box = OpenFileName(size=ctypes.sizeof(OpenFileName), owner=user32.GetForegroundWindow(),
                       filter=ctypes.addressof(kinds), filter_index=1, file=ctypes.addressof(picked),
                       file_size=len(picked), title="Choose what to show on the TV",
                       # several files, Explorer style, must exist, hide read-only, keep the current folder
                       flags=0x200 | 0x80000 | 0x1000 | 0x4 | 0x8)
    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(box)):
        return split_picked(picked[:])
    if ctypes.windll.comdlg32.CommDlgExtendedError():
        raise CastError("That was too many files at once. Please choose fewer.")
    return []


def open_window(url):
    """Show the controls in a window of their own (Edge or Chrome), or else in the usual browser."""
    import winreg
    for exe in ("msedge.exe", "chrome.exe"):
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                path = winreg.QueryValue(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}")
                subprocess.Popen([path.strip('"'), f"--app={url}", "--window-size=900,900"])
                return
            except OSError:
                pass
    webbrowser.open(url)


def already_running():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{UI_PORT}/api/hello", timeout=2) as r:
            return json.load(r).get("app") == APP_NAME
    except (OSError, ValueError, AttributeError):
        return False


def keep_awake(on, screen):
    """Stop the computer going to sleep part-way through a film."""
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x1 if on else 0) | (0x2 if on and screen else 0))


def main():
    global APP, WORK
    LOGS.mkdir(exist_ok=True)
    if sys.stdout is None or "--log" in sys.argv:              # started from the desktop icon: no window to print to
        sys.stdout = sys.stderr = open(LOGS / "app-log.txt", "w", encoding="utf-8", buffering=1)
    if already_running():
        return None if "--no-window" in sys.argv else open_window(f"http://127.0.0.1:{UI_PORT}/")
    local = "--local" in sys.argv                 # for testing: stay off the network
    for old in [] if local else Path(tempfile.gettempdir()).glob("easytvcast_*"):    # left by a crash or power cut
        shutil.rmtree(old, ignore_errors=True)
    WORK = Path(tempfile.mkdtemp(prefix="easytvcast_"))
    APP = App()
    APP.media_port = serve("127.0.0.1" if local else "0.0.0.0", MEDIA_PORT, MediaHandler)
    url = f"http://127.0.0.1:{serve('127.0.0.1', UI_PORT, PanelHandler)}/"
    if not local:
        APP.finder.start()
    print(f"{APP_NAME} is running at {url}", flush=True)
    if "--no-window" not in sys.argv:
        open_window(url)
    try:
        # Close by itself three minutes after the window is closed, unless something is on the TV.
        # Counting seconds here, not clock time, means sleep doesn't look like a closed window.
        while APP.unseen < 180:
            time.sleep(1)
            busy = APP.phase not in ("idle", "error")
            keep_awake(busy, busy and APP.current["kind"] == "screen")
            APP.unseen = 0 if busy else APP.unseen + 1
    except KeyboardInterrupt:
        pass
    finally:
        APP._cancel()
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
