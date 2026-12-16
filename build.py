#!/usr/bin/env python3
"""Static site builder for BBSR Royal Cabs & Travels (Python 3.8+, stdlib only).

  python build.py          build dist/ (pings IndexNow only if the site is already live)
  python build.py --ping   ping IndexNow from the existing dist/ (run after deploying)

data.csv headers (case-insensitive, aliases accepted):
  from/locality (required), to/destination, fare/price, km/distance,
  vehicle/car, rating_value, review_count (only REAL, verifiable reviews)
"""
import csv, datetime, hashlib, html, json, re, shutil, sys, urllib.request
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

LOCKED_DOMAIN = "https://bbsr-travel.pages.dev"
SITE_NAME = "BBSR Royal Cabs & Travels"
WHATSAPP_NUMBER = "919827060887"
PROMO_CODE = "VIP150BBSR"
INDEXNOW_KEY = "7eb957f3545445daae0adcbab99f28df"
OUTPUT_DIR = "dist"

ROOT = Path(__file__).resolve().parent
DIST = ROOT / OUTPUT_DIR
TODAY = datetime.date.today()
ISO = TODAY.isoformat()
NICE = TODAY.strftime("%d %B %Y")
CHUNK = 2500
esc = lambda s: html.escape(str(s), quote=True)

ALIASES = {
    "from": ("from", "locality", "area", "pickup", "source", "from_location"),
    "to": ("to", "destination", "drop", "to_location"),
    "fare": ("fare", "price", "rate", "amount"),
    "km": ("km", "distance", "distance_km"),
    "vehicle": ("vehicle", "car", "car_type", "cab_type"),
    "rating": ("rating_value",),
    "reviews": ("review_count",),
}

CSS = """
:root{--bg:#f4f8f7;--card:#fff;--ink:#0c2a33;--mut:#4d6870;--line:#cbdcd9;--deep:#0b3b4a;--gold:#f2b51d;--wa:#0f7a43;color-scheme:light}
@media(prefers-color-scheme:dark){:root{--bg:#08191f;--card:#0f262e;--ink:#e8f2f0;--mut:#9fbab9;--line:#24434b;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.6 Barlow,system-ui,sans-serif}
header,footer{background:var(--deep);color:#fff;padding:14px 16px}header a,footer a{color:#fff;margin-right:14px}
main{max-width:860px;margin:auto;padding:16px}a{color:inherit}
h1,h2{font-family:'Barlow Condensed',Impact,sans-serif;line-height:1.1}h1{font-size:2.3rem}
.live{display:inline-block;background:var(--gold);color:#111;font-weight:700;padding:3px 10px;border-radius:4px}
.stone{background:var(--card);border:3px solid var(--ink);border-top:22px solid var(--gold);border-radius:90px 90px 8px 8px;text-align:center;padding:18px;max-width:340px;margin:18px auto}
.stone b{display:block;font:700 2.6rem 'Barlow Condensed',sans-serif}
.box{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:18px 0}
.pass{border:2px dashed var(--gold)}
.btn{display:inline-block;background:var(--wa);color:#fff;font-weight:700;padding:12px 20px;border-radius:8px;text-decoration:none}
ul.links{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:6px}
ul.links a{display:block;background:var(--card);border:1px solid var(--line);border-radius:6px;padding:8px 10px}
input{width:100%;padding:14px;font:inherit;border:2px solid var(--deep);border-radius:8px;background:var(--card);color:var(--ink)}
a:focus-visible,input:focus-visible{outline:3px solid var(--gold)}
"""

