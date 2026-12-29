"""Website link lists, link safety checks and today's games."""
import base64, concurrent.futures, html.parser, http.client, http.cookiejar, ipaddress, json, re
import socket, ssl, struct, threading, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path



def trusted():
    """Windows adds trusted certificate authorities only as its own programs need them, so
    Python can find some missing. The certifi list, from Mozilla, fills the gaps."""
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return context


HTTPS = urllib.request.HTTPSHandler(context=trusted())
urllib.request.install_opener(urllib.request.build_opener(HTTPS))
ROOT = Path(__file__).resolve().parent.parent
SITES_FILE = ROOT / "saved-sites.json"
AGENT = {"User-Agent": "EasyTVCast/1.0 (personal link viewer)"}
MAX_PAGE, MAX_LINKS = 3_000_000, 300


class WebError(Exception):
    """A problem worth showing to the person in plain words."""


def normal(url):
    url = url.strip()
    if not re.match(r"https?://", url, re.I):
        if "://" in url or not re.match(r"[\w-]+(\.[\w-]+)+", url):
            raise WebError("Enter a web address, such as nps.gov.")
        url = "https://" + url
    if not urllib.parse.urlparse(url).hostname:
        raise WebError("Enter a web address, such as nps.gov.")
    return url


def note(url, problem):
    """Keep the technical reason, since the message on screen is short."""
    try:
        with open(ROOT / "logs" / "web-log.txt", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {url} {problem!r}\n")
    except OSError:
        pass


# ---------------------------------------------------------------- safety

def dns_question(name):
    """A standard DNS query for a site's IPv4 address."""
    labels = b"".join(bytes([len(p)]) + p for p in name.encode("idna").split(b"."))
    return struct.pack(">6H", 0, 0x0100, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">2H", 1, 1)


def dns_addresses(reply):
    """The IPv4 addresses in a standard DNS reply."""
    def skip_name(at):
        while reply[at]:
            if reply[at] >= 0xC0:
                return at + 2
            at += reply[at] + 1
        return at + 1
    _, flags, questions, answers, _, _ = struct.unpack(">6H", reply[:12])
    if not flags & 0x8000 or flags & 15 not in (0, 3):      # 0: found, 3: no such site
        raise ValueError(f"DNS reply code {flags & 15}")
    at, found = 12, []
    for _ in range(questions):
        at = skip_name(at) + 4
    for _ in range(answers):
        at = skip_name(at)
        kind, _, _, size = struct.unpack(">2HIH", reply[at:at + 10])
        data, at = reply[at + 10:at + 10 + size], at + 10 + size
        if kind == 1 and size == 4:
            found.append(".".join(map(str, data)))
    return found


class Safety:
    """Asks Cloudflare's free malware and phishing filter about a site's name. It answers
    0.0.0.0 for known bad sites. Only the site name is sent, never the full address."""
    SECURE = "https://security.cloudflare-dns.com/dns-query?dns="
    BACKUP = ("1.1.1.2", 53)

    def ask(self, name):
        question = dns_question(name)
        try:
            query = self.SECURE + base64.urlsafe_b64encode(question).rstrip(b"=").decode()
            req = urllib.request.Request(query, headers={"Accept": "application/dns-message", **AGENT})
            with urllib.request.urlopen(req, timeout=6) as r:
                return dns_addresses(r.read(4096))
        except (OSError, ValueError, IndexError, struct.error, http.client.HTTPException) as e:
            note(name + " (safety check)", e)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(3)
            s.connect(self.BACKUP)
            s.send(question)
            return dns_addresses(s.recv(4096))

    def __init__(self):
        self.known, self.lock = {}, threading.Lock()

    def host(self, name):
        """'ok', 'bad' or 'unknown' (the check itself couldn't be made)."""
        name = (name or "").lower().rstrip(".")
        try:
            ipaddress.ip_address(name)
            return "unknown"                     # bare numbers have no name to look up
        except ValueError:
            pass
        with self.lock:
            hit = self.known.get(name)
        if hit and time.time() - hit[1] < 3600:
            return hit[0]
        try:
            verdict = "bad" if "0.0.0.0" in self.ask(name) else "ok"
        except (OSError, ValueError, IndexError, struct.error) as e:
            note(name + " (backup safety check)", e)
            return "unknown"
        with self.lock:
            self.known[name] = (verdict, time.time())
        return verdict

    def hosts(self, names):
        names = list(set(names))
        with concurrent.futures.ThreadPoolExecutor(16) as pool:
            return dict(zip(names, pool.map(self.host, names)))


SAFETY = Safety()


def require_safe(url):
    if SAFETY.host(urllib.parse.urlparse(url).hostname) == "bad":
        raise WebError("Blocked: this site is on a list of known malware or phishing sites.")


class SafeRedirects(urllib.request.HTTPRedirectHandler):
    """Checks every stop along the way, not just the first and last."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_safe(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_page(req, timeout):
    """Fetch with cookies kept for this one visit. Some sites set one and send you back,
    which goes round in circles if the cookie is ignored."""
    jar = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    return urllib.request.build_opener(HTTPS, jar, SafeRedirects()).open(req, timeout=timeout)


# ---------------------------------------------------------------- links on a page

class LinkReader(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.base, self.links = "", "", []
        self.open, self.in_title, self.skip = None, False, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            self.finish()
            if a.get("href"):
                self.open = [a["href"], [], a.get("aria-label") or a.get("title") or ""]
        elif tag == "img" and self.open and a.get("alt"):
            self.open[2] = self.open[2] or a["alt"]
        elif tag == "base" and a.get("href"):
            self.base = a["href"]
        elif tag == "title":
            self.in_title = not self.title
        elif tag in ("script", "style"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag == "a":
            self.finish()
        elif tag == "title":
            self.in_title = False
        elif tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif self.open and not self.skip:
            self.open[1].append(data)

    def finish(self):
        if self.open:
            href, text, spare = self.open
            self.links.append((href, " ".join(" ".join(text).split()) or " ".join(spare.split())))
            self.open = None


def fetch_site(url):
    """(final address, headers, content). Tries www. too, since some sites only answer there."""
    tries = [url]
    host = urllib.parse.urlparse(url).netloc
    if host.count(".") == 1:
        tries.append(url.replace(host, "www." + host, 1))
    for n, address in enumerate(tries):
        try:
            req = urllib.request.Request(address, headers={"Accept": "text/html,application/json;q=0.9", **AGENT})
            with open_page(req, 15) as r:
                return r.geturl(), r.headers, r.read(MAX_PAGE)
        except urllib.error.HTTPError as e:
            note(address, e)
            if e.code in (401, 403, 429, 503):
                raise WebError("This site doesn't let apps read its pages. Open it in your browser instead.")
            if e.code in (404, 410):
                raise WebError("The site is there, but that page isn't. Check the end of the address for a typo.")
            if 300 <= e.code < 400:
                raise WebError("This site keeps sending the app in circles, so its links can't be read. "
                               "Open it in your browser instead.")
            raise WebError(f"The site answered with error {e.code}. Try again later.")
        except (OSError, ValueError, http.client.HTTPException) as e:
            note(address, e)
            if n + 1 < len(tries):
                continue
            why = getattr(e, "reason", e)
            if isinstance(why, ssl.SSLError):
                raise WebError("The site's security certificate couldn't be verified, so the app didn't open it.")
            if isinstance(why, socket.gaierror):
                raise WebError("No website was found at that address. Check the spelling.")
            raise WebError("That site didn't answer. It may be down, or it may ignore apps.")


def read_site(url):
    """The links on one page. Also accepts a JSON feed: a list of {"title", "url"} items,
    or {"title": ..., "links": [...]}, so another program can supply the list."""
    url = normal(url)
    require_safe(url)
    final, headers, raw = fetch_site(url)
    require_safe(final)
    kind = headers.get_content_type()
    text = raw.decode(headers.get_content_charset() or "utf-8", "replace")
    title, found = "", []
    if kind.endswith("json"):
        try:
            feed = json.loads(text)
            title = str(feed.get("title") or "") if isinstance(feed, dict) else ""
            rows = feed.get("links") if isinstance(feed, dict) else feed
            found = [(str(x["url"]), str(x.get("title") or "")) for x in rows]
        except (ValueError, TypeError, KeyError, AttributeError):
            raise WebError('That feed isn\'t in the expected form: a list of items with "title" and "url".')
        base = final
    elif kind in ("text/html", "application/xhtml+xml"):
        reader = LinkReader()
        reader.feed(text)
        reader.finish()
        title, found = " ".join(reader.title.split()), reader.links
        base = urllib.parse.urljoin(final, reader.base)
    else:
        raise WebError("That address isn't a web page. Please check the address.")
    blocks = bool(headers.get("X-Frame-Options")) or "frame-ancestors" in (
        headers.get("Content-Security-Policy") or "").lower()
    return sort_links(final, title, found, base, not blocks and not kind.endswith("json"))


def sort_links(final, title, found, base, embeds):
    """Tidy the links, check every site they lead to, and split them into safe and blocked."""
    links, seen = [], {final.split("#")[0]}
    for href, name in found:
        try:
            full = urllib.parse.urljoin(base, href.strip()).split("#")[0]
            host = urllib.parse.urlparse(full).hostname
        except ValueError:
            continue
        if not host or not re.match(r"https?://", full, re.I) or full in seen:
            continue
        seen.add(full)
        links.append({"name": name[:160] or full, "url": full, "host": host})
    total, links = len(links), links[:MAX_LINKS]
    verdicts = SAFETY.hosts(x["host"] for x in links)
    safe = [dict(x, checked=verdicts[x["host"]] == "ok") for x in links if verdicts[x["host"]] != "bad"]
    blocked = [{"name": x["name"], "host": x["host"]} for x in links if verdicts[x["host"]] == "bad"]
    return {"url": final, "title": title or urllib.parse.urlparse(final).hostname, "links": safe,
            "blocked": blocked, "more": total - len(links), "embeds": embeds,
            "unchecked": SAFETY.host(urllib.parse.urlparse(final).hostname) == "unknown"}


# Cloudflare runs this harmless address so people can check that known malware sites are caught.
TEST_SITE = "malware.testcategory.com"


def filter_on():
    """True only if the filter just proved it can catch the test site."""
    return SAFETY.host(TEST_SITE) == "bad"


def safety_demo():
    """A small mixed list put through the same check as any real page."""
    cams = "https://www.nps.gov/"
    out = sort_links("https://demo.invalid/", "Safety demo", [
        (cams + "katm/learn/photosmultimedia/webcams.htm", "Bear cams"),
        (cams + "chis/learn/photosmultimedia/ocean-webcam.htm", "Ocean cams"),
        (f"https://{TEST_SITE}/", "Pretend malware link (harmless test site)"),
        (cams + "chis/learn/photosmultimedia/bald-eagle-webcam.htm", "Bald eagle cams")], "https://demo.invalid/", False)
    out["unchecked"] = False
    out["demo"] = "pass" if out["blocked"] else "fail"
    return out


# ---------------------------------------------------------------- saved sites

def load_sites():
    try:
        return [s for s in json.loads(SITES_FILE.read_text(encoding="utf-8")) if s.get("url")]
    except (OSError, ValueError, AttributeError):
        return []


def save_site(url, title):
    url = normal(url)
    require_safe(url)
    write_sites([s for s in load_sites() if s["url"] != url] + [{"url": url, "title": title[:120] or url}])


def forget_site(url):
    write_sites([s for s in load_sites() if s["url"] != url])


def write_sites(sites):
    SITES_FILE.parent.mkdir(parents=True, exist_ok=True)
    SITES_FILE.write_text(json.dumps(sites, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- games

LEAGUES = {"NFL": "football/nfl", "NBA": "basketball/nba", "NHL": "hockey/nhl", "MLB": "baseball/mlb",
           "College football": "football/college-football",
           "College basketball": "basketball/mens-college-basketball",
           "Premier League": "soccer/eng.1", "MLS": "soccer/usa.1"}
WATCH = [("espn", "https://www.espn.com/watch/"), ("abc", "https://abc.com/watch-live"),
         ("sec network", "https://www.espn.com/watch/"), ("acc network", "https://www.espn.com/watch/"),
         ("fs1", "https://www.foxsports.com/live"), ("fs2", "https://www.foxsports.com/live"),
         ("fox", "https://www.foxsports.com/live"), ("paramount", "https://www.paramountplus.com/"),
         ("cbs", "https://www.cbssports.com/watch/"), ("peacock", "https://www.peacocktv.com/"),
         ("nbc", "https://www.nbc.com/live"), ("usa net", "https://www.usanetwork.com/live"),
         ("prime", "https://www.primevideo.com/"), ("netflix", "https://www.netflix.com/"),
         ("apple", "https://tv.apple.com/"), ("youtube", "https://www.youtube.com/"),
         ("nfl net", "https://www.nfl.com/network/watch/nfl-network-live"),
         ("nba", "https://www.nba.com/watch"), ("mlb", "https://www.mlb.com/tv"), ("nhl", "https://www.nhl.com/")]
GAMES = {}


def games(league):
    """Schedule and scores from ESPN's public scoreboard feed (free, but not an official API)."""
    if league not in LEAGUES:
        raise WebError("Unknown league.")
    hit = GAMES.get(league)
    if hit and time.time() - hit[1] < 30:
        return hit[0]
    try:
        req = urllib.request.Request(
            f"https://site.api.espn.com/apis/site/v2/sports/{LEAGUES[league]}/scoreboard", headers=AGENT)
        with urllib.request.urlopen(req, timeout=12) as r:
            events = json.load(r).get("events") or []
    except (OSError, ValueError):
        raise WebError("Couldn't load the schedule. Check your internet connection and try again.")
    out = []
    for e in events:
        try:
            game = e["competitions"][0]
            side = {c["homeAway"]: c for c in game["competitors"]}
            names = [n for b in game.get("broadcasts") or [] for n in b.get("names") or []]
            names += [(g.get("media") or {}).get("shortName") for g in game.get("geoBroadcasts") or []]
            names = list(dict.fromkeys(n for n in names if n))
            watch = []
            for n in names:
                link = next((u for key, u in WATCH if n.lower().startswith(key)), None)
                watch.append({"name": n, "url": link})
            team = lambda c: {"name": c["team"]["displayName"], "score": str(c.get("score") or "")}
            kind = (e.get("status") or game["status"])["type"]
            out.append({"league": league, "date": e["date"], "state": kind["state"], "detail": kind.get("shortDetail", ""),
                        "away": team(side["away"]), "home": team(side["home"]), "watch": watch,
                        "page": next((x["href"] for x in e.get("links") or []
                                      if str(x.get("href", "")).startswith("https://")), None)})
        except (KeyError, IndexError, TypeError):
            continue
    out.sort(key=lambda g: ({"in": 0, "pre": 1}.get(g["state"], 2), g["date"]))
    GAMES[league] = (out, time.time())
    return out


def all_games():
    """Every league at once, live games first. Leagues that don't answer are named in 'missing'."""
    def one(league):
        try:
            return games(league)
        except WebError:
            return None
    with concurrent.futures.ThreadPoolExecutor(len(LEAGUES)) as pool:
        found = dict(zip(LEAGUES, pool.map(one, LEAGUES)))
    if all(v is None for v in found.values()):
        raise WebError("Couldn't load the games. Check your internet connection and try again.")
    out = [g for v in found.values() for g in v or []]
    out.sort(key=lambda g: ({"in": 0, "pre": 1}.get(g["state"], 2), g["date"]))
    return out, [k for k, v in found.items() if v is None]
