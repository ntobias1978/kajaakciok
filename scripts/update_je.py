#!/usr/bin/env python3
"""Just Eat (Madrid 28017) akciók letöltése -> data.json + details.json."""
import json, re, sys, time, datetime, urllib.request, concurrent.futures as cf

AREA = "https://www.just-eat.es/area/28017-madrid"
OFFERS = "https://i18n.api.just-eat.io/consumeroffers/notifications/es"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
H = {"User-Agent": UA, "Accept-Language": "es-ES,es;q=0.9", "Origin": "https://www.just-eat.es", "Referer": "https://www.just-eat.es/"}

def get(url, tries=3, lang=None):
    h = dict(H, **({"Accept-Language": lang} if lang else {}))
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=40) as r:
                return r.read().decode("utf-8")
        except Exception as e:
            if i == tries - 1: raise
            time.sleep(2 + 3 * i)

def next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1))

def main(out_dir):
    st = next_data(get(AREA))["props"]["appProps"]["preloadedState"]
    rd = st["discovery"]["restaurantList"]["restaurantData"]
    rows, low, keep = [], {}, []
    for r in rd.values():
        if not r.get("isDelivery") or r.get("isTestRestaurant"): continue
        deals = [d for d in (r.get("deals") or []) if d.get("offerType") != "StampCard"]
        if not deals: continue
        f = r.get("deliveryFees") or {}
        mo, mf = f.get("byMinOrder") or {}, f.get("byMinFee") or {}
        eta = (r.get("deliveryEtaMinutes") or {})
        rows.append([r["name"], r["uniqueName"], "|".join(c["uniqueName"] for c in r.get("cuisines") or []),
                     (r.get("rating") or {}).get("starRating") or 0, (r.get("rating") or {}).get("count") or 0,
                     r.get("driveDistanceMeters"), eta.get("rangeLower") or eta.get("approximate"),
                     mo.get("fee", 0), mo.get("minimumAmount", 0), 1 if r.get("isOpenNowForDelivery") else 0,
                     "^".join(f'{d["offerType"]}~{d.get("description","")}' for d in deals),
                     1 if any(d.get("offerType") == "StampCard" for d in r.get("deals") or []) else 0,
                     r.get("deliveryOpeningTimeLocal")])
        if mf and mf.get("fee", 1e9) < mo.get("fee", 0): low[r["uniqueName"]] = [mf["fee"], mf["minimumAmount"]]
        keep.append((r["id"], r["uniqueName"]))
    print(f"{len(rows)} akciós hely / {len(rd)}", file=sys.stderr)

    # Tételes ajánlatok, 10 id/hívás
    offers = {}
    for i in range(0, len(keep), 10):
        ids = keep[i:i+10]
        q = "&".join(f"restaurantIds={x[0]}" for x in ids) + "&optionalProperties=offerMenuItems"
        try:
            for o in json.loads(get(f"{OFFERS}?{q}", lang="en-GB,en;q=0.9")).get("offerNotifications", []):
                if o.get("offerType") == "StampCard" or o.get("consumerSegment") not in (None, "All"): continue
                offers.setdefault(o["restaurantId"], []).append(o)
        except Exception as e:
            print("offers hiba", e, file=sys.stderr)
        time.sleep(0.3)

    def menu(slug):
        try:
            items = next_data(get(f"https://www.just-eat.es/restaurants-{slug}/menu"))["props"]["appProps"]["preloadedState"]["menu"]["restaurant"]["cdn"]["items"]
        except Exception as e:
            print("menü hiba", slug, e, file=sys.stderr); return {}
        m = {}
        for it in items.values():
            vs = it.get("variations") or []
            price = min((v.get("basePrice") or 0) for v in vs) if vs else 0
            m[it["id"]] = (it["name"], price)
            for v in vs: m[v["id"]] = (it["name"] + (f' ({v["name"]})' if v.get("name") else ""), v.get("basePrice") or price)
        return m

    need = [(rid, slug) for rid, slug in keep if any(o.get("offerMenuItems") for o in offers.get(rid, []))]
    with cf.ThreadPoolExecutor(4) as ex:
        menus = dict(zip([s for _, s in need], ex.map(lambda x: menu(x[1]), need)))

    det = {"_fields": ["type", "pct", "minSpendCents", "desc", "itemCount", "topItems[name,orig,new]"]}
    for rid, slug in keep:
        os_ = offers.get(rid)
        if not os_: continue
        mm, out = menus.get(slug, {}), []
        for o in os_:
            its, pct = [], 0
            for mi in o.get("offerMenuItems") or []:
                d = mi.get("discount") or {}
                pct = max(pct, d.get("discountPercentage") or 0)
                if mi["id"] in mm:
                    name, orig = mm[mi["id"]]
                    new = (d["discountedItemPrice"] / 100) if d.get("discountedItemPrice") is not None else 0
                    its.append([name, round(orig, 2), round(new, 2)])
            if o["offerType"] == "Percent":
                m = re.search(r"(\d+)\s*%", o.get("description", "")); pct = int(m.group(1)) if m else pct
            key = (lambda x: x[1] - x[2]) if o["offerType"] == "ItemLevelDiscount" else (lambda x: x[1])
            its.sort(key=key, reverse=True)
            out.append([o["offerType"], pct or 100, (o.get("minimumSpendValue") or {}).get("value", 0),
                        o.get("description", ""), len(o.get("offerMenuItems") or []), its[:3]])
        det[slug] = out

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {"updated": now, "source": "Just Eat", "area": "28017 Madrid",
            "fields": ["name", "slug", "cuisines", "rating", "reviews", "distM", "eta", "fee", "minOrder", "openNow", "deals", "stampCard", "opensAt"],
            "lowFee": low, "rows": rows}
    if len(rows) < 30: sys.exit(f"Gyanúsan kevés hely ({len(rows)}), nem írom felül az adatot.")
    json.dump(data, open(f"{out_dir}/data.json", "w"), ensure_ascii=False, separators=(",", ":"))
    json.dump(det, open(f"{out_dir}/details.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"kész: {len(rows)} hely, {len(det)-1} részletes ajánlat, {len(menus)} menü", file=sys.stderr)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
