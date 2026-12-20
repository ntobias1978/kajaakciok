#!/usr/bin/env python3
"""Glovo akciók letöltése -> glovo.json. A szállítási címet a GLOVO_COOKIE környezeti változó adja
(a glovo_delivery_address süti értéke, GitHub secretként tárolva, hogy a cím ne legyen nyilvános)."""
import json, os, re, sys, html, time, datetime, urllib.request, urllib.error, urllib.parse

BASE = "https://glovoapp.com"
LIST = BASE + "/es/es/madrid/categories/comida_1?promotions=PROMOTIONS"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
COOKIE = os.environ.get("GLOVO_COOKIE", "").strip()
if not COOKIE: sys.exit("Nincs GLOVO_COOKIE, a Glovo kimarad.")
# A Glovo a sütit kétszer URL-kódolva várja; bármilyen formában jön, ide normalizáljuk.
_v = COOKIE.split("=", 1)[1] if COOKIE.startswith("glovo_delivery_address=") else COOKIE
while not _v.startswith("{"): _v = urllib.parse.unquote(_v)
COOKIE = "glovo_delivery_address=" + urllib.parse.quote(urllib.parse.quote(json.dumps(json.loads(_v), separators=(",", ":")), safe=""), safe="")
H = {"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9", "Cookie": COOKIE}

def get(url, tries=5):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=25) as r:
                return r.geturl(), r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if i == tries - 1 or e.code not in (403, 429, 500, 502, 503): raise
            time.sleep(20 * (i + 1) if e.code in (403, 429) else 3)   # a Glovo sok kérés után korlátoz
        except Exception:
            if i == tries - 1: raise
            time.sleep(3)

def texts(fragment):
    return [html.unescape(t).strip() for t in re.findall(r">([^<>]+)<", fragment) if t.strip()]

def cards(page):
    out = {}
    for m in re.finditer(r'<a [^>]*data-testid="store-card"[^>]*href="/es/es/madrid/stores/([^"?]+)', page):
        slug = m.group(1)
        body = page[m.end():].split("</a>", 1)[0]
        t = texts(body)
        promo = re.findall(r'data-style="promotion"[^>]*>([^<]+)<', body)
        rating = next((x for x in t if re.fullmatch(r"\d{1,3}%", x)), None)
        rev = next((x[1:-1] for x in t if re.fullmatch(r"\(.+\)", x)), "")
        m_eta = re.search(r"\d+\s*[-–]\s*\d+\s*(?:min|′|')", " ".join(t))
        eta = m_eta.group(0) if m_eta else ""
        name = re.search(r"<h3[^>]*>(.*?)</h3>", body, re.S)
        out[slug] = {"name": html.unescape(re.sub("<[^>]+>", "", name.group(1))).strip() if name else slug,
                     "banner": html.unescape(promo[0]).strip() if promo else "", "rating": rating, "reviews": rev, "eta": eta}
    return out

def rsc(page):
    return "".join(json.loads('"' + m + '"') for m in re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', page))

def store(slug):
    try:
        url, page = get(f"{BASE}/es/es/madrid/stores/{slug}")
    except Exception as e:
        print("hiba", slug, e, file=sys.stderr); return None
    if "/stores/" not in url: return None          # ide nem szállít -> főoldalra irányít
    r = rsc(page); dec = json.JSONDecoder()
    i = r.find('"store":{"id"')
    if i < 0: return None
    st, _ = dec.raw_decode(r, i + 8)
    deals, seen = [], set()
    for m in re.finditer(r'"promotions":\[\{', r):
        try: promos, _ = dec.raw_decode(r, m.start() + 13)
        except Exception: continue
        back = r[max(0, m.start() - 800):m.start()]
        nm = list(re.finditer(r'"name":"((?:[^"\\]|\\.)*)","price":([\d.]+)', back))
        if not nm: continue
        name, price = json.loads('"' + nm[-1].group(1) + '"'), float(nm[-1].group(2))
        for p in promos:
            if p.get("isPrime"): continue
            if p.get("type") == "TWO_FOR_ONE": d = [name, "2x1", price]
            elif p.get("type") == "PERCENTAGE_DISCOUNT" and p.get("price") is not None:
                d = [name, f'-{round(p.get("percentage") or 0)}%', p["price"], price]
            else: continue
            k = (name, d[1])
            if k not in seen: seen.add(k); deals.append(d)
    return st, deals

def main(out_dir):
    _, first = get(LIST)
    types = sorted(set(re.findall(r"comida_1\?[^\"]*?type=([a-z0-9_-]+)", first)))
    allc = cards(first)
    for t in types:
        try: allc.update({k: v for k, v in cards(get(f"{LIST}&type={t}")[1]).items() if k not in allc})
        except Exception as e: print("lista hiba", t, e, file=sys.stderr)
        time.sleep(0.3)
    print(f"{len(types)} típus, {len(allc)} akciós bolt a listákban", file=sys.stderr)
    # Csak a kártyán is akciót hirdető boltok (Prime-only és első rendelés kedvezmény nem számít)
    slugs = [k for k, v in allc.items() if v["banner"] and not re.search(r"prime|primer pedido|nuevos", v["banner"], re.I)]
    print(f"{len(slugs)} bolt oldalát nézem meg", file=sys.stderr)
    res = {}
    for s in slugs:
        res[s] = store(s); time.sleep(1.0)
    rows = []
    for s in slugs:
        x = res.get(s)
        if not x: continue
        st, deals = x
        if not deals: continue
        c = allc[s]
        rp = re.sub(r"\D", "", str(st.get("rating") or c["rating"] or "")) or None
        rows.append([s, st.get("name") or c["name"], "|".join(f["slug"] for f in st.get("filters") or []),
                     int(rp) if rp else None, c["reviews"], c["eta"], (st.get("deliveryFeeInfo") or {}).get("fee"),
                     1 if st.get("open") else 0, c["banner"], deals[:12]])
    if len(rows) < 15: sys.exit(f"Gyanúsan kevés Glovo bolt ({len(rows)}), nem írom felül.")
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    json.dump({"updated": now, "source": "Glovo", "area": "Madrid 28017",
               "fields": ["slug", "name", "cuisines", "ratingPct", "reviews", "eta", "fee", "openNow", "banners", "deals[name,tag,price,origPrice]"],
               "rows": rows}, open(f"{out_dir}/glovo.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"kész: {len(rows)} Glovo bolt akcióval", file=sys.stderr)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
