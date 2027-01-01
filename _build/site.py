#!/usr/bin/env python3
"""Auto-updating builder for divyarangoliarts.github.io.

Runs in GitHub Actions. Reads _build/videos.json, adds any new public videos
from the channel's YouTube feed, and rebuilds every page, the hubs and the
sitemap into the repository root. Standard library only.
"""
import html, json, os, re, sys, time, urllib.request, datetime
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(HERE)            # repository root = site root
DATA = os.path.join(HERE, "videos.json")
SK_DATA = os.path.join(HERE, "sankranthi.json")   # every video in the Sankranthi playlist
CHANNEL_ID = "UCskEE8ybLrNcg25YgzdcFgA"
FEED = "https://www.youtube.com/feeds/videos.xml?channel_id=" + CHANNEL_ID

BASE = "https://divyarangoliarts.github.io"
YT = "https://www.youtube.com"
SUB = YT + "/@divyarangoliarts?sub_confirmation=1"
CHANNEL = YT + "/@divyarangoliarts"
INSTA = "https://www.instagram.com/divyarangolidesigns/"
AMAZON = "https://amzn.to/4cWbehw"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
UPDATED = datetime.datetime.now(IST).date().isoformat()
e = html.escape
UA = {"User-Agent": "Mozilla/5.0 (site builder for divyarangoliarts.github.io)", "Accept-Language": "en"}


def slug(t):
    s = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")
    return s[:70].rstrip("-")


def dur(sec):
    m, s = divmod(sec, 60)
    return f"PT{m}M{s}S" if m else f"PT{s}S"


def thumb(vid, short=False):
    return f"https://i.ytimg.com/vi/{vid}/{'hqdefault' if short else 'maxresdefault'}.jpg"


def vobj(v, url=None):
    o = {"@type": "VideoObject", "name": v["title"], "description": v["desc"],
         "thumbnailUrl": [thumb(v["id"], v["short"]), f"https://i.ytimg.com/vi/{v['id']}/hqdefault.jpg"],
         "uploadDate": v.get("published") or f"{v['date']}T18:00:00+05:30",
         "embedUrl": f"https://www.youtube.com/embed/{v['id']}",
         "publisher": {"@type": "Organization", "name": "Divya Rangoli Arts", "url": CHANNEL}}
    if v.get("len"):
        o["duration"] = dur(v["len"])
    if url:
        o["url"] = url
    return o


# ---------------------------------------------------------------- new videos
SECTIONS = {
    "dhanurmasam": ("Dhanurmasam Muggulu", "/dhanurmasam-muggulu"),
    "sankranthi": ("Sankranthi Muggulu", "/sankranthi-muggulu"),
    "newyear": ("New Year Rangoli", "/new-year-rangoli"),
    "gadapa": ("Gadapa Muggulu", "/gadapa-muggulu"),
    "more": ("More Rangoli Designs", "/rangoli-designs"),
}


SK_WORDS = ("sankranthi", "sankranti", "pongal", "bhogi", "kanuma", "makar", "sankranthi muggulu")


_SK = None
SK_IDS = set()


def is_sk(title):
    t = (title or "").lower()
    return any(k in t for k in SK_WORDS)


def load_sk():
    try:
        return json.load(open(SK_DATA, encoding="utf-8"))
    except FileNotFoundError:
        return {"videos": [], "scheduled": []}


def classify(title, desc):
    t = title.lower()
    if "dhanurmasam" in t or "margazhi" in t:
        return "dhanurmasam"
    if "new year" in t:
        return "newyear"
    if any(k in t for k in ("sankranthi", "sankranti", "pongal", "bhogi", "kanuma", "makar")):
        return "sankranthi"
    if any(k in t for k in ("gadapa", "border", "door", "vakili", "padalu", "threshold")):
        return "gadapa"
    return "more"


def nice_slug(title):
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(s) > 70:
        s = s[:71].rsplit("-", 1)[0]
    m = re.search(r"\bday[- ](\d+)\b", title.lower())
    if m and f"day-{m.group(1)}" not in s:
        s = s[:60].rsplit("-", 1)[0] + f"-day-{m.group(1)}"
    return s


def clean_title(t):
    t = re.sub(r"#\w+", "", t)
    t = re.sub(r"[\u0C00-\u0C7F\u0B80-\u0BFF\u0900-\u097F]+", "", t)   # drop Indic script
    t = re.sub(r"[^\w\s|&×x+:,.'()-]", "", t)                            # emoji etc.
    parts = [p.strip(" -:,") for p in t.split("|") if p.strip(" -:,")]
    out = ""
    for p in parts:
        cand = (out + " | " + p) if out else p
        if len(cand) > 90:
            break
        out = cand
    return re.sub(r"\s+", " ", out or t).strip()[:100]


