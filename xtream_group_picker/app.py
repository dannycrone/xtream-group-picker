import base64
import io
import gzip
import hmac
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

DATA = Path("/data")
SETTINGS = DATA / "picker.json"
SNAPSHOT = DATA / "snapshot.json.gz"
HTML = Path(__file__).with_name("picker.html").read_bytes()
VOD_ACTIONS = {"get_vod_categories", "get_vod_streams", "get_vod_info",
               "get_series_categories", "get_series", "get_series_info"}


def read(path, default):
    if not path.exists():
        return default
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def write(path, value):
    temporary = path.with_name(path.name + ".tmp")
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(temporary, "wt", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False)
    temporary.replace(path)


def filter_snapshot(snapshot, keep):
    allowed = set(keep)
    categories = [g for g in snapshot["groups"] if str(g["category_id"]) in allowed]
    channels = [c for c in snapshot["channels"] if str(c.get("category_id")) in allowed]
    ids = {str(c.get("epg_channel_id") or "") for c in channels} - {""}
    # Only keep the current XMLTV entry in the parser tree.
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=io.BytesIO(snapshot["guide"])) as stream:
        events = ET.iterparse(stream, events=("start", "end"))
        _, root = next(events)
        if root.tag != "tv":
            raise ValueError("Invalid guide")
        header = ET.tostring(ET.Element("tv", root.attrib), encoding="utf-8",
                             xml_declaration=True, short_empty_elements=False)
        output.write(header[:-len(b"</tv>")])
        depth = 0
        has_programme = False
        for event, item in events:
            if event == "start":
                depth += 1
                continue
            if depth == 1:
                has_programme |= item.tag == "programme"
                if ((item.tag == "channel" and item.get("id") in ids) or
                        (item.tag == "programme" and item.get("channel") in ids)):
                    output.write(ET.tostring(item, encoding="utf-8"))
                root.remove(item)
                item.clear()
            depth -= 1
        if not has_programme:
            raise ValueError("Invalid or empty guide")
    output.write(b"</tv>")
    return categories, channels, output.getvalue()


def pack_vod(entry):
    # Bound the number of decoded titles held during a player request.
    items = entry.pop("items")
    blocks = []
    for start in range(0, len(items), 256):
        raw = json.dumps(items[start:start+256], ensure_ascii=False).encode()
        blocks.append(gzip.compress(raw, compresslevel=1))
    return dict(entry, blocks=blocks)


def titles(entry):
    for block in entry.get("blocks", []):
        yield from json.loads(gzip.decompress(block))


def encode(data):
    return base64.b64encode(data).decode("ascii")


def load_snapshot():
    cache = SNAPSHOT.with_name("snapshot-v2.json.gz")
    snapshot = read(cache if cache.exists() else SNAPSHOT, None)
    if snapshot:
        if "guide_gz" in snapshot:
            snapshot["guide"] = base64.b64decode(snapshot.pop("guide_gz"))
        else:
            snapshot["guide"] = gzip.compress(snapshot["guide"].encode(), compresslevel=1)
    return snapshot


def load_vod():
    cache = DATA / "vod-v2.json.gz"
    entries = read(cache if cache.exists() else DATA / "vod.json.gz", {})
    for kind, entry in entries.items():
        if "items" in entry:
            entries[kind] = pack_vod(entry)
        else:
            entry["blocks"] = [base64.b64decode(b) for b in entry["blocks"]]
    return entries