# Raw string: the \uXXXX escapes are interpreted by JavaScript, not Python.
JS = r"""
(function(){
var NUM="__NUM__",PROMO="__PROMO__";
document.querySelectorAll("a[data-wa]").forEach(function(a){
  var d=a.dataset,m;
  if(d.wa==="sponsor"){
    m="\uD83D\uDC51 Exclusive Area Monopoly enquiry\n\uD83D\uDCCD Area: "+d.area+"\nPlease share sponsor pricing.";
  }else{
    m="\uD83D\uDE95 Cab booking\n\uD83D\uDCCD "+d.route+(d.fare?"\nListed fare: \u20B9"+d.fare:"")+"\n\uD83D\uDC51 Code: "+PROMO;
  }
  a.href="https://api.whatsapp.com/send?phone="+NUM+"&text="+encodeURIComponent(m);
});
var q=document.getElementById("q");
if(!q)return;
var out=document.getElementById("results"),top=document.getElementById("top"),data=null,loading=null;
function render(){
  var words=q.value.toLowerCase().split(/\s+/).filter(Boolean);
  out.textContent="";top.hidden=words.length>0;
  if(!words.length||!data)return;
  var hits=data.filter(function(r){var t=r[0].toLowerCase();return words.every(function(w){return t.indexOf(w)>-1;});});
  if(!hits.length){var p=document.createElement("li");p.textContent="No route found. Message us on WhatsApp for a quote.";out.appendChild(p);return;}
  hits.slice(0,60).forEach(function(r){
    var li=document.createElement("li"),a=document.createElement("a");
    a.href="/"+r[1];a.textContent=r[0];li.appendChild(a);out.appendChild(li);
  });
}
q.addEventListener("input",function(){
  if(data){render();return;}
  if(!loading)loading=fetch("/search.json").then(function(r){return r.json();}).then(function(j){data=j;render();})
    .catch(function(){loading=null;top.hidden=false;});
});
})();
"""


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:90].strip("-")
    return s or "route-" + hashlib.md5(text.encode()).hexdigest()[:10]


def number(value):
    try:
        n = float(re.sub(r"[^\d.]", "", value or ""))
        return int(n) if n.is_integer() else n
    except ValueError:
        return None


def load_routes():
    path = ROOT / "data.csv"
    if not path.exists():
        sys.exit("ERROR: put data.csv next to build.py")
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        heads = {(h or "").strip().lower(): h for h in (reader.fieldnames or [])}
        cols = {k: next((heads[a] for a in v if a in heads), None) for k, v in ALIASES.items()}
        if not cols["from"]:
            sys.exit("ERROR: data.csv needs a 'from' or 'locality' column. Found: " + ", ".join(heads))
        routes, seen, used = [], set(), {"index", "all-routes", "404", "sitemap"}
        for row in reader:
            r = {k: (row.get(c) or "").strip() if c else "" for k, c in cols.items()}
            key = (r["from"].lower(), r["to"].lower(), r["vehicle"].lower())
            if not r["from"] or key in seen:
                continue
            seen.add(key)
            r["name"] = f"{r['from']} to {r['to']} cab" if r["to"] else f"Cab service in {r['from']}"
            if r["vehicle"]:
                r["name"] += f" ({r['vehicle']})"
            base = slugify(r["name"])
            slug, i = base, 2
            while slug in used or re.fullmatch(r"sitemap-\d+", slug):
                slug, i = f"{base}-{i}", i + 1
            used.add(slug)
            r["slug"], r["fare"], r["km"] = slug, number(r["fare"]), number(r["km"])
            routes.append(r)
    if not routes:
        sys.exit("ERROR: data.csv has no usable rows")
    return routes


def real_rating(r):
    """AggregateRating is emitted only from real values supplied in data.csv."""
    value, count = number(r["rating"]), number(r["reviews"])
    if value and count and 1 <= value <= 5 and count >= 1:
        return value, int(count)
    return None


def schema(url, title, desc, faqs, route=None):
    service = {
        "@type": "TaxiService", "@id": url + "#service", "name": title, "description": desc,
        "url": url, "areaServed": route["from"] if route else "Bhubaneswar",
        "provider": {"@type": "Organization", "name": SITE_NAME, "url": LOCKED_DOMAIN + "/",
                     "telephone": "+" + WHATSAPP_NUMBER},
    }
    if route and route["fare"]:
        service["offers"] = {"@type": "Offer", "price": route["fare"], "priceCurrency": "INR", "url": url}
    if route and real_rating(route):
        value, count = real_rating(route)
        service["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": value,
                                      "reviewCount": count, "bestRating": 5}
    graph = [
        {"@type": "WebPage", "@id": url, "url": url, "name": title, "dateModified": ISO},
        service,
        {"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]},
    ]
    data = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False)
    return data.replace("<", "\\u003c")