def clean_desc(d, title):
    keep = []
    for line in d.splitlines():
        s = line.strip()
        if not s or "http" in s or s.startswith("#") or len(re.sub(r"[^\w]", "", s)) < 20:
            continue
        s = re.sub(r"#\w+", "", s)
        s = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF]", "", s).strip()
        if s:
            keep.append(s)
        if sum(map(len, keep)) > 260:
            break
    txt = " ".join(keep).strip() or f"Step by step video: {title}."
    return txt[:300].rsplit(" ", 1)[0] if len(txt) > 300 else txt


def video_length(vid):
    try:
        req = urllib.request.Request(f"{YT}/watch?v={vid}", headers=UA)
        page_html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
        m = re.search(r'"lengthSeconds":"(\d+)"', page_html)
        return int(m.group(1)) if m else 0
    except Exception as ex:  # length is optional
        print("length lookup failed", vid, ex)
        return 0


# ---- fallback source: YouTube's web API (used when the RSS feed is unavailable)
CTX = {"client": {"clientName": "WEB", "clientVersion": "2.20251215.01.00", "hl": "en", "gl": "IN",
                  "timeZone": "Asia/Calcutta"}}


def yti(ep, body):
    req = urllib.request.Request(f"{YT}/youtubei/v1/{ep}?prettyPrint=false",
                                 data=json.dumps({"context": CTX, **body}).encode(),
                                 headers={**UA, "Content-Type": "application/json", "Origin": YT})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def walk(o, key, out):
    if isinstance(o, dict):
        if key in o:
            out.append(o[key])
        for v in o.values():
            walk(v, key, out)
    elif isinstance(o, list):
        for v in o:
            walk(v, key, out)
    return out


def recent_from_api():
    """[(id, is_short)] newest first from the Videos and Shorts tabs."""
    items = []
    b = yti("browse", {"browseId": CHANNEL_ID, "params": "EgZ2aWRlb3PyBgQKAjoA"})
    items += [(L.get("contentId"), False) for L in walk(b, "lockupViewModel", [])][:15]
    b = yti("browse", {"browseId": CHANNEL_ID, "params": "EgZzaG9ydHPyBgUKA5oBAA=="})
    for L in walk(b, "shortsLockupViewModel", [])[:15]:
        ids = walk(L, "videoId", [])
        if ids:
            items.append((ids[0], True))
    return [(i, sh) for i, sh in items if i]


