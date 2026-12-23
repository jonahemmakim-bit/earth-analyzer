"""AI / machine-learning analyses built on Earth Engine:

* AlphaEarth Foundations satellite embeddings (Google DeepMind) -> unsupervised land zones,
  "find similar places" search and AI change detection with change-type explanation.
* Random-forest classifier trained on points you label (Collect Earth Online style) or on
  automatic WorldCover samples.
* Random-forest regression that downscales NASA GEDI biomass to a 30 m carbon map.
"""

import math
import random

import ee

from ee_core import (S2_BANDS, WORLDCOVER, add_indices, dem, embedding_years, embeddings, gedi_biomass,
                     num, s2_col, safe, worldcover)
from layers import tile_url

ZONE_COLORS = ["e6194b", "3cb44b", "ffe119", "4363d8", "f58231", "911eb4", "46f0f0", "f032e6",
               "bcf60c", "fabebe", "008080", "9a6324", "fffac8", "800000", "aaffc3", "000075"]
C_FRAC = 0.47
CO2_PER_C = 44.0 / 12.0


def _emb_year(c, want=None):
    yrs = embedding_years(str(c.bbox), c.region)
    if not yrs:
        raise RuntimeError("Google's AI satellite embeddings are not available for this location.")
    if want is None:
        want = int(c.end[:4])
    want = int(want)
    if want in yrs:
        return want, yrs
    older = [y for y in yrs if y <= want]
    return (max(older) if older else yrs[0]), yrs


def _annual_s2(region, year):
    col = s2_col(region, "%d-01-01" % year, "%d-01-01" % (year + 1))
    return add_indices(col.median())


def _describe_zone(z, mean_elev):
    ndvi, mndwi, ndbi, ndmi, elev = z.get("ndvi"), z.get("mndwi"), z.get("ndbi"), z.get("ndmi"), z.get("elev")
    if ndvi is None:
        return "Unclassified zone", "No cloud-free imagery to describe this zone."
    if mndwi is not None and mndwi > 0.1 and ndvi < 0.2:
        name = "Open water"
    elif ndvi < 0.12 and mndwi is not None and mndwi > 0.3:
        name = "Snow / ice or bright water"
    elif ndbi is not None and ndbi > -0.05 and ndvi < 0.3:
        name = "Built-up / urban"
    elif ndvi < 0.15:
        name = "Bare ground / rock / sand"
    elif ndvi < 0.3:
        name = "Sparse vegetation / dry land"
    elif ndvi < 0.5:
        name = "Grass, crops or shrubs"
    elif ndvi < 0.7:
        name = "Healthy vegetation / woodland"
    else:
        name = "Dense forest / lush vegetation"
    if elev is not None and mean_elev is not None and abs(elev - mean_elev) > 150:
        name += " (highland)" if elev > mean_elev else " (lowland)"
    desc = "NDVI %.2f, water index %.2f, built index %.2f, moisture %.2f, elevation %.0f m" % (
        ndvi or 0, mndwi or 0, ndbi or 0, ndmi or 0, elev or 0)
    return name, desc


# ---------------------------------------------------------------------------
# 1. Unsupervised AI land zones
# ---------------------------------------------------------------------------