def wa_link(label, kind="book", route="", fare="", area=""):
    fallback = f"https://api.whatsapp.com/send?phone={WHATSAPP_NUMBER}&text=" + quote(f"{route or area} {PROMO_CODE}")
    return (f'<a class="btn" rel="nofollow" href="{esc(fallback)}" data-wa="{kind}" data-route="{esc(route)}" '
            f'data-fare="{esc(fare or "")}" data-area="{esc(area)}">{esc(label)}</a>')


def link_list(items, attrs=""):
    lis = "".join(f'<li><a href="/{r["slug"]}">{esc(r["name"])}</a></li>' for r in items)
    return f'<ul class="links"{attrs}>{lis}</ul>'


def page(path, title, desc, body, faqs, ver, route=None):
    url = LOCKED_DOMAIN + path
    full = f"{title} | {NICE} | {SITE_NAME}"
    faq_html = "".join(f"<h3>{esc(q)}</h3><p>{esc(a)}</p>" for q, a in faqs)
    return f"""<!doctype html>
<html lang="en-IN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(full)}</title><meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{esc(url)}">
<meta property="og:title" content="{esc(full)}"><meta property="og:url" content="{esc(url)}">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow:wght@400;700&family=Barlow+Condensed:wght@700&display=swap">
<link rel="stylesheet" href="/style.css?v={ver}">
<script type="application/ld+json">{schema(url, title, desc, faqs, route)}</script>
<script src="/app.js?v={ver}" defer></script></head>
<body><header><a href="/"><b>{esc(SITE_NAME)}</b></a><a href="/all-routes">All routes</a></header>
<main><span class="live">LIVE RATES UPDATED: <time datetime="{ISO}">{NICE}</time></span>
{body}
<section class="box"><h2>Common questions</h2>{faq_html}</section></main>
<footer><a href="/">Home</a><a href="/all-routes">All routes</a> &copy; {TODAY.year} {esc(SITE_NAME)}</footer></body></html>"""


def related(i, routes, by_from, by_to, pos):
    """Six unique contextual links: same pickup, same drop, then ring neighbours."""
    me, picked = routes[i], []
    def add(j):
        if j != i and j not in picked and len(picked) < 6:
            picked.append(j)
    for group, key, limit in ((by_from, me["from"], 3), (by_to, me["to"], 2)):
        if key:
            members = group[key]
            start = pos[group is by_to][i]
            for step in range(1, min(limit, len(members) - 1) + 1):
                add(members[(start + step) % len(members)])
    for step in range(1, len(routes)):
        if len(picked) >= 6:
            break
        add((i + step) % len(routes))
    links = [(f'/{routes[j]["slug"]}', routes[j]["name"]) for j in picked]
    links += [("/", "Cab booking home"), ("/all-routes", "Full route directory")]
    return "".join(f'<li><a href="{u}">{esc(n)}</a></li>' for u, n in links[:6])