def details_from_api(vid):
    p = yti("player", {"videoId": vid})
    vd = p.get("videoDetails") or {}
    mf = (p.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    title = vd.get("title") or (mf.get("title") or {}).get("simpleText")
    if not title:
        n = yti("next", {"videoId": vid})
        t = walk(n, "videoPrimaryInfoRenderer", [])
        title = "".join(r.get("text", "") for r in ((t[0].get("title") or {}).get("runs") or [])) if t else ""
    if (vd.get("isLiveContent") and not vd.get("lengthSeconds")) or vd.get("isUpcoming"):
        return None
    pub = mf.get("publishDate")
    return dict(title=title, desc=vd.get("shortDescription") or (mf.get("description") or {}).get("simpleText", ""),
                len=int(vd.get("lengthSeconds") or 0), published=pub)


def add_video(data, have, slugs, vid, raw_title, desc, published, ln, short):
    if published:
        dt = datetime.datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(IST)
    else:
        dt = datetime.datetime.now(IST)
    title = clean_title(raw_title)
    s = nice_slug(title)
    if s in slugs or not s:
        s = (s + "-" + vid.lower()).strip("-")
    v = dict(id=vid, date=dt.date().isoformat(), published=dt.isoformat(timespec="seconds"), len=ln, title=title,
             desc=clean_desc(desc, title), section=classify(raw_title, desc), short=short, slug=s)
    if v["section"] != "sankranthi" and (is_sk(raw_title) or vid in SK_IDS):
        v["also"] = ["sankranthi"]
    data["videos"].append(v)
    slugs.add(s)
    have.add(vid)
    return v


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()
        except Exception as ex:
            last = ex
            time.sleep(5 * (i + 1))
    raise last


def watch_details(vid):
    """Title and description from the public watch page, with oEmbed as a fallback for the title."""
    title, desc = "", ""
    try:
        h = urllib.request.urlopen(urllib.request.Request(f"{YT}/watch?v={vid}", headers=UA), timeout=20).read().decode("utf-8", "ignore")
        m = re.search(r'"videoDetails":\{"videoId":"[^"]+","title":"((?:[^"\\]|\\.)*)"', h)
        if m:
            title = json.loads('"' + m.group(1) + '"')
        m = re.search(r'"shortDescription":"((?:[^"\\]|\\.)*)"', h)
        if m:
            desc = json.loads('"' + m.group(1) + '"')
    except Exception as ex:
        print("watch page failed", vid, ex)
    if not title:
        try:
            o = json.loads(get(f"{YT}/oembed?url={YT}/watch?v={vid}&format=json", tries=2))
            title = o.get("title", "")
        except Exception as ex:
            print("oembed failed", vid, ex)
    return title, desc


def add_playlist(data):
    """Put every public video of the Sankranthi playlist on the site (older years included)."""
    sk = load_sk()
    have = {v["id"] for v in data["videos"]}
    slugs = {v["slug"] for v in data["videos"]}
    by_id = {v["id"]: v for v in data["videos"]}
    for v in data["videos"]:   # already on the site under another section: list it on the Sankranthi page too
        if v["section"] != "sankranthi" and (v["id"] in SK_IDS or is_sk(v["title"])):
            v["also"] = sorted(set(v.get("also", [])) | {"sankranthi"})
    added = 0
    for p in sk["videos"]:
        if p["id"] in have:
            continue
        title, desc = watch_details(p["id"])
        if not title:
            print("skipped (no title yet)", p["id"])
            continue
        if not clean_title(title) or len(clean_title(title)) < 8:   # Telugu-only titles
            title = f"Sankranthi Muggulu {p['date'][:4]} | {title}"
        v = add_video(data, have, slugs, p["id"], title, desc, p["date"] + "T18:00:00+05:30", p.get("len", 0), p["short"])
        if v["section"] != "sankranthi":
            v["also"] = ["sankranthi"]
        by_id[v["id"]] = v
        added += 1
    print("sankranthi playlist videos added:", added)


def fetch_new(data):
    have = {v["id"] for v in data["videos"]} | set(data.get("known_ids", []))
    slugs = {v["slug"] for v in data["videos"]}
    added = []
    try:
        root = ET.fromstring(get(FEED))
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
              "m": "http://search.yahoo.com/mrss/"}
        for ent in reversed(root.findall("a:entry", ns)):
            vid = ent.findtext("yt:videoId", namespaces=ns)
            if not vid or vid in have:
                continue
            link = ent.find("a:link", ns).get("href") or ""
            raw = ent.findtext("a:title", "", ns)
            ln = video_length(vid)
            short = "/shorts/" in link
            added.append(add_video(data, have, slugs, vid, raw, ent.findtext("m:group/m:description", "", ns),
                                   ent.findtext("a:published", "", ns), ln, short))
        print("source: feed")
        return added
    except Exception as ex:
        print("feed unavailable:", ex, "- using the web API")
    for vid, short in reversed(recent_from_api()):
        if vid in have:
            continue
        d = details_from_api(vid)
        if not d or not d["title"]:
            print("skipped", vid)
            continue
        added.append(add_video(data, have, slugs, vid, d["title"], d["desc"], d["published"], d["len"], short))
    print("source: web API")
    return added