@safe
def zones(c, k=6, year=None):
    k = max(2, min(16, int(k)))
    y, yrs = _emb_year(c, year)
    E = embeddings(c.region, y)
    sc = c.scale(10, 1.5e6)
    sample = E.sample(region=c.region, scale=sc, numPixels=5000, seed=42, geometries=False, tileScale=4)
    clusterer = ee.Clusterer.wekaKMeans(k, seed=7).train(sample)
    cl = E.cluster(clusterer).rename("zone").clip(c.region)
    s2 = _annual_s2(c.region, y)
    stack = ee.Image.cat([s2.select(["NDVI", "MNDWI", "NDBI", "NDMI"]), dem(), cl])
    d = ee.Dictionary({
        "stats": stack.reduceRegion(ee.Reducer.mean().repeat(5).group(5, "zone"), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "area": ee.Image.pixelArea().divide(1e6).addBands(cl).reduceRegion(ee.Reducer.sum().group(1, "zone"), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "elev": dem().reduceRegion(ee.Reducer.mean(), c.region, c.scale(30, 1e6), maxPixels=1e10, bestEffort=True),
    }).getInfo()
    stats = {int(g["zone"]): g["mean"] for g in (d["stats"] or {}).get("groups", [])}
    areas = {int(g["zone"]): g["sum"] for g in (d["area"] or {}).get("groups", [])}
    mean_elev = (d["elev"] or {}).get("elevation")
    total = sum(areas.values()) or 1
    out = []
    for z in range(k):
        m = stats.get(z) or [None] * 5
        info = {"ndvi": m[0], "mndwi": m[1], "ndbi": m[2], "ndmi": m[3], "elev": m[4]}
        name, desc = _describe_zone(info, mean_elev)
        out.append({"id": z, "name": name, "desc": desc, "color": ZONE_COLORS[z % len(ZONE_COLORS)],
                    "area_km2": num(areas.get(z, 0), 3), "pct": num(100 * areas.get(z, 0) / total, 1),
                    "ndvi": num(info["ndvi"], 3), "elev": num(info["elev"], 0)})
    url = tile_url(cl, {"min": 0, "max": k - 1, "palette": [ZONE_COLORS[i % len(ZONE_COLORS)] for i in range(k)]})
    order = sorted(out, key=lambda z: -(z["pct"] or 0))
    return {
        "layer": {"id": "ai_zones", "name": "AI land zones (%d)" % y, "url": url,
                  "legend": {"type": "classes", "items": [{"color": z["color"], "label": "%d. %s" % (z["id"] + 1, z["name"])} for z in out]}},
        "zones": out, "year": y, "years": yrs,
        "summary": "Google's AlphaEarth AI split this area into %d distinct zones for %d. The biggest is '%s' (%.0f%%)." % (k, y, order[0]["name"], order[0]["pct"] or 0),
        "charts": [{"title": "Share of each AI zone", "kind": "doughnut", "labels": ["%d. %s" % (z["id"] + 1, z["name"]) for z in out],
                    "series": [{"name": "%", "data": [z["pct"] for z in out], "colors": ["#" + z["color"] for z in out]}]}],
    }


# ---------------------------------------------------------------------------
# 2. Find similar places
# ---------------------------------------------------------------------------

@safe
def similar(c, points, year=None, threshold=0.9):
    if not points:
        raise RuntimeError("Click at least one example spot on the map first.")
    y, _ = _emb_year(c, year)
    E = embeddings(c.region, y)
    mp = ee.Geometry.MultiPoint([[p["lon"], p["lat"]] for p in points])
    bands = E.bandNames()
    vals = ee.Dictionary(E.reduceRegion(ee.Reducer.mean(), mp, 10)).values(bands)
    arr = ee.Array(vals)
    norm = arr.multiply(arr).reduce(ee.Reducer.sum(), [0]).sqrt().get([0])
    target = ee.Image.constant(arr.divide(norm).toList())
    sim = E.multiply(target).reduce(ee.Reducer.sum()).rename("sim").clip(c.region)
    thr = float(threshold)
    sc = c.scale(10, 1.5e6)
    st = ee.Dictionary({
        "match": ee.Image.pixelArea().divide(1e6).updateMask(sim.gte(thr)).rename("a").reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e10, bestEffort=True),
        "all": ee.Image.pixelArea().divide(1e6).updateMask(sim.mask()).rename("a").reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e10, bestEffort=True),
        "hist": sim.reduceRegion(ee.Reducer.fixedHistogram(0, 1, 20), c.region, sc, maxPixels=1e10, bestEffort=True),
    }).getInfo()
    match = (st["match"] or {}).get("a") or 0
    allk = (st["all"] or {}).get("a") or 1
    hist = (st["hist"] or {}).get("sim") or []
    pal = ["0d0887", "6a00a8", "b12a90", "e16462", "fca636", "f0f921"]
    url = tile_url(sim.updateMask(sim.gte(thr - 0.15)), {"min": thr - 0.15, "max": 1.0, "palette": pal})
    return {
        "layer": {"id": "ai_similar", "name": "AI similarity search (%d)" % y, "url": url,
                  "legend": {"type": "gradient", "palette": pal, "min": round(thr - 0.15, 2), "max": 1, "unit": "similarity",
                             "labels": ["less similar", "", "identical"]}},
        "summary": "%.1f km\u00b2 (%.1f%% of the box) looks like your %d example spot%s (similarity >= %.2f)." % (
            match, 100 * match / allk, len(points), "s" if len(points) > 1 else "", thr),
        "metrics": [{"label": "Matching area", "value": round(match, 2), "unit": "km\u00b2"},
                    {"label": "Share of box", "value": round(100 * match / allk, 1), "unit": "%"}],
        "charts": [{"title": "How similar the rest of the box is", "kind": "bar",
                    "labels": ["%.2f" % (h[0]) for h in hist[8:]],
                    "series": [{"name": "pixels", "data": [h[1] for h in hist[8:]], "color": "#f0abfc"}]}] if hist else [],
        "year": y,
    }