def route_page(i, routes, by_from, by_to, pos, ver):
    r = routes[i]
    fare = f"\u20b9{r['fare']:,}" if r["fare"] else "On request"
    facts = f"Pickup: {r['from']}."
    if r["to"]:
        facts += f" Drop: {r['to']}."
    if r["km"]:
        facts += f" Distance: about {r['km']} km."
    if r["vehicle"]:
        facts += f" Vehicle: {r['vehicle']}."
    faqs = [
        (f"What is the fare for {r['name']}?",
         f"The listed fare is {fare}. Confirm the final amount, tolls and parking on WhatsApp before booking."
         if r["fare"] else "Send your date and time on WhatsApp to get a fare quote."),
        (f"How do I book a cab from {r['from']}?",
         f"Message {SITE_NAME} on WhatsApp at +{WHATSAPP_NUMBER} with your pickup time and code {PROMO_CODE}."),
    ]
    if r["km"]:
        faqs.append((f"How far is this trip from {r['from']}?", f"The listed distance is about {r['km']} km."))
    rating = real_rating(r)
    rating_html = f"<p>Rated {rating[0]} out of 5 from {rating[1]} reviews.</p>" if rating else ""
    body = f"""<h1>{esc(r['name'])}</h1><p>{esc(facts)}</p>{rating_html}
<div class="stone">Listed fare<b>{fare}</b>{wa_link("Book on WhatsApp", route=r['name'], fare=r['fare'])}</div>
<section class="box pass"><h2>Exclusive Area Monopoly: {esc(r['from'])}</h2>
<p>Run a hotel, travel desk or local business? Ask to be the only sponsor featured for {esc(r['from'])}.</p>
{wa_link("Ask about sponsorship", "sponsor", area=r['from'])}</section>
<h2>Related cab routes</h2><ul class="links">{related(i, routes, by_from, by_to, pos)}</ul>"""
    desc = f"{r['name']}: fare {fare}. Book on WhatsApp with code {PROMO_CODE}. Rates dated {NICE}."
    return page("/" + r["slug"], r["name"], desc, body, faqs, ver, r)


def write(name, text):
    (DIST / name).write_text(text, encoding="utf-8")


def build():
    routes = load_routes()
    if DIST.is_symlink():
        sys.exit("ERROR: dist is a symlink; refusing to delete it")
    shutil.rmtree(DIST, ignore_errors=True)
    DIST.mkdir(parents=True)
    js = JS.replace("__NUM__", WHATSAPP_NUMBER).replace("__PROMO__", PROMO_CODE)
    ver = hashlib.md5((CSS + js).encode()).hexdigest()[:8]
    write("style.css", CSS)
    write("app.js", js)

    by_from, by_to, pos = defaultdict(list), defaultdict(list), ({}, {})
    for i, r in enumerate(routes):
        pos[0][i] = len(by_from[r["from"]])
        by_from[r["from"]].append(i)
        if r["to"]:
            pos[1][i] = len(by_to[r["to"]])
            by_to[r["to"]].append(i)
    for i, r in enumerate(routes):
        write(r["slug"] + ".html", route_page(i, routes, by_from, by_to, pos, ver))
    write("search.json", json.dumps([[r["name"], r["slug"]] for r in routes], ensure_ascii=False, separators=(",", ":")))

    areas = sorted(by_from, key=lambda a: (-len(by_from[a]), a))
    anchors = {a: "area-" + slugify(a) + "-" + hashlib.md5(a.encode()).hexdigest()[:4] for a in areas}
    faqs = [
        ("How do I book?", f"Send your pickup, drop and time on WhatsApp to +{WHATSAPP_NUMBER}."),
        ("What is the royal pass code?", f"Quote {PROMO_CODE} when you book and confirm the offer terms on WhatsApp."),
    ]
    quick = "".join(f'<li><a href="/all-routes#{anchors[a]}">{esc(a)}</a></li>' for a in areas[:30])
    six = link_list(routes[:6])
    home = f"""<h1>Bhubaneswar cabs, booked on WhatsApp</h1>
<section class="box pass"><h2>Royal pass: {PROMO_CODE}</h2><p>Quote this code with your booking.</p>
{wa_link("Claim on WhatsApp", route="Royal pass booking")}</section>
<label for="q">Search your route</label><input id="q" type="search" placeholder="Area or destination" autocomplete="off">
<ul class="links" id="results" aria-live="polite"></ul>
<div id="top"><h2>Popular picks</h2>{six}<h2>Pickup areas</h2><ul class="links">{quick}</ul>
<h2>More routes</h2>{link_list(routes[6:250])}</div>"""
    write("index.html", page("/", "Bhubaneswar Cab Booking", f"Cab routes and fares from Bhubaneswar. Rates dated {NICE}.", home, faqs, ver))

    sections = "".join(f'<h2 id="{anchors[a]}">{esc(a)}</h2>{link_list([routes[i] for i in by_from[a]])}' for a in areas)
    write("all-routes.html", page("/all-routes", "All Cab Routes Directory", f"Directory of {len(routes)} cab routes. Updated {NICE}.",
                                  f"<h1>All {len(routes):,} cab routes</h1>{sections}", faqs, ver))
    write("404.html", '<!doctype html><meta charset="utf-8"><meta name="robots" content="noindex">'
                      '<title>Page not found</title><h1>Page not found</h1><p><a href="/all-routes">Browse all routes</a></p>')

    urls = [LOCKED_DOMAIN + "/", LOCKED_DOMAIN + "/all-routes"] + [f"{LOCKED_DOMAIN}/{r['slug']}" for r in routes]
    ns = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
    head = '<?xml version="1.0" encoding="UTF-8"?>\n'
    index = []
    for n, start in enumerate(range(0, len(urls), CHUNK), 1):
        items = "".join(f"<url><loc>{esc(u)}</loc><lastmod>{ISO}</lastmod></url>\n" for u in urls[start:start + CHUNK])
        write(f"sitemap-{n}.xml", f"{head}<urlset {ns}>\n{items}</urlset>\n")
        index.append(f"<sitemap><loc>{LOCKED_DOMAIN}/sitemap-{n}.xml</loc><lastmod>{ISO}</lastmod></sitemap>\n")
    write("sitemap.xml", f"{head}<sitemapindex {ns}>\n{''.join(index)}</sitemapindex>\n")
    write("robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {LOCKED_DOMAIN}/sitemap.xml\n")
    write(INDEXNOW_KEY + ".txt", INDEXNOW_KEY)
    asset = "  ! Cache-Control\n  Cache-Control: public, max-age=31536000, immutable\n"
    write("_headers", "/*\n  X-Robots-Tag: index, follow\n  X-Content-Type-Options: nosniff\n"
                      "  Cache-Control: public, max-age=0, must-revalidate\n"
                      f"/style.css\n{asset}/app.js\n{asset}")

    files = sum(1 for p in DIST.iterdir() if p.is_file())
    print(f"Built {len(routes):,} routes, {files:,} files, {len(index)} sitemaps in {DIST}")
    if files > 20000:
        print("WARNING: over the 20,000-file Cloudflare Pages Free limit.")
    elif files > 1000:
        print("NOTE: over 1,000 files, so dashboard drag-and-drop will not work. Deploy with Wrangler.")