CSS = """
:root{--maroon:#7a1f2b;--saffron:#d9661f;--turmeric:#f2b632;--cream:#fdf8f1;--ink:#2a1d17;--muted:#6f5d52;--line:#ead9c6}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--cream);color:var(--ink);font:17px/1.65 "Noto Sans","Noto Sans Telugu",system-ui,-apple-system,"Segoe UI",sans-serif}
a{color:var(--maroon)}
.wrap{max-width:1080px;margin:0 auto;padding:0 20px}
header.site{border-bottom:1px solid var(--line);background:#fff}
header.site .wrap{display:flex;align-items:center;gap:20px;min-height:64px;flex-wrap:wrap}
.brand{font-weight:700;font-size:20px;color:var(--maroon);text-decoration:none;display:flex;align-items:center;gap:10px}
.brand .dot{width:28px;height:28px;border-radius:50%;background:radial-gradient(circle,var(--turmeric) 0 28%,var(--saffron) 30% 55%,var(--maroon) 57%)}
nav.main{display:flex;gap:18px;flex-wrap:wrap;font-size:15px}
nav.main a{text-decoration:none;color:var(--ink)}
nav.main a:hover{color:var(--maroon)}
.hero{padding:44px 0 28px}
.eyebrow{color:var(--saffron);font-weight:700;letter-spacing:.06em;text-transform:uppercase;font-size:13px;margin:0 0 6px}
h1{font-size:clamp(28px,4.4vw,44px);line-height:1.15;margin:0 0 12px;color:var(--maroon)}
h1 .te{display:block;font-size:.62em;color:var(--ink);font-weight:600;margin-top:6px}
h2{font-size:26px;margin:44px 0 6px;color:var(--maroon)}
h2 + p.sub{margin-top:0;color:var(--muted)}
.lead{font-size:19px;max-width:720px;color:var(--ink)}
.btn{display:inline-block;background:var(--maroon);color:#fff;text-decoration:none;padding:11px 20px;border-radius:999px;font-weight:600;font-size:15px}
.btn.alt{background:#fff;color:var(--maroon);border:1.5px solid var(--maroon)}
.btns{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:20px;margin-top:18px}
.grid.shorts{grid-template-columns:repeat(auto-fill,minmax(160px,1fr))}
.card{background:#fff;border:1px solid var(--line);border-radius:14px;overflow:hidden;display:flex;flex-direction:column;text-decoration:none;color:inherit;transition:transform .15s,box-shadow .15s}
.card:hover{transform:translateY(-2px);box-shadow:0 8px 22px rgba(122,31,43,.12)}
.card img{width:100%;aspect-ratio:16/9;object-fit:cover;display:block;background:#eee}
.shorts .card img{aspect-ratio:9/16}
.card .body{padding:12px 14px 14px}
.card h3{font-size:16px;line-height:1.35;margin:0 0 4px}
.card p{font-size:14px;color:var(--muted);margin:0}
.tag{display:inline-block;font-size:12px;font-weight:700;color:var(--saffron);margin-bottom:4px}
.player{position:relative;aspect-ratio:16/9;background:#000;border-radius:14px;overflow:hidden;cursor:pointer}
.player.vertical{aspect-ratio:9/16;max-width:360px}
.player img{width:100%;height:100%;object-fit:cover;opacity:.92}
.player button{position:absolute;inset:0;margin:auto;width:76px;height:54px;border:0;border-radius:14px;background:#d32323;cursor:pointer}
.player button::after{content:"";position:absolute;left:31px;top:16px;border-style:solid;border-width:11px 0 11px 18px;border-color:transparent transparent transparent #fff}
.player iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
.two{display:grid;grid-template-columns:1.4fr 1fr;gap:32px;align-items:start}
@media(max-width:820px){.two{grid-template-columns:1fr}}
.panel{background:#fff;border:1px solid var(--line);border-radius:14px;padding:18px 20px}
.panel h2{margin-top:0;font-size:20px}
.cats{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:20px;margin-top:18px}
.cat{position:relative;border-radius:16px;overflow:hidden;color:#fff;text-decoration:none;min-height:210px;display:flex;align-items:flex-end}
.cat img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.cat::after{content:"";position:absolute;inset:0;background:linear-gradient(transparent 30%,rgba(42,10,14,.85))}
.cat span{position:relative;z-index:1;padding:18px;font-size:21px;font-weight:700;line-height:1.25}
.cat small{display:block;font-size:14px;font-weight:500;opacity:.9}
.crumbs{font-size:14px;color:var(--muted);margin:22px 0 0}
.crumbs a{color:var(--muted)}
ul.tips{padding-left:20px}
.note{font-size:13px;color:var(--muted)}
footer.site{margin-top:60px;border-top:1px solid var(--line);background:#fff;padding:28px 0;font-size:14px;color:var(--muted)}
footer.site .cols{display:flex;gap:28px;flex-wrap:wrap;justify-content:space-between}
"""

JS = """<script>
document.querySelectorAll('.player').forEach(function(p){p.addEventListener('click',function(){
var f=document.createElement('iframe');f.src='https://www.youtube-nocookie.com/embed/'+p.dataset.id+'?autoplay=1&rel=0';
f.allow='accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture';f.allowFullscreen=true;f.title=p.dataset.title;
p.innerHTML='';p.appendChild(f);},{once:true});});
</script>"""