# ---------------------------------------------------------------------------
# 3. AI change detection between two years (+ explanation of change type)
# ---------------------------------------------------------------------------

CHANGE_TYPES = [
    (1, "Vegetation loss (clearing, drought, fire)", "ef4444"),
    (2, "Vegetation gain (regrowth, new crops)", "22c55e"),
    (3, "New construction / built-up", "a855f7"),
    (4, "Water gained (flooding, new reservoir)", "3b82f6"),
    (5, "Water lost (drying)", "f59e0b"),
    (6, "Other change (land use / management)", "e5e7eb"),
]


@safe
def change(c, year_a, year_b, threshold=0.25):
    ya, yrs = _emb_year(c, year_a)
    yb, _ = _emb_year(c, year_b)
    if ya == yb:
        raise RuntimeError("Pick two different years (available: %s)." % ", ".join(map(str, yrs)))
    a = embeddings(c.region, ya)
    b = embeddings(c.region, yb)
    dot = a.multiply(b).reduce(ee.Reducer.sum())
    chg = ee.Image(1).subtract(dot).rename("change").clip(c.region)
    thr = float(threshold)
    sa = _annual_s2(c.region, ya)
    sb = _annual_s2(c.region, yb)
    dndvi = sb.select("NDVI").subtract(sa.select("NDVI"))
    # Dynamic World (deep learning) probabilities confirm buildings and water, which
    # spectral indices alone confuse with bare fields after forest clearing.
    dw = ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1").filterBounds(c.region).select(["built", "water"])
    dwa = dw.filterDate("%d-01-01" % ya, "%d-01-01" % (ya + 1)).mean()
    dwb = dw.filterDate("%d-01-01" % yb, "%d-01-01" % (yb + 1)).mean()
    dbuilt = dwb.select("built").subtract(dwa.select("built"))
    dwat = dwb.select("water").subtract(dwa.select("water"))
    changed = chg.gte(thr)
    ctype = (ee.Image(6)
             .where(dndvi.lt(-0.1), 1).where(dndvi.gt(0.1), 2)
             .where(dbuilt.gt(0.25).And(dwb.select("built").gt(0.4)), 3)
             .where(dwat.gt(0.3), 4).where(dwat.lt(-0.3), 5)
             .updateMask(changed).rename("type").clip(c.region))
    sc = c.scale(10, 1.5e6)
    pix = ee.Image.pixelArea().divide(1e6)
    st = ee.Dictionary({
        "types": pix.addBands(ctype).reduceRegion(ee.Reducer.sum().group(1, "type"), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "all": pix.updateMask(chg.mask()).rename("a").reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e10, bestEffort=True),
        "mean": chg.reduceRegion(ee.Reducer.mean(), c.region, sc, maxPixels=1e10, bestEffort=True),
    }).getInfo()
    groups = {int(g["type"]): g["sum"] for g in (st["types"] or {}).get("groups", [])}
    allk = (st["all"] or {}).get("a") or 1
    changed_km2 = sum(groups.values())
    pal = ["000000", "1d1147", "51127c", "b73779", "fc8961", "fcfdbf"]
    url_mag = tile_url(chg.updateMask(chg.gte(thr * 0.5)), {"min": thr * 0.5, "max": 0.8, "palette": pal})
    url_type = tile_url(ctype, {"min": 1, "max": 6, "palette": [t[2] for t in CHANGE_TYPES]})
    rows = [(name, color, groups.get(i, 0)) for i, name, color in CHANGE_TYPES]
    top = max(rows, key=lambda r: r[2]) if changed_km2 else None
    return {
        "layers": [
            {"id": "ai_change_type", "name": "AI change type %d\u2192%d" % (ya, yb), "url": url_type,
             "legend": {"type": "classes", "items": [{"color": t[2], "label": t[1]} for t in CHANGE_TYPES]}},
            {"id": "ai_change_mag", "name": "AI change strength %d\u2192%d" % (ya, yb), "url": url_mag,
             "legend": {"type": "gradient", "palette": pal, "min": round(thr * 0.5, 2), "max": 0.8, "unit": "change", "labels": ["small", "", "total change"]}},
        ],
        "summary": "Between %d and %d the AI flagged %.2f km\u00b2 (%.1f%%) as changed%s." % (
            ya, yb, changed_km2, 100 * changed_km2 / allk, (" - mostly '%s'" % top[0].lower()) if top and top[2] > 0 else ""),
        "metrics": [{"label": "Changed area", "value": round(changed_km2, 2), "unit": "km\u00b2"},
                    {"label": "Share of box", "value": round(100 * changed_km2 / allk, 1), "unit": "%"},
                    {"label": "Average change score", "value": num((st["mean"] or {}).get("change"), 3), "unit": ""}],
        "charts": [{"title": "What kind of change happened", "kind": "bar", "horizontal": True,
                    "labels": [r[0] for r in rows], "series": [{"name": "km\u00b2", "data": [round(r[2], 3) for r in rows], "colors": ["#" + r[1] for r in rows]}]}],
        "years": yrs,
    }