def ping():
    """Submit homepage + first 499 URLs, only once the key file is reachable."""
    try:
        urls = []
        for f in sorted(DIST.glob("sitemap-*.xml"), key=lambda p: int(p.stem.split("-")[1])):
            urls += [html.unescape(u) for u in re.findall(r"<loc>(.*?)</loc>", f.read_text(encoding="utf-8"))]
            if len(urls) >= 500:
                break
        if not urls:
            print("IndexNow skipped: build first.")
            return
        key_url = f"{LOCKED_DOMAIN}/{INDEXNOW_KEY}.txt"
        agent = {"User-Agent": "Mozilla/5.0 (BBSR build.py)"}
        with urllib.request.urlopen(urllib.request.Request(key_url, headers=agent), timeout=15) as res:
            if res.read().decode().strip() != INDEXNOW_KEY:
                raise ValueError("live key file does not match")
        payload = {"host": LOCKED_DOMAIN.split("//")[1], "key": INDEXNOW_KEY,
                   "keyLocation": key_url, "urlList": urls[:500]}
        req = urllib.request.Request("https://api.indexnow.org/indexnow", data=json.dumps(payload).encode(),
                                     headers={**agent, "Content-Type": "application/json; charset=utf-8"})
        with urllib.request.urlopen(req, timeout=30) as res:
            print(f"IndexNow accepted {len(urls[:500])} URLs (HTTP {res.status}).")
    except Exception as exc:
        print(f"IndexNow not sent ({exc}). Deploy first, then run: python build.py --ping")


if __name__ == "__main__":
    if "--ping" not in sys.argv:
        build()
    ping()