def page(path, title, desc, body, jsonld=None, og_image=None):
    url = BASE + "/" + ("" if path=="index.html" else path[:-5] if path.endswith(".html") and path!="privacy.html" else path)
    ld = ""
    for block in (jsonld or []):
        ld += f'<script type="application/ld+json">{json.dumps(block, ensure_ascii=False)}</script>\n'
    og = f'<meta property="og:image" content="{og_image}">\n' if og_image else ""
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="website">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{url}">
{og}<meta name="theme-color" content="#7a1f2b">
<link rel="preconnect" href="https://i.ytimg.com">
<style>{CSS}</style>
{ld}</head>
<body>
<header class="site"><div class="wrap">
<a class="brand" href="/"><span class="dot"></span>Divya Rangoli Arts</a>
<nav class="main">
{NAV}
<a href="{CHANNEL}">YouTube</a>
</nav>
</div></header>
<main class="wrap">
{body}
</main>
<footer class="site"><div class="wrap cols">
<div><strong>Divya Rangoli Arts</strong><br>Easy rangoli, muggulu and kolam designs for every festival.<br>
<a href="{CHANNEL}">YouTube</a> · <a href="{INSTA}">Instagram</a> · <a href="/privacy.html">Privacy policy</a></div>
<div>Contact: sagarsdivya1@gmail.com<br>
<span class="note">As an Amazon Associate we earn from qualifying purchases.</span></div>
</div></footer>
{JS}
</body>
</html>
"""
    full = os.path.join(OUT, path)
    with open(full, "w") as f:
        f.write(doc)
    return url


def player(vid, title, short=False):
    return (f'<div class="player{" vertical" if short else ""}" data-id="{vid}" data-title="{e(title)}">'
            f'<img src="{thumb(vid, short)}" alt="{e(title)}" loading="eager"><button aria-label="Play {e(title)}"></button></div>')


def card(href, vid, title, text, tag="", short=False):
    t = f'<span class="tag">{e(tag)}</span>' if tag else ""
    return (f'<a class="card" href="{href}"><img src="{thumb(vid, True) if short else thumb(vid)}" '
            f'alt="{e(title)} rangoli design" loading="lazy" width="480" height="{853 if short else 270}" '
            f'onerror="this.onerror=null;this.src=\'https://i.ytimg.com/vi/{vid}/hqdefault.jpg\'">'
            f'<div class="body">{t}<h3>{e(title)}</h3><p>{e(text)}</p></div></a>')


def breadcrumb_ld(items):
    return {"@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": u}
                                for i, (n, u) in enumerate(items)]}




NAV = ""
sitemap = []


def video_pages(items, sec):
    name, hub = SECTIONS[sec]
    out = []
    for v in items:
        url = f"{BASE}/{v['slug']}"
        same = [x for x in items if x["id"] != v["id"] and x["short"] == v["short"]][:4]
        rel_html = "".join(card(f"/{r['slug']}", r["id"], r["title"], r["desc"], short=r["short"]) for r in same)
        ln = v.get("len") or 0
        mins = (f"{ln // 60} min {ln % 60:02d} s" if ln >= 60 else f"{ln} s") if ln else ""
        meta = f"Video length: {mins} · Posted {v['date']}" if mins else f"Posted {v['date']}"
        watch = f"{YT}/shorts/{v['id']}" if v["short"] else f"{YT}/watch?v={v['id']}"
        body = f"""
<p class="crumbs"><a href="/">Home</a> › <a href="{hub}">{e(name)}</a></p>
<section class="hero">
<p class="eyebrow">{e(name)}</p>
<h1>{e(v['title'])}</h1>
</section>
<div class="two">
<div>{player(v['id'], v['title'], v['short'])}</div>
<div class="panel">
<h2>About this design</h2>
<p>{e(v['desc'])}</p>
<p class="note">{meta}</p>
<div class="btns"><a class="btn" href="{watch}">Watch on YouTube</a>
<a class="btn alt" href="{SUB}">Subscribe</a></div>
<p>🎨 <a href="{AMAZON}" rel="sponsored nofollow">Rangoli colours we use</a></p>
</div>
</div>
<h2>More designs like this</h2>
<div class="grid{' shorts' if v['short'] else ''}">{rel_html}</div>
<p style="margin-top:24px"><a href="{hub}">See all {e(name)} →</a></p>
"""
        ld = [{"@context": "https://schema.org", **vobj(v, url)},
              breadcrumb_ld([("Home", BASE + "/"), (name, BASE + hub), (v["title"], url)])]
        page(f"{v['slug']}.html", f"{v['title']} | Divya Rangoli Arts", v["desc"][:155], body, ld, thumb(v["id"], v["short"]))
        sitemap.append((url, v["date"]))
        out.append((v, f"/{v['slug']}"))
    return out


def grids(entries):
    longs = [(v, h) for v, h in entries if not v["short"]]
    shorts = [(v, h) for v, h in entries if v["short"]]
    s = ""
    if longs:
        s += '<div class="grid">' + "".join(card(h, v["id"], v["title"], v["desc"]) for v, h in longs) + "</div>"
    if shorts:
        s += ('<h2>Shorts</h2><div class="grid shorts">' if longs else '<div class="grid shorts">') + \
             "".join(card(h, v["id"], v["title"], v["desc"], short=True) for v, h in shorts) + "</div>"
    return s


def item_list(name, hub, entries):
    return [{"@context": "https://schema.org", "@type": "ItemList", "name": name,
             "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": BASE + h} for i, (v, h) in enumerate(entries)]},
            breadcrumb_ld([("Home", BASE + "/"), (name, BASE + hub)])]


HUB_TEXT = {
    "sankranthi": ("Bhogi · Sankranthi · Kanuma", "Sankranthi Muggulu and Pongal Kolam designs",
                   "సంక్రాంతి ముగ్గులు – భోగి, సంక్రాంతి, కనుమ",
                   "Big colour rangoli, chukkala muggulu, pot (kundala) muggulu and sugarcane designs for Bhogi, Sankranthi and Kanuma, and the same designs as Pongal kolam, Makar Sankranti rangoli, Uttarayan and Lohri rangoli.",
                   "Sankranthi Muggulu 2027: Pongal Kolam and Makar Sankranti Rangoli Designs | సంక్రాంతి ముగ్గులు",
                   "Sankranthi muggulu and Pongal kolam designs with step by step videos: chukkala muggulu, kundala muggu, colour rangoli for Bhogi, Sankranthi and Kanuma."),
    "newyear": ("1 January", "New Year Rangoli designs", "కొత్త సంవత్సరం ముగ్గులు",
                "Happy New Year rangoli and muggulu designs with dots and colours, to welcome the new year at your doorstep.",
                "New Year Rangoli 2027: Happy New Year Muggulu and Kolam Designs | న్యూ ఇయర్ ముగ్గులు",
                "Happy New Year rangoli designs with dots and colours: easy New Year muggulu and kolam, step by step videos."),
    "more": ("Every festival, every day", "More rangoli designs", "మరిన్ని ముగ్గులు",
             "Chukkala muggulu, flower rangoli and festival designs from the channel.",
             "Rangoli Designs: Easy Muggulu and Kolam Videos | Divya Rangoli Arts",
             "Easy rangoli, muggulu and kolam designs with step by step videos from Divya Rangoli Arts."),
}


def simple_hub(sec, entries, playlist=None):
    name, hub = SECTIONS[sec]
    eyebrow, h1, te, lead, title, desc = HUB_TEXT[sec]
    first = entries[0][0]
    body = f"""