# ---------------------------------------------------------------------------
# 4. Random forest land classification (your labels or automatic)
# ---------------------------------------------------------------------------

def _feature_stack(c, use_emb):
    s2 = c.s2.select(S2_BANDS + ["NDVI", "NDWI", "MNDWI", "NDBI", "NDMI", "BSI", "NDRE"])
    e = dem()
    stack = s2.addBands(e).addBands(ee.Terrain.slope(e).rename("slope"))
    if use_emb:
        try:
            y, _ = _emb_year(c, None)
            stack = stack.addBands(embeddings(c.region, y))
        except Exception:  # noqa: BLE001
            pass
    return stack


@safe
def classify(c, points, class_list, use_emb=True, trees=120):
    if not points or len(points) < 4:
        raise RuntimeError("Add at least 2 examples for each of 2 or more classes.")
    used = sorted(set(int(p["cls"]) for p in points))
    if len(used) < 2:
        raise RuntimeError("You need examples of at least 2 different classes.")
    remap = {old: i for i, old in enumerate(used)}
    names = [class_list[i]["name"] for i in used]
    colors = [class_list[i]["color"].lstrip("#") for i in used]

    # point-level split so accuracy is honest
    rnd = random.Random(1)
    per = {}
    for i, p in enumerate(points):
        per.setdefault(remap[int(p["cls"])], []).append(i)
    test_ids = set()
    can_split = len(points) >= 16 and all(len(v) >= 4 for v in per.values())
    if can_split:
        for v in per.values():
            rnd.shuffle(v)
            test_ids.update(v[: max(1, len(v) // 4)])

    def fc(ids):
        return ee.FeatureCollection([ee.Feature(ee.Geometry.Point([points[i]["lon"], points[i]["lat"]]).buffer(15),
                                                {"class": remap[int(points[i]["cls"])]}) for i in ids])
    train_ids = [i for i in range(len(points)) if i not in test_ids]
    stack = _feature_stack(c, use_emb)
    bands = stack.bandNames()
    train = stack.sampleRegions(collection=fc(train_ids), properties=["class"], scale=10, tileScale=4, geometries=False)
    clf = ee.Classifier.smileRandomForest(numberOfTrees=int(trees), seed=3).train(train, "class", bands)
    classified = stack.classify(clf).rename("class").clip(c.region)
    sc = c.scale(10, 1.5e6)
    d = {
        "explain": clf.explain(),
        "area": ee.Image.pixelArea().divide(1e6).addBands(classified).reduceRegion(ee.Reducer.sum().group(1, "class"), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "ntrain": train.size(),
    }
    if test_ids:
        test = stack.sampleRegions(collection=fc(sorted(test_ids)), properties=["class"], scale=10, tileScale=4, geometries=False)
        em = test.classify(clf).errorMatrix("class", "classification", list(range(len(used))))
        d["acc"] = em.accuracy()
        d["kappa"] = em.kappa()
        d["matrix"] = em.array()
    d = ee.Dictionary(d).getInfo()
    return _classify_result(c, d, classified, names, colors, "Your labels", len(points), len(test_ids))


@safe
def auto_landcover(c, use_emb=True, per_class=120):
    wc = worldcover()
    sc = c.scale(10, 1e6)
    hist = wc.reduceRegion(ee.Reducer.frequencyHistogram(), c.region, sc, maxPixels=1e10, bestEffort=True).getInfo().get("Map") or {}
    tot = sum(hist.values()) or 1
    present = [k for k in WORLDCOVER if (hist.get(str(k)) or hist.get(str(float(k))) or 0) / tot > 0.003]
    if len(present) < 2:
        raise RuntimeError("Only one land cover type here, nothing to classify.")
    idx = wc.remap(present, list(range(len(present)))).rename("class")
    stack = _feature_stack(c, use_emb)
    samples = (stack.addBands(idx).stratifiedSample(numPoints=int(per_class), classBand="class", region=c.region, scale=10,
                                                     seed=11, tileScale=4, geometries=False).randomColumn("r", 5))
    train = samples.filter(ee.Filter.lt("r", 0.75))
    test = samples.filter(ee.Filter.gte("r", 0.75))
    clf = ee.Classifier.smileRandomForest(numberOfTrees=120, seed=3).train(train, "class", stack.bandNames())
    classified = stack.classify(clf).rename("class").clip(c.region)
    em = test.classify(clf).errorMatrix("class", "classification", list(range(len(present))))
    d = ee.Dictionary({
        "explain": clf.explain(), "acc": em.accuracy(), "kappa": em.kappa(), "matrix": em.array(),
        "area": ee.Image.pixelArea().divide(1e6).addBands(classified).reduceRegion(ee.Reducer.sum().group(1, "class"), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "ntrain": train.size(),
    }).getInfo()
    names = [WORLDCOVER[k][0] for k in present]
    colors = [WORLDCOVER[k][1] for k in present]
    return _classify_result(c, d, classified, names, colors, "Automatic (WorldCover samples)", None, None)


def _classify_result(c, d, classified, names, colors, mode, npoints, ntest):
    url = tile_url(classified, {"min": 0, "max": len(names) - 1, "palette": colors})
    areas = {int(g["class"]): g["sum"] for g in (d.get("area") or {}).get("groups", [])}
    total = sum(areas.values()) or 1
    ex = d.get("explain") or {}
    imp = ex.get("importance") or {}
    top = sorted(imp.items(), key=lambda kv: -kv[1])[:15]
    oob = ex.get("outOfBagErrorEstimate")
    acc = d.get("acc")
    metrics = []
    if acc is not None:
        metrics.append({"label": "Accuracy (held-out test)", "value": round(100 * acc, 1), "unit": "%",
                        "status": "good" if acc > 0.85 else "warn" if acc > 0.7 else "bad"})
        metrics.append({"label": "Kappa", "value": num(d.get("kappa"), 2), "unit": ""})
    if oob is not None:
        metrics.append({"label": "Out-of-bag accuracy", "value": round(100 * (1 - oob), 1), "unit": "%"})
    metrics.append({"label": "Training pixels", "value": d.get("ntrain"), "unit": ""})
    if npoints:
        metrics.append({"label": "Labelled points", "value": npoints, "unit": "(%d held out)" % (ntest or 0)})

    def fmt_imp(k):
        if k.startswith("A") and len(k) == 3 and k[1:].isdigit():
            return "AI embedding " + k
        return k
    charts = [{"title": "Area of each class", "kind": "doughnut", "labels": names,
               "series": [{"name": "km\u00b2", "data": [round(areas.get(i, 0), 3) for i in range(len(names))], "colors": ["#" + x for x in colors]}]}]
    if top:
        charts.append({"title": "Which inputs the AI relied on most", "kind": "bar", "horizontal": True,
                       "labels": [fmt_imp(k) for k, _ in top], "series": [{"name": "importance", "data": [round(v, 2) for _, v in top], "color": "#818cf8"}]})
    table = None
    if d.get("matrix"):
        m = d["matrix"]
        table = {"title": "Confusion matrix (rows = truth, columns = AI prediction)", "columns": [""] + names,
                 "rows": [[names[i]] + list(m[i]) for i in range(min(len(m), len(names)))]}
    return {
        "layer": {"id": "ai_classified", "name": "AI classification", "url": url,
                  "legend": {"type": "classes", "items": [{"color": colors[i], "label": names[i]} for i in range(len(names))]}},
        "summary": "Random forest (%s) mapped %d classes%s." % (mode, len(names), (" with %.0f%% accuracy on held-out samples" % (100 * acc)) if acc is not None else ""),
        "metrics": metrics, "charts": charts, "tables": [table] if table else [],
        "areas": [{"name": names[i], "color": colors[i], "km2": round(areas.get(i, 0), 3), "pct": round(100 * areas.get(i, 0) / total, 1)} for i in range(len(names))],
    }


# ---------------------------------------------------------------------------
# 5. AI biomass / carbon map (downscaling GEDI with random forest)
# ---------------------------------------------------------------------------

@safe
def biomass_ai(c):
    lat = c.center[1]
    if abs(lat) > 51.5:
        raise RuntimeError("NASA GEDI only covers latitudes 51.6\u00b0S to 51.6\u00b0N, so the AI biomass model can't be trained here.")
    gedi = gedi_biomass().rename("agbd")
    side = math.sqrt(c.area_km2)
    train_region = c.region if side >= 30 else c.region.centroid(1).buffer(20000).bounds(1)
    s2 = add_indices(s2_col(train_region, c.start, c.end).median())
    e = dem()
    pred = (s2.select(S2_BANDS + ["NDVI", "EVI", "NDMI", "NBR", "NDRE", "NDBI"])
            .addBands(e).addBands(ee.Terrain.slope(e).rename("slope")))
    try:
        y, _ = _emb_year(c, None)
        pred = pred.addBands(embeddings(train_region, y))
    except Exception:  # noqa: BLE001
        pass
    proj = gedi.projection()
    p100 = pred.reproject(ee.Projection("EPSG:4326").atScale(100))
    p1k = p100.reduceResolution(ee.Reducer.mean(), maxPixels=512).reproject(proj)
    samples = (p1k.addBands(gedi).sample(region=train_region, projection=proj, numPixels=2500, seed=5,
                                         tileScale=8, geometries=False)
               .filter(ee.Filter.notNull(["agbd", "NDVI"])).randomColumn("r", 9))
    train = samples.filter(ee.Filter.lt("r", 0.75))
    test = samples.filter(ee.Filter.gte("r", 0.75))
    rf = ee.Classifier.smileRandomForest(numberOfTrees=120, seed=4).setOutputMode("REGRESSION").train(train, "agbd", pred.bandNames())
    agb = pred.classify(rf).rename("agb").max(0).clip(c.region)
    pix_ha = ee.Image.pixelArea().divide(1e4)
    sc = c.scale(30, 1.5e6)
    d = ee.Dictionary({
        "test": test.classify(rf).reduceColumns(ee.Reducer.toList(2), ["agbd", "classification"]).get("list"),
        "mean": agb.reduceRegion(ee.Reducer.mean(), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "total": agb.multiply(pix_ha).reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e10, bestEffort=True, tileScale=4),
        "n": train.size(),
        "imp": rf.explain().get("importance"),
    }).getInfo()
    pairs = d.get("test") or []
    r2 = rmse = None
    if len(pairs) >= 5:
        obs = [p[0] for p in pairs]
        prd = [p[1] for p in pairs]
        mo = sum(obs) / len(obs)
        ss_tot = sum((o - mo) ** 2 for o in obs)
        ss_res = sum((o - p) ** 2 for o, p in zip(obs, prd))
        r2 = 1 - ss_res / ss_tot if ss_tot else None
        rmse = math.sqrt(ss_res / len(obs))
    mean = (d.get("mean") or {}).get("agb")
    total = (d.get("total") or {}).get("agb") or 0
    rr_ = (0.489 * mean ** 0.89 / mean) if mean else 0
    carbon_t = total * (1 + rr_) * C_FRAC
    pal = ["ffffe5", "d9f0a3", "addd8e", "78c679", "41ab5d", "238443", "005a32", "00331a"]
    url = tile_url(agb, {"min": 0, "max": 300, "palette": pal})
    imp = sorted((d.get("imp") or {}).items(), key=lambda kv: -kv[1])[:12]
    sample_pairs = pairs[:400]
    return {
        "layer": {"id": "ai_biomass", "name": "AI biomass map (30 m)", "url": url,
                  "legend": {"type": "gradient", "palette": pal, "min": 0, "max": 300, "unit": "t/ha"}},
        "summary": "A random forest trained on %d NASA GEDI cells predicts %s t/ha of above-ground biomass on average, about %s t of carbon in vegetation (%s t CO\u2082e)." % (
            d.get("n") or 0, "%.0f" % mean if mean else "n/a", "{:,.0f}".format(carbon_t), "{:,.0f}".format(carbon_t * CO2_PER_C)),
        "metrics": [
            {"label": "Mean biomass", "value": num(mean, 0), "unit": "t/ha", "status": "good"},
            {"label": "Carbon in vegetation", "value": "{:,.0f}".format(carbon_t), "unit": "t C"},
            {"label": "CO\u2082 equivalent", "value": "{:,.0f}".format(carbon_t * CO2_PER_C), "unit": "t CO\u2082"},
            {"label": "Model R\u00b2 (held-out)", "value": num(r2, 2), "unit": "", "status": "good" if (r2 or 0) > 0.6 else "warn"},
            {"label": "Model error (RMSE)", "value": num(rmse, 0), "unit": "t/ha"},
            {"label": "Training cells", "value": d.get("n"), "unit": "x 1 km"},
        ],
        "charts": [
            {"title": "AI prediction vs NASA GEDI (held-out cells)", "kind": "scatter",
             "series": [{"name": "cells", "points": [{"x": round(p[0], 1), "y": round(p[1], 1)} for p in sample_pairs], "color": "#4ade80"}],
             "x": "GEDI observed (t/ha)", "y": "AI predicted (t/ha)"},
            {"title": "Most important predictors", "kind": "bar", "horizontal": True,
             "labels": [("AI embedding " + k) if (k.startswith("A") and k[1:].isdigit()) else k for k, _ in imp],
             "series": [{"name": "importance", "data": [round(v, 1) for _, v in imp], "color": "#34d399"}]},
        ],
    }
