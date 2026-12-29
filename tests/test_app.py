"""Runs the real app against a pretend Roku TV on this computer. Nothing reaches a real TV.
   python tests/test_app.py [path to python.exe] [path to easy_tv_cast.py]"""
import json, os, re, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.argv[1] if len(sys.argv) > 1 else sys.executable
APP = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "app" / "easy_tv_cast.py")
os.environ["EASYTVCAST_PORT"] = "8785"       # so a copy that is already open is left alone
sys.path.insert(0, str(ROOT / "app"))
import easy_tv_cast as engine

TV = {"url": None, "state": "close", "keys": []}


class FakeRoku(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def answer(self, body=""):
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        self.answer({"/query/device-info": "<d><serial-number>1</serial-number><user-device-name>Test TV</user-device-name></d>",
                     "/query/apps": '<apps><app id="782875">Media Assistant</app></apps>',
                     "/query/media-player": f'<player state="{TV["state"]}"><position>1000 ms</position><duration>60000 ms</duration></player>'
                     }.get(self.path, ""))

    def do_POST(self):
        if self.path.startswith("/launch/"):
            TV.update(url=dict(urllib.parse.parse_qsl(self.path.split("?")[1]))["u"], state="play")
        else:
            TV["keys"].append(self.path.rsplit("/", 1)[1])
        self.answer()


def fetch(url, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def wait(test, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.1)
    return False


def check(name, ok):
    print("ok  " if ok else "FAIL", name, flush=True)
    check.failed |= not ok
check.failed = False


def engine_tests(tmp):
    check("one picked file", engine.split_picked("C:\\a b.mp4\0\0junk") == ["C:\\a b.mp4"])
    check("several picked files", engine.split_picked("C:\\x\0a.mp4\0b.jpg\0\0") == ["C:\\x\\a.mp4", "C:\\x\\b.jpg"])
    make = lambda name, *a: subprocess.run([engine.FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                                            "testsrc=duration=2:size=320x240:rate=10", *a, str(tmp / name)], check=True)
    make("good.mp4", "-pix_fmt", "yuv420p"); make("old.avi", "-c:v", "mpeg4"); make("photo.jpg", "-frames:v", "1")
    (tmp / "note.txt").write_text("x"); (tmp / "broken.avi").write_bytes(b"not a video")
    engine.WORK = tmp / "work"; engine.WORK.mkdir()
    app = engine.APP = engine.App()
    app.media_port = engine.serve("127.0.0.1", 0, engine.MediaHandler)
    tv = app.finder.add_by_ip("127.0.0.1").id

    def show(*names):
        TV["url"] = None
        app.show_files([str(tmp / n) for n in names], tv)
        return wait(lambda: app.phase in ("casting", "error"), 40) and app.phase == "casting"
    check("plays an mp4", show("good.mp4", "old.avi"))
    whole = (tmp / "good.mp4").read_bytes()
    check("TV gets the whole file", fetch(TV["url"]) == (200, whole))
    check("TV can skip about", fetch(TV["url"], Range="bytes=10-19") == (206, whole[10:20]))
    check("nothing else is shared", fetch(TV["url"].rsplit("/", 1)[0] + "/good.mp4")[0] == 404)
    first = TV["url"]; app.step(1)
    check("Next converts and plays an avi", wait(lambda: TV["url"] != first and app.phase == "casting") and TV["url"].endswith(".mp4"))
    check("previous item is no longer shared", fetch(first)[0] == 404)
    check("shows a photo", show("photo.jpg"))
    app.command("volup"); app.command("stop")
    check("volume and Stop reach the TV", TV["keys"] == ["VolumeUp", "Home"] and app.phase == "idle")
    check("a damaged file is explained", not show("broken.avi") and "damaged" in app.error)
    try:
        show("note.txt"); said = ""
    except engine.CastError as e:
        said = str(e)
    check("a wrong file type is explained", "isn't a video" in said)
    app.play(None, tv, {"id": "web", "name": "x", "kind": "web", "mime": "text/html", "path": None, "url": "https://x.test/", "force": False})
    check("Roku explains it can't open web pages", wait(lambda: app.phase == "error") and "Show my computer" in app.error)
    chrome = engine.GoogleTV("127.0.0.1"); chrome.play_page = lambda url, force: TV.update(url=url)
    app.finder.add(chrome); app.play(None, chrome.id, dict(app.current))
    check("a web page goes to a Chromecast", wait(lambda: app.phase == "casting") and TV["url"] == "https://x.test/")
    app._cancel()
    import web_tools
    web_tools.SITES_FILE = tmp / "sites.json"; web_tools.SAFETY.host = lambda name: "bad" if "evil" in name else "ok"
    web_tools.save_site("birds.example", "Birds"); saved = web_tools.load_sites(); web_tools.forget_site(saved[0]["url"])
    check("websites are saved and removed", saved == [{"url": "https://birds.example", "title": "Birds"}] and not web_tools.load_sites())
    def fake(league):
        if league == "NHL":
            raise web_tools.WebError("down")
        return [{"league": league, "state": "in" if league == "NBA" else "pre", "date": "2026-01-01"}]
    real, web_tools.games = web_tools.games, fake
    found, missing = web_tools.all_games(); web_tools.games = real
    check("all games together, live first", len(found) == 7 and found[0]["league"] == "NBA" and missing == ["NHL"])
    out = web_tools.sort_links("https://a.example/", "A", [("/cam", "Cam"), ("https://evil.example/", "Bad")], "https://a.example/", True)
    check("unsafe links are blocked", [x["url"] for x in out["links"]] == ["https://a.example/cam"] and len(out["blocked"]) == 1)


def program_tests():
    proc = subprocess.Popen([PY, APP, "--no-window", "--local"])
    base = "http://127.0.0.1:8785"

    def up():
        try:
            return json.loads(fetch(base + "/api/hello")[1])["app"] == "Easy TV Cast"
        except (OSError, ValueError):
            return False
    try:
        started = time.time()
        check("the program starts", wait(up, 30)); print(f"     in {time.time() - started:.1f} s")
        token = re.search(rb"'X-Token':'([^']+)'", fetch(base + "/")[1])[1].decode()

        def call(path, body=None, tok=token):
            req = urllib.request.Request(f"{base}/api/{path}", headers={"X-Token": tok},
                                         data=None if body is None else json.dumps(body).encode())
            try:
                return json.load(urllib.request.urlopen(req, timeout=10))
            except urllib.error.HTTPError as e:
                return e.code
        check("other websites are refused", call("command", {"name": "stop"}, "wrong") == 403)
        check("a second copy hands over and closes", subprocess.run([PY, APP, "--no-window"], timeout=20).returncode == 0)
        tv = call("tv", {"host": "127.0.0.1"})["id"]
        TV.update(url=None, keys=[])
        call("screen", {"index": 0, "tv": tv})
        check("shows the screen", wait(lambda: call("state")["phase"] in ("casting", "error"), 45) and call("state")["phase"] == "casting")
        print("    ", call("state")["current"]["name"], call("state")["error"])
        code, lst = fetch(TV["url"])
        piece = re.findall(rb"s\d+\.ts", lst)[-1].decode()
        check("the TV receives the picture", code == 200 and len(fetch(TV["url"].replace("live.m3u8", piece))[1]) > 1000)
        call("command", {"name": "stop"})
        check("Stop works", call("state")["phase"] == "idle" and TV["keys"] == ["Home"])
    finally:
        proc.kill(); proc.wait()


if __name__ == "__main__":
    if engine.already_running():
        sys.exit("Another test is still running.")
    ThreadingHTTPServer.allow_reuse_address = False
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8060), FakeRoku).serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        engine_tests(Path(d))
        program_tests()
    sys.exit(check.failed)