<section class="hero">
<p class="eyebrow">{e(eyebrow)}</p>
<h1>{e(h1)}<span class="te">{e(te)}</span></h1>
<p class="lead">{e(lead)}</p>
<div class="btns"><a class="btn" href="{SUB}">Subscribe for a new muggu every day</a>
{f'<a class="btn alt" href="{YT}/playlist?list={playlist}">Watch the full playlist</a>' if playlist else ''}
<a class="btn alt" href="/dhanurmasam-muggulu">Dhanurmasam series</a></div>
</section>
{player(first['id'], first['title'], first['short'])}
<p class="sub">{len(entries)} designs, newest first.</p>
<h2>All designs</h2>
<p class="sub">Newest first. Tap a design to watch it step by step.</p>
{grids(entries)}
"""
    page(hub[1:] + ".html", title, desc, body, item_list(name, hub, entries), thumb(first["id"], first["short"]))
    sitemap.append((BASE + hub, entries[0][0]["date"]))


def main():
    global NAV, SK_IDS
    data = json.load(open(DATA, encoding="utf-8"))
    _sk = load_sk()
    SK_IDS = {p["id"] for p in _sk.get("videos", [])} | set(_sk.get("scheduled", []))
    if "--offline" not in sys.argv:
        try:
            added = fetch_new(data)
            print("new videos:", [v["id"] for v in added])
        except Exception as ex:
            print("feed fetch failed, rebuilding from stored data:", ex)
        try:
            add_playlist(data)
        except Exception as ex:
            print("playlist import failed:", ex)
    vids = sorted(data["videos"], key=lambda v: (v.get("published") or v["date"]), reverse=True)
    by = {k: [v for v in vids if v["section"] == k] for k in SECTIONS}
    has_sk = bool(by["sankranthi"]) or any("sankranthi" in v.get("also", []) for v in vids)
    NAV = "\n".join(f'<a href="{SECTIONS[k][1]}">{SECTIONS[k][0]}</a>'
                    for k in ("sankranthi", "dhanurmasam", "newyear", "gadapa") if by[k] or (k == "sankranthi" and has_sk))

    pages = {k: video_pages(by[k], k) for k in SECTIONS if by[k]}

    # ---- Dhanurmasam hub
    dh = pages["dhanurmasam"]
    dlong = [x for x in dh if not x[0]["short"]]
    top = (dlong or dh)[0][0]
    body = f"""