class Picker:
    def __init__(self, options):
        self.options = options
        self.base = options["provider_url"].strip().rstrip("/")
        url = urlsplit(self.base)
        if url.scheme not in {"http", "https"} or not url.hostname or url.query or url.fragment or url.username:
            raise ValueError("Set provider_url to the Xtream server base address.")
        password = options["player_password"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{12,}", password) or password == options["provider_password"]:
            raise ValueError("Set a distinct player_password with 12 or more letters, digits, underscores or hyphens.")
        self.settings = read(SETTINGS, {"keep": [], "hours": 12})
        self.vod = load_vod()
        for kind in ("movies", "series"):
            self.settings.setdefault(kind, {"keep": None, "english_only": False})
        self.snapshot = load_snapshot()
        self.result = filter_snapshot(self.snapshot, self.settings["keep"]) if self.snapshot else None
        self.error = ""
        self.lock = threading.Lock()
        self.wake = threading.Event()

    def fetch(self, endpoint, **fields):
        query = urlencode(dict(username=self.options["provider_username"],
                               password=self.options["provider_password"], **fields))
        with urlopen(Request(f"{self.base}/{endpoint}?{query}", headers={"User-Agent": "XtreamGroupPicker/0.1"}), timeout=60) as response:
            data = response.read(128 * 1024 * 1024 + 1)
        if len(data) > 128 * 1024 * 1024:
            raise ValueError("Provider response too large")
        return data

    def api(self, **fields):
        return json.loads(self.fetch("player_api.php", **fields))

    def refresh(self):
        groups = self.api(action="get_live_categories")
        channels = self.api(action="get_live_streams")
        if not groups or not channels or not isinstance(groups, list) or not isinstance(channels, list):
            raise ValueError("Invalid catalogue")
        guide = self.fetch("xmltv.php")
        if not guide.startswith(b"\x1f\x8b"):
            guide = gzip.compress(guide, compresslevel=1)
        snapshot = dict(groups=groups, channels=channels, guide=guide, updated=int(time.time()))
        with self.lock:
            result = filter_snapshot(snapshot, self.settings["keep"])
            write(SNAPSHOT.with_name("snapshot-v2.json.gz"), dict(groups=groups, channels=channels, guide_gz=encode(guide),
                                 updated=snapshot["updated"]))
            self.snapshot, self.result, self.error = snapshot, result, ""

    def refresh_vod(self):
        for kind, category_action, list_action in (("movies", "get_vod_categories", "get_vod_streams"), ("series", "get_series_categories", "get_series")):
            groups = self.api(action=category_action)
            items = self.api(action=list_action)
            if not isinstance(groups, list) or not isinstance(items, list) or not groups or not items:
                raise ValueError("Invalid VOD catalogue")
            entry = pack_vod(dict(groups=groups, items=items, updated=int(time.time())))
            del items
            with self.lock:
                updated = dict(self.vod, **{kind: entry})
                write(DATA / "vod-v2.json.gz", {
                    k: dict(v, blocks=[encode(b) for b in v["blocks"]])
                    for k, v in updated.items()})
                self.vod = updated

    def vod_items(self, kind, category=None):
        with self.lock:
            entry = self.vod.get(kind)
            settings = self.settings[kind]
        if not entry:
            return None
        allowed = settings["keep"]
        if allowed is not None:
            allowed = set(allowed)
        return (item for item in titles(entry) if
                (category is None or str(item.get("category_id")) == category) and
                (allowed is None or str(item.get("category_id")) in allowed) and
                (not settings["english_only"] or english_title(item.get("name", ""))))

    def vod_state(self, kind):
        entry = self.vod.get(kind, {})
        counts, eligible = Counter(), Counter()
        for item in titles(entry):
            category = str(item.get("category_id"))
            counts[category] += 1
            if english_title(item.get("name", "")):
                eligible[category] += 1
        return dict(groups=[dict(id=str(g["category_id"]), name=g["category_name"], count=counts[str(g["category_id"])], english_count=eligible[str(g["category_id"])]) for g in entry.get("groups", [])],
                    updated=entry.get("updated"), **self.settings[kind])

    def run(self):
        while True:
            errors = []
            for label, operation in (("Live TV", self.refresh), ("Movies/Series", self.refresh_vod)):
                try:
                    operation()
                except Exception as exc:
                    errors.append(f"{label} refresh failed ({type(exc).__name__}). Last good data retained.")
            self.error = " ".join(errors)
            self.wake.wait(self.settings["hours"] * 3600)
            self.wake.clear()

    def save(self, fields):
        keep, hours = fields["keep"], fields["hours"]
        if not isinstance(keep, list) or not all(isinstance(g, str) for g in keep):
            raise ValueError("Invalid group selection")
        if type(hours) is not int or not 1 <= hours <= 168:
            raise ValueError("Invalid interval")
        with self.lock:
            settings = dict(self.settings, keep=sorted(set(keep)), hours=hours)
            for kind in ("movies", "series"):
                value = fields.get(kind, settings[kind])
                selected = value.get("keep")
                if selected is not None and (not isinstance(selected, list) or not all(isinstance(x, str) for x in selected)):
                    raise ValueError("Invalid VOD selection")
                if type(value.get("english_only")) is not bool:
                    raise ValueError("Invalid language rule")
                settings[kind] = dict(keep=None if selected is None else sorted(set(selected)), english_only=value["english_only"])
            result = self.result
            if self.snapshot and settings["keep"] != self.settings["keep"]:
                result = filter_snapshot(self.snapshot, keep)
            write(SETTINGS, settings)
            changed_schedule = hours != self.settings["hours"]
            self.settings, self.result = settings, result



def english_title(name):
    # Match an explicit provider EN tag, allowing quality and HDR tags before it.
    # Never infer audio language from a title's spelling or service name.
    return bool(re.match(r"^(?:(?:4K|UHD|FHD|HD|SD|HDR|DV|HEVC|1080P|2160P)[\s_|:-]+)*EN(?:[\s_|:-]|$)", str(name).strip(), re.I))

def clean_sources(value):
    if isinstance(value, list):
        return [clean_sources(v) for v in value]
    if isinstance(value, dict):
        return {k: ("" if k == "direct_source" else clean_sources(v)) for k, v in value.items()}
    return value


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # Xtream embeds passwords in request URLs.
        pass

    def send(self, data, mime="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def reply(self, value, status=200):
        self.send(json.dumps(value).encode(), status=status)

    def admin(self):
        return self.server.server_port == 8098 and self.client_address[0] == "172.30.32.2"

    def do_POST(self):
        if not self.admin() or self.headers.get_content_type() != "application/json":
            return self.reply({}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 100_000:
                return self.reply({}, 400)
            body = json.loads(self.rfile.read(size))
            if self.path == "/settings":
                self.server.picker.save(body)
            elif self.path == "/refresh":
                self.server.picker.wake.set()
            else:
                return self.reply({}, 404)
            self.reply({"ok": True})
        except (ValueError, KeyError, TypeError):
            self.reply({"error": "Invalid settings"}, 400)

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.reply({"error": "Provider or local service unavailable"}, 502)

    def route(self):
        picker = self.server.picker
        path = urlsplit(self.path)
        if self.server.server_port == 8098:
            if not self.admin():
                return self.reply({}, 403)
            if path.path == "/":
                return self.send(HTML, "text/html; charset=utf-8")
            if path.path != "/state":
                return self.reply({}, 404)
            if path.query:
                kind = parse_qs(path.query).get("kind", ["live"])[0]
                if kind in {"movies", "series"}:
                    with picker.lock:
                        return self.reply(dict(picker.vod_state(kind), error=picker.error, hours=picker.settings["hours"]))
            with picker.lock:
                snapshot = picker.snapshot or {"groups": [], "channels": [], "updated": None}
                counts = Counter(str(c.get("category_id")) for c in snapshot["channels"])
                return self.reply(dict(groups=[
                    dict(id=str(g["category_id"]), name=g["category_name"], count=counts[str(g["category_id"])])
                    for g in snapshot["groups"]], updated=snapshot["updated"], error=picker.error,
                    **picker.settings))

        query = {key: values[0] for key, values in parse_qs(path.query).items()}
        match = re.fullmatch(r"/(?:(live|movie|series)/)?([^/]+)/([^/]+)/(\d+(?:\.[A-Za-z0-9]+)?)", path.path)
        user, password = (match[2], match[3]) if match else (query.get("username", ""), query.get("password", ""))
        options = picker.options
        if not (hmac.compare_digest(user.encode(), options["player_username"].encode()) and
                hmac.compare_digest(password.encode(), options["player_password"].encode())):
            return self.reply({"user_info": {"auth": 0}}, 401)
        result = picker.result
        if match:
            kind = match[1] or "live"
            if kind == "live" and (not result or not any(
                    str(c["stream_id"]) == match[4].split(".")[0] for c in result[1])):
                return self.reply({}, 404)
            credential_path = "/".join(quote(options[k], safe="") for k in ("provider_username", "provider_password"))
            self.send_response(302)
            self.send_header("Location", f"{picker.base}/{kind}/{credential_path}/{match[4]}")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if path.path == "/xmltv.php" or (path.path == "/get.php" and query.get("type") in {"xmltv", "xml"}):
            return self.send(result[2], "application/xml") if result else self.reply({}, 503)
        if path.path == "/get.php":
            if not result:
                return self.reply({}, 503)
            group_names = {str(g["category_id"]): g["category_name"] for g in result[0]}
            host = urlsplit("//" + self.headers.get("Host", "localhost:8099"))
            base = f"http://{host.netloc}"
            lines = ["#EXTM3U"]
            for channel in result[1]:
                name = str(channel.get("name", "")).replace("\r", " ").replace("\n", " ")
                group = str(group_names.get(str(channel.get("category_id")), "")).replace('"', "'").replace("\r", " ").replace("\n", " ")
                epg_id = str(channel.get("epg_channel_id") or "").replace('"', "'").replace("\r", "").replace("\n", "")
                lines.append(f'#EXTINF:-1 tvg-id="{epg_id}" group-title="{group}",{name}')
                lines.append(f"{base}/live/{quote(user, safe='')}/{quote(password, safe='')}/{int(channel['stream_id'])}.ts")
            return self.send(("\n".join(lines) + "\n").encode(), "audio/x-mpegurl")
        if path.path != "/player_api.php":
            return self.reply({}, 404)
        action = query.get("action", "")
        if action in {"get_live_categories", "get_live_streams"}:
            if not result:
                return self.reply({}, 503)
            if action == "get_live_categories":
                return self.reply(result[0])
            category = query.get("category_id")
            return self.reply([dict(c, direct_source="", tv_archive=0, tv_archive_duration=0)
                               for c in result[1] if not category or str(c.get("category_id")) == category])
        if action in VOD_ACTIONS:
            fields = {key: value for key, value in query.items()
                      if key in {"category_id", "vod_id", "series_id"} and value.isascii() and value.isdigit()}
            kind = "series" if "series" in action else "movies"
            listing = action in {"get_vod_streams", "get_series"}
            items = picker.vod_items(kind, fields.get("category_id") if listing else None)
            if items is None:
                return self.reply({"error": "VOD catalogue is loading"}, 503)
            if action.endswith("categories"):
                categories = {str(i.get("category_id")) for i in items}
                return self.reply([g for g in picker.vod[kind]["groups"] if str(g["category_id"]) in categories])
            if listing:
                body = io.BytesIO()
                body.write(b"[")
                for index, item in enumerate(items):
                    if index:
                        body.write(b",")
                    body.write(json.dumps(clean_sources(item)).encode())
                body.write(b"]")
                return self.send(body.getvalue())
            id_key = "series_id" if kind == "series" else "stream_id"
            requested = fields.get("series_id" if kind == "series" else "vod_id")
            if not any(str(i.get(id_key)) == requested for i in items):
                return self.reply({}, 404)
            return self.reply(clean_sources(picker.api(action=action, **fields)))
        if action in {"get_short_epg", "get_simple_data_table"}:
            stream_id = query.get("stream_id", "")
            if not result or not any(str(c["stream_id"]) == stream_id for c in result[1]):
                return self.reply({"epg_listings": []})
            fields = {"stream_id": stream_id}
            if query.get("limit", "").isdigit():
                fields["limit"] = query["limit"]
            return self.reply(picker.api(action=action, **fields))
        if action:
            return self.reply({}, 404)
        account = picker.api()
        upstream = account.get("user_info", {})
        info = {key: upstream[key] for key in
                ("status", "auth", "exp_date", "max_connections", "active_cons", "allowed_output_formats")
                if key in upstream}
        info.update(username=user, password=password)
        host = urlsplit("//" + self.headers.get("Host", "localhost:8099"))
        return self.reply({"user_info": info, "server_info": {
            "url": host.hostname, "port": str(host.port or 8099), "server_protocol": "http",
            "timezone": account.get("server_info", {}).get("timezone", "UTC"),
            "timestamp_now": int(time.time())}})


def main():
    picker = Picker(read(DATA / "options.json", {}))
    admin = ThreadingHTTPServer(("", 8098), Handler)
    player = ThreadingHTTPServer(("", 8099), Handler)
    admin.picker = player.picker = picker
    threading.Thread(target=picker.run, daemon=True).start()
    threading.Thread(target=admin.serve_forever, daemon=True).start()
    player.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError) as error:
        raise SystemExit(str(error))