<section class="hero">
<p class="eyebrow">Dhanurmasam 2026–27 · 16 December to 14 January</p>
<h1>Dhanurmasam Muggulu: a new design every day<span class="te">ధనుర్మాసం ముగ్గులు – సంక్రాంతి వరకు ప్రతి రోజు ఒక కొత్త ముగ్గు</span></h1>
<p class="lead">Dhanurmasam (Margazhi) is the month when every Telugu and Tamil home draws a fresh muggu at the doorstep before sunrise.
Here is our day by day series: geethala muggulu, sikku kolams, chukkala muggulu and colour rangoli, all leading up to Bhogi and Sankranthi.</p>
<div class="btns"><a class="btn" href="{SUB}">Subscribe for the daily muggu</a>
<a class="btn alt" href="/gadapa-muggulu">Door border designs</a></div>
</section>
{player(top['id'], top['title'], top['short'])}
<h2>All Dhanurmasam designs</h2>
<p class="sub">Newest first. Tap a design to watch it step by step.</p>
{grids(dh)}
<h2>Tips for drawing Dhanurmasam muggulu</h2>
<ul class="tips">
<li>Sweep and sprinkle water (kallapi) on the doorstep first, so the muggu powder sits well.</li>
<li>Start with the dots: count the rows carefully, as most geethala muggulu depend on an exact dot grid.</li>
<li>Draw the outline in white first, then fill colours from the centre outwards.</li>
<li>Add a gobbemma (cow dung ball) with a flower in the centre, as is the tradition in Dhanurmasam.</li>
<li>Keep bigger designs for Bhogi, Sankranthi and Kanuma, and draw smaller ones on other days.</li>
</ul>
"""
    page("dhanurmasam-muggulu.html", "Dhanurmasam Muggulu 2026-27: Daily Kolam and Rangoli Designs | ధనుర్మాసం ముగ్గులు",
         "Dhanurmasam muggulu for every day till Sankranthi: easy geethala muggulu, sikku kolams, chukkala muggulu and colour rangoli designs with step by step videos.",
         body, item_list("Dhanurmasam Muggulu", "/dhanurmasam-muggulu", dh), thumb(top["id"], top["short"]))
    sitemap.append((BASE + "/dhanurmasam-muggulu", dh[0][0]["date"]))

    # ---- Gadapa hub
    gd = pages["gadapa"]
    feat = "".join(card(h, v["id"], v["title"], v["desc"], short=v["short"]) for v, h in gd)
    groups = ""
    for name, items in data["gadapa_festival"].items():
        cs = "".join(f'<a class="card" href="{YT}/shorts/{vid}"><img src="{thumb(vid, True)}" alt="{e(name)} design" loading="lazy" width="480" height="853"></a>'
                     for vid, _ in items)
        groups += f'<h2>{e(name)}</h2>\n<div class="grid shorts">{cs}</div>\n'
    body = f"""
<section class="hero">
<p class="eyebrow">Door border rangoli</p>
<h1>Gadapa Muggulu: door border rangoli designs<span class="te">గడప ముగ్గులు – లక్ష్మీ పాదాలు, దీపాలు, తామర పువ్వులతో అందమైన బార్డర్ ముగ్గులు</span></h1>
<p class="lead">Gadapa muggulu are the border designs drawn along the threshold (gadapa) and in front of the main door.
Most take only a few minutes, so you can draw a fresh one every day: Lakshmi padalu for Fridays, deepams for Karthika masam and Vaikunta Ekadasi, and lotus borders for Sankranthi.</p>
<div class="btns"><a class="btn" href="{YT}/playlist?list={data['playlist_gadapa']}">Watch the full playlist</a>
<a class="btn alt" href="{SUB}">Subscribe</a></div>
</section>
<h2>Latest door border designs</h2>
<p class="sub">Short videos, about one minute each.</p>
<div class="grid shorts">{feat}</div>
{groups}
<h2>How to draw a neat gadapa muggu</h2>
<ul class="tips">
<li>Clean the threshold and apply turmeric or kallapi first, so the border stands out.</li>
<li>Use a thin, even line of powder: hold it between thumb and forefinger and move steadily along the door.</li>
<li>Repeat one small motif (deepam, lotus, swirl) at equal spacing; mark the spacing with dots first.</li>
<li>Draw Lakshmi padalu walking into the house, never out of it.</li>
</ul>
"""
    page("gadapa-muggulu.html", "Gadapa Muggulu: Easy Door Border Rangoli Designs | గడప ముగ్గులు",
         "Easy gadapa muggulu and door border rangoli designs with Lakshmi padalu, deepams and lotus flowers, for Fridays, Dhanurmasam, Karthika masam and Sankranthi.",
         body, item_list("Gadapa Muggulu", "/gadapa-muggulu", gd), thumb(gd[0][0]["id"], True))
    sitemap.append((BASE + "/gadapa-muggulu", gd[0][0]["date"]))

    # Sankranthi hub lists its own videos plus every Sankranthi video filed under another section
    sk_entries = list(pages.get("sankranthi", []))
    sk_ids = {v["id"] for v, _ in sk_entries}
    for k in pages:
        if k == "sankranthi":
            continue
        sk_entries += [(v, h) for v, h in pages[k] if "sankranthi" in v.get("also", []) and v["id"] not in sk_ids]
    sk_entries.sort(key=lambda x: (x[0].get("published") or x[0]["date"]), reverse=True)
    if sk_entries:
        pages_sk = sk_entries
        simple_hub("sankranthi", pages_sk, playlist=load_sk().get("playlist"))
    for k in ("newyear", "more"):
        if k in pages:
            simple_hub(k, pages[k])

    # ---- Home
    cat_img = {"sankranthi": None, "dhanurmasam": None, "newyear": None, "gadapa": None}
    sub_txt = {"sankranthi": "Bhogi, Sankranthi and Kanuma designs", "dhanurmasam": "A new design every day till Sankranthi",
               "newyear": "Happy New Year muggulu", "gadapa": "Door border designs in a minute"}
    cats = ""
    if sk_entries:
        pages.setdefault("sankranthi", [])
    for k in cat_img:
        src = sk_entries if k == "sankranthi" else pages.get(k)
        if src:
            v = src[0][0]
            cats += (f'<a class="cat" href="{SECTIONS[k][1]}"><img src="{thumb(v["id"], v["short"])}" alt="{e(SECTIONS[k][0])}" loading="lazy">'
                     f'<span>{e(SECTIONS[k][0])}<small>{e(sub_txt[k])}</small></span></a>')
    allp = sorted([x for k in pages for x in pages[k]], key=lambda x: (x[0].get("published") or x[0]["date"]), reverse=True)
    latest_long = [x for x in allp if not x[0]["short"]][:6]
    latest = "".join(card(h, v["id"], v["title"], v["desc"], tag=SECTIONS[v["section"]][0]) for v, h in latest_long)
    body = f"""
<section class="hero">
<p class="eyebrow">Telugu rangoli channel · 79K subscribers</p>
<h1>Easy rangoli, muggulu and kolam designs<span class="te">ప్రతి పండుగకు సులభమైన ముగ్గులు</span></h1>
<p class="lead">Divya Rangoli Arts shares step by step rangoli videos for every festival and every day: chukkala muggulu, geethala muggulu, sikku kolams, door borders and colour rangoli.</p>
<div class="btns"><a class="btn" href="{SUB}">Subscribe on YouTube</a>
<a class="btn alt" href="{INSTA}">Instagram</a></div>
</section>
<div class="cats">{cats}</div>
<h2>Latest designs</h2>
<div class="grid">{latest}</div>
<h2>About the comment reply tool</h2>
<p>The channel uses a small tool, <strong>Divya Rangoli Comment Replies</strong>, used only by the Divya Rangoli Arts channel owner.
It reads public comments on the channel's own YouTube videos and posts thank-you replies with a subscribe link, or a link to the rangoli colour product when someone asks about it.
See the <a href="/privacy.html">privacy policy</a>.</p>
"""
    ld = [{"@context": "https://schema.org", "@type": "Organization", "name": "Divya Rangoli Arts", "url": BASE + "/",
           "sameAs": [CHANNEL, INSTA], "email": "sagarsdivya1@gmail.com"},
          {"@context": "https://schema.org", "@type": "WebSite", "name": "Divya Rangoli Arts", "url": BASE + "/"}]
    page("index.html", "Divya Rangoli Arts: Easy Rangoli, Muggulu and Kolam Designs",
         "Step by step rangoli videos for every festival: Dhanurmasam muggulu, Sankranthi muggulu, gadapa door borders, chukkala muggulu and New Year rangoli designs.",
         body, ld, thumb(latest_long[0][0]["id"]) if latest_long else None)
    sitemap.insert(0, (BASE + "/", allp[0][0]["date"]))
    sitemap.append((BASE + "/privacy.html", "2026-12-24"))

    with open(os.path.join(OUT, "sitemap.xml"), "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n')
        for u, d in sitemap:
            f.write(f"<url><loc>{u}</loc><lastmod>{d}</lastmod></url>\n")
        f.write("</urlset>\n")
    with open(os.path.join(OUT, "robots.txt"), "w") as f:
        f.write(f"User-agent: *\nAllow: /\nDisallow: /_build/\nSitemap: {BASE}/sitemap.xml\n")
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("pages:", len(sitemap))


if __name__ == "__main__":
    main()
