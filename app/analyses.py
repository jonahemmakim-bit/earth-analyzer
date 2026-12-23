"""Analysis modules. Each returns a JSON-able dict the frontend renders generically:
{summary, metrics:[{label,value,unit,hint,status}], charts:[...], tables:[...], insights:[...], sources:[...]}
"""

import math
from datetime import date

import ee

from ee_core import (DW_CLASSES, DW_COLORS, INDEX_INFO, S2_BANDS, S2_INFO, WORLDCOVER, canopy_height,
                     dem, dynamic_world, frac_year, gedi_biomass, hansen, landsat_col, month_starts,
                     num, ols, population_collection, built_collection, rr, safe, sen_slope, series,
                     shift_date, soil_carbon_stock, worldcover)

C_FRAC = 0.47          # IPCC carbon fraction of dry biomass
CO2_PER_C = 44.0 / 12.0
CAR_T_CO2_YR = 4.6     # EPA: typical passenger car per year

THIS_YEAR = date.today().year


def sen_line(xs, ys, slope, nd=2):
    """Theil-Sen fitted line: intercept = median(y - slope*x)."""
    r = sorted(y - slope * x for x, y in zip(xs, ys) if y is not None)
    if not r:
        return None
    m = len(r) // 2
    b = r[m] if len(r) % 2 else (r[m - 1] + r[m]) / 2
    return [round(b + slope * x, nd) for x in xs]


def M(label, value, unit="", hint="", status="info", big=False):
    return {"label": label, "value": value, "unit": unit, "hint": hint, "status": status, "big": big}


def fmt(x, nd=1):
    if x is None:
        return "n/a"
    ax = abs(x)
    if ax >= 1e9:
        return "%.*f B" % (nd, x / 1e9)
    if ax >= 1e6:
        return "%.*f M" % (nd, x / 1e6)
    if ax >= 1e4:
        return "{:,.0f}".format(x)
    if ax >= 100:
        return "{:,.0f}".format(x)
    return ("%." + str(nd) + "f") % x


def root_ratio(agb):
    """Mokany et al. 2006 below-ground biomass from above-ground (Mg/ha)."""
    if not agb or agb <= 0:
        return 0.0
    return 0.489 * agb ** 0.89 / agb


def ndvi_verdict(v):
    if v is None:
        return "unknown", "info"
    if v < 0.1:
        return "bare ground, water, snow or built-up", "bad"
    if v < 0.25:
        return "sparse / stressed vegetation", "warn"
    if v < 0.45:
        return "moderate vegetation", "info"
    if v < 0.65:
        return "healthy vegetation", "good"
    return "very dense, vigorous vegetation", "good"


def trend_line(xs, slope, intercept):
    return [None if x is None else round(slope * x + intercept, 4) for x in xs]


# ===========================================================================
# OVERVIEW
# ===========================================================================

@safe
def overview(c):
    s2 = c.s2
    wc = worldcover()
    sc = c.scale(10, 1.5e6)
    elev = dem()
    d = ee.Dictionary({
        "idx": rr(s2.select(["NDVI", "NDMI", "MNDWI", "NDBI", "EVI"]), c.region, sc),
        "wc": rr(wc, c.region, c.scale(10, 1e6), ee.Reducer.frequencyHistogram()),
        "elev": rr(elev, c.region, c.scale(30, 1e6), ee.Reducer.mean().combine(ee.Reducer.minMax(), sharedInputs=True)),
    }).getInfo()
    idx = d["idx"] or {}
    hist = (d["wc"] or {}).get("Map") or {}
    total = sum(hist.values()) or 1
    cover = []
    for k, (name, color) in WORLDCOVER.items():
        v = hist.get(str(k)) or hist.get(str(float(k))) or 0
        if v:
            cover.append((name, color, 100.0 * v / total))
    cover.sort(key=lambda x: -x[2])
    e = d["elev"] or {}
    ndvi = idx.get("NDVI")
    verdict, status = ndvi_verdict(ndvi)
    pct = {n: p for n, _, p in cover}
    metrics = [
        M("Area analysed", fmt(c.area_km2, 1), "km\u00b2", "%.0f hectares" % c.area_ha),
        M("Vegetation health (NDVI)", fmt(ndvi, 2), "", verdict, status, True),
        M("Satellite scenes used", c.s2_count, "images", "Sentinel-2, %s to %s, clouds removed" % c.s2_window),
        M("Dominant land cover", cover[0][0] if cover else "n/a", "", "%.0f%% of the area" % cover[0][2] if cover else ""),
        M("Tree cover", fmt(pct.get("Trees", 0) + pct.get("Mangroves", 0), 0), "%", "ESA WorldCover 10 m", "good" if pct.get("Trees", 0) > 30 else "info"),
        M("Water", fmt(pct.get("Water", 0), 1), "%", ""),
        M("Built-up", fmt(pct.get("Built-up", 0), 1), "%", "", "warn" if pct.get("Built-up", 0) > 30 else "info"),
        M("Cropland", fmt(pct.get("Cropland", 0), 1), "%", ""),
        M("Elevation", "%s - %s" % (fmt(e.get("elevation_min"), 0), fmt(e.get("elevation_max"), 0)), "m", "mean %s m" % fmt(e.get("elevation_mean"), 0)),
        M("Moisture (NDMI)", fmt(idx.get("NDMI"), 2), "", "below 0 = dry vegetation/soil", "warn" if (idx.get("NDMI") or 0) < 0 else "good"),
    ]
    insights = []
    if cover:
        insights.append("This %s km\u00b2 area is mostly %s (%.0f%%)%s." % (
            fmt(c.area_km2, 1), cover[0][0].lower(), cover[0][2],
            (", followed by %s (%.0f%%)" % (cover[1][0].lower(), cover[1][2])) if len(cover) > 1 else ""))
    if ndvi is not None:
        insights.append("Average NDVI is %.2f, which indicates %s." % (ndvi, verdict))
    if pct.get("Water", 0) > 2:
        insights.append("Water covers %.1f%% of the box; check the Water tab for algae and eutrophication." % pct["Water"])
    if pct.get("Trees", 0) > 10:
        insights.append("There is significant tree cover; the Forest and Carbon tabs show deforestation history and carbon stocks.")
    if pct.get("Built-up", 0) > 10:
        insights.append("Urban land is present; the People tab tracks population growth and night lights.")
    return {
        "summary": insights[0] if insights else "",
        "metrics": metrics,
        "charts": [{
            "title": "Land cover breakdown", "kind": "doughnut",
            "labels": [x[0] for x in cover], "series": [{"name": "%", "data": [round(x[2], 1) for x in cover],
                                                          "colors": ["#" + x[1] for x in cover]}],
        }],
        "insights": insights,
        "sources": ["Sentinel-2 SR + Cloud Score+", "ESA WorldCover 2021", "Copernicus DEM GLO-30"],
    }


# ===========================================================================
# VEGETATION
# ===========================================================================

@safe
def vegetation(c):
    s2 = c.s2
    sc = c.scale(10, 1.5e6)
    ndvi = s2.select("NDVI")
    cls = (ee.Image(0).where(ndvi.gte(0.1), 1).where(ndvi.gte(0.25), 2).where(ndvi.gte(0.45), 3)
           .where(ndvi.gte(0.65), 4).updateMask(ndvi.mask()).rename("c"))
    dw = dynamic_world(c.region, c.start, c.end).select(DW_CLASSES).mean()
    d = ee.Dictionary({
        "idx": rr(s2.select(["NDVI", "EVI", "SAVI", "NDRE", "GCI", "NDMI"]), c.region, sc),
        "cls": rr(cls, c.region, sc, ee.Reducer.frequencyHistogram()),
        "dw": rr(dw, c.region, c.scale(10, 1e6)),
    }).getInfo()

    # Long-term MODIS NDVI (250 m, 16-day) 2000 -> now
    mod = ee.ImageCollection("MODIS/061/MOD13Q1").filterBounds(c.region).select("NDVI")
    msc = c.scale(250, 2e5)
    reg = c.region if c.area_km2 > 0.25 else c.region.centroid(1).buffer(300)
    feats = mod.map(lambda i: ee.Feature(None, {
        "t": i.date().format("YYYY-MM-dd"),
        "v": i.multiply(0.0001).reduceRegion(ee.Reducer.mean(), reg, msc, maxPixels=1e9, bestEffort=True).get("NDVI")}))
    ts = [f["properties"] for f in ee.FeatureCollection(feats).getInfo()["features"]]
    ts = [t for t in ts if t.get("v") is not None]
    ts.sort(key=lambda t: t["t"])

    years = {}
    months = {m: [] for m in range(1, 13)}
    for t in ts:
        y = int(t["t"][:4])
        years.setdefault(y, []).append(t["v"])
        months[int(t["t"][5:7])].append((y, t["v"]))
    yr = sorted(y for y in years if len(years[y]) >= 15 and y < THIS_YEAR)
    ymean = [sum(years[y]) / len(years[y]) for y in yr]
    slope, p, _ = sen_slope(yr, ymean)

    # anomaly of the selected period vs 2001-2015 baseline for the same months
    sm, em = int(c.start[5:7]), int(c.end[5:7])
    span_days = (date.fromisoformat(c.end) - date.fromisoformat(c.start)).days
    if span_days >= 360:
        mset = set(range(1, 13))
    elif sm <= em:
        mset = set(range(sm, em + 1))
    else:
        mset = set(list(range(sm, 13)) + list(range(1, em + 1)))
    cur = [t["v"] for t in ts if c.start <= t["t"] <= c.end]
    base = [t["v"] for t in ts if 2001 <= int(t["t"][:4]) <= 2015 and int(t["t"][5:7]) in mset]
    anomaly = None
    if cur and base:
        anomaly = (sum(cur) / len(cur)) - (sum(base) / len(base))

    clim = [round(sum(v for _, v in months[m]) / len(months[m]), 3) if months[m] else None for m in range(1, 13)]
    last_full = max(years) if years else None
    last_year_curve = [None] * 12
    if last_full:
        for m in range(1, 13):
            vals = [v for y, v in months[m] if y == last_full]
            last_year_curve[m - 1] = round(sum(vals) / len(vals), 3) if vals else None

    idx = d["idx"] or {}
    ch = (d["cls"] or {}).get("c") or {}
    tot = sum(ch.values()) or 1
    cls_names = ["Bare / water (<0.1)", "Sparse (0.1-0.25)", "Moderate (0.25-0.45)", "Healthy (0.45-0.65)", "Very dense (>0.65)"]
    cls_pct = [round(100.0 * (ch.get(str(i)) or ch.get("%d.0" % i) or 0) / tot, 1) for i in range(5)]
    dwv = d["dw"] or {}

    v, status = ndvi_verdict(idx.get("NDVI"))
    metrics = [
        M("NDVI (greenness)", fmt(idx.get("NDVI"), 2), "", v, status, True),
        M("EVI", fmt(idx.get("EVI"), 2), "", "enhanced vegetation index"),
        M("SAVI", fmt(idx.get("SAVI"), 2), "", "soil-adjusted"),
        M("NDRE (crop stress)", fmt(idx.get("NDRE"), 2), "", "low values (<0.2) can mean nitrogen/water stress", "warn" if (idx.get("NDRE") or 1) < 0.2 else "info"),
        M("Chlorophyll (GCI)", fmt(idx.get("GCI"), 2), "", ""),
        M("Moisture (NDMI)", fmt(idx.get("NDMI"), 2), "", "negative = water-stressed", "warn" if (idx.get("NDMI") or 0) < 0 else "good"),
    ]
    if slope is not None:
        per_dec = slope * 10
        metrics.append(M("Greening trend since %d" % yr[0], ("+" if per_dec >= 0 else "") + fmt(per_dec, 3), "NDVI/decade",
                         "statistically significant" if p is not None and p < 0.05 else "not statistically significant",
                         "good" if per_dec > 0.01 else ("bad" if per_dec < -0.01 else "info")))
    if anomaly is not None:
        metrics.append(M("Anomaly vs 2001-2015", ("+" if anomaly >= 0 else "") + fmt(anomaly, 3), "NDVI",
                         "greener than normal" if anomaly > 0.02 else ("browner than normal - possible drought or clearing" if anomaly < -0.02 else "close to normal"),
                         "good" if anomaly > 0.02 else ("bad" if anomaly < -0.02 else "info")))

    insights = ["Vegetation here is %s (NDVI %.2f)." % (v, idx.get("NDVI") or 0)]
    if slope is not None:
        insights.append("Since %d the area has been %s at about %+.3f NDVI per decade%s." % (
            yr[0], "greening" if slope > 0 else "browning", slope * 10,
            " (significant, Mann-Kendall p=%.3f)" % p if p is not None and p < 0.05 else " (not a significant trend)"))
    if clim and any(clim):
        peak = max(range(12), key=lambda i: clim[i] or -1)
        low = min(range(12), key=lambda i: clim[i] if clim[i] is not None else 9)
        mn = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        insights.append("Vegetation typically peaks in %s and is lowest in %s." % (mn[peak], mn[low]))
    if anomaly is not None and abs(anomaly) > 0.02:
        insights.append("Your selected period is %.3f NDVI %s than the 2001-2015 average for the same months." % (abs(anomaly), "higher" if anomaly > 0 else "lower"))

    charts = [
        {"title": "Vegetation greenness over time (MODIS NDVI, 16-day)", "kind": "line", "time": True,
         "labels": [t["t"] for t in ts],
         "series": [{"name": "NDVI", "data": [round(t["v"], 3) for t in ts], "color": "#4ade80", "thin": True}],
         "y": "NDVI"},
        {"title": "Yearly average greenness + trend", "kind": "bar", "labels": [str(y) for y in yr],
         "series": [{"name": "Yearly mean NDVI", "data": [round(x, 3) for x in ymean], "color": "#22c55e"}] +
                   ([{"name": "Sen's slope trend", "type": "line", "data": sen_line(yr, ymean, slope, 3), "color": "#f59e0b", "dash": True}] if slope is not None else []),
         "y": "NDVI", "yMinAuto": True},
        {"title": "Seasonal cycle", "kind": "line", "labels": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
         "series": [{"name": "Long-term average", "data": clim, "color": "#94a3b8"},
                    {"name": str(last_full) + (" (to date)" if last_full == THIS_YEAR else ""), "data": last_year_curve, "color": "#22c55e"}], "y": "NDVI"},
        {"title": "Vegetation health classes (share of area)", "kind": "bar", "horizontal": True, "labels": cls_names,
         "series": [{"name": "% of area", "data": cls_pct, "colors": ["#a16207", "#eab308", "#a3e635", "#22c55e", "#14532d"]}], "y": "%"},
    ]
    if dwv:
        charts.append({"title": "AI land-cover probabilities (Dynamic World deep learning)", "kind": "bar", "horizontal": True,
                       "labels": [k.replace("_", " ").title() for k in DW_CLASSES],
                       "series": [{"name": "Probability %", "data": [round(100 * (dwv.get(k) or 0), 1) for k in DW_CLASSES],
                                   "colors": ["#" + x for x in DW_COLORS]}], "y": "%"})
    return {"summary": insights[0], "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["Sentinel-2 SR (10 m)", "MODIS MOD13Q1 NDVI 2000-present (250 m)", "Google Dynamic World V1"]}


# ===========================================================================
# FOREST + DEFORESTATION (shared by carbon)
# ===========================================================================

def _forest_core(c, threshold=30):
    key = ("forest", c.key(), threshold)
    from ee_core import RESULT_CACHE
    hit = RESULT_CACHE.get(key)
    if hit:
        return hit
    h, last = hansen()
    tc = h.select("treecover2000")
    forest = tc.gte(threshold)
    ly = h.select("lossyear")
    area_ha = ee.Image.pixelArea().divide(1e4)
    sc = c.scale(30, 3e6)
    gedi = gedi_biomass()
    intact = forest.And(ly.eq(0))
    d = ee.Dictionary({
        "forest2000": rr(area_ha.updateMask(forest).rename("a"), c.region, sc, ee.Reducer.sum()),
        "loss": rr(area_ha.addBands(ly).updateMask(forest.And(ly.gt(0))), c.region, sc, ee.Reducer.sum().group(1, "year")),
        "gain": rr(area_ha.updateMask(h.select("gain")).rename("a"), c.region, sc, ee.Reducer.sum()),
        "agb": rr(gedi.updateMask(intact).rename("agb"), c.region, max(sc, 100)),
        "agb_all": rr(gedi.rename("agb"), c.region, c.scale(100, 1e6)),
    }).getInfo()
    out = {"d": d, "last": last, "threshold": threshold}
    return RESULT_CACHE.put(key, out)


def _fire_series(c):
    from ee_core import RESULT_CACHE
    key = ("fire", c.key())
    hit = RESULT_CACHE.get(key)
    if hit is not None:
        return hit
    col = ee.ImageCollection("MODIS/061/MCD64A1").select("BurnDate").filterBounds(c.region)
    sc = c.scale(500, 5e5)

    def f(y):
        y = ee.Number(y)
        img = col.filter(ee.Filter.calendarRange(y, y, "year")).map(lambda i: i.gt(0)).max()
        a = ee.Image.pixelArea().divide(1e4).updateMask(img.unmask(0).gt(0)).rename("a")
        return {"year": y, "ha": a.reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e9, bestEffort=True).get("a")}
    out = series(list(range(2001, THIS_YEAR)), f, chunk=12)
    return RESULT_CACHE.put(key, out)


def _biomass_density(c, d):
    agb = (d.get("agb") or {}).get("agb")
    src = "NASA GEDI L4B (intact forest in your box)"
    if agb is None:
        agb = (d.get("agb_all") or {}).get("agb")
    if agb is None or agb <= 0:
        lat = abs(c.center[1])
        agb = 200.0 if lat < 23.5 else (120.0 if lat < 50 else 60.0)
        src = "IPCC default for this climate zone (GEDI has no data here)"
    return agb, src


@safe
def forest(c):
    core = _forest_core(c)
    d, last = core["d"], core["last"]
    f2000 = (d["forest2000"] or {}).get("a") or 0
    groups = (d["loss"] or {}).get("groups") or []
    loss_by_year = {int(g["year"]) + 2000: g["sum"] for g in groups}
    yrs = list(range(2001, last + 1))
    loss = [loss_by_year.get(y, 0.0) for y in yrs]
    total = sum(loss)
    gain = (d["gain"] or {}).get("a") or 0
    agb, agb_src = _biomass_density(c, d)
    co2_per_ha = agb * (1 + root_ratio(agb)) * C_FRAC * CO2_PER_C
    co2 = [l * co2_per_ha for l in loss]
    cum = []
    run = 0
    for l in loss:
        run += l
        cum.append(round(100.0 * run / f2000, 2) if f2000 else 0)

    fire = _fire_series(c)
    fire_years = [int(x["year"]) for x in fire]
    fire_ha = [x.get("ha") or 0 for x in fire]

    # projection of cumulative loss to 2035 from the last 10 years trend
    recent_y = yrs[-10:]
    recent_l = loss[-10:]
    b, a = ols(recent_y, recent_l)
    proj_years = list(range(last + 1, 2036))
    proj_cum = []
    run2 = total
    for y in proj_years:
        val = max(0.0, (b * y + a) if b is not None else (sum(recent_l) / max(1, len(recent_l))))
        run2 += val
        proj_cum.append(round(100.0 * run2 / f2000, 2) if f2000 else 0)

    last5 = sum(loss[-5:]) / 5 if len(loss) >= 5 else None
    prev5 = sum(loss[-10:-5]) / 5 if len(loss) >= 10 else None
    accel = None
    if last5 is not None and prev5:
        accel = 100.0 * (last5 - prev5) / prev5
    worst = max(range(len(loss)), key=lambda i: loss[i]) if loss and total > 0 else None

    metrics = [
        M("Forest in 2000", fmt(f2000, 0), "ha", ">= %d%% tree cover" % core["threshold"], "info"),
        M("Forest lost %d-%d" % (2001, last), fmt(total, 0), "ha",
          "%.1f%% of the 2000 forest" % (100 * total / f2000) if f2000 else "", "bad" if f2000 and total / f2000 > 0.05 else "warn" if total > 0 else "good", True),
        M("CO\u2082 released by deforestation", fmt(sum(co2) / 1e3, 1) if sum(co2) < 1e9 else fmt(sum(co2) / 1e6, 1), "kt CO\u2082" if sum(co2) < 1e9 else "Mt CO\u2082",
          "estimate: %s t biomass/ha" % fmt(agb, 0), "bad" if sum(co2) > 0 else "good"),
        M("Forest gain 2000-2012", fmt(gain, 0), "ha", "", "good" if gain > 0 else "info"),
    ]
    if worst is not None:
        metrics.append(M("Worst year", str(yrs[worst]), "", "%s ha lost" % fmt(loss[worst], 0), "bad"))
    if accel is not None:
        metrics.append(M("Deforestation trend", ("+" if accel >= 0 else "") + fmt(accel, 0), "%",
                         "last 5 yrs vs previous 5 yrs", "bad" if accel > 10 else ("good" if accel < -10 else "info")))
    if sum(fire_ha):
        metrics.append(M("Area burned since 2001", fmt(sum(fire_ha), 0), "ha", "MODIS (can count the same place twice)", "warn"))

    insights = []
    if f2000 <= 0:
        insights.append("There was essentially no forest (>= 30% tree cover) in this area in 2000.")
    else:
        insights.append("Between 2001 and %d, %s ha of forest were lost (%.1f%% of the year-2000 forest), releasing an estimated %s t CO\u2082." % (
            last, fmt(total, 0), 100 * total / f2000, fmt(sum(co2), 0)))
        if worst is not None:
            insights.append("The worst year was %d with %s ha cleared." % (yrs[worst], fmt(loss[worst], 0)))
        if accel is not None:
            insights.append("Deforestation in the last 5 years is %s%.0f%% compared with the 5 years before." % ("up " if accel > 0 else "down ", abs(accel)))
        if proj_cum and b is not None:
            insights.append("If the recent trend continues, about %.1f%% of the 2000 forest would be gone by 2035 (simple linear projection)." % proj_cum[-1])
    insights.append("Biomass used for CO\u2082: %s." % agb_src)

    charts = [
        {"title": "Deforestation per year and CO\u2082 released", "kind": "bar", "labels": [str(y) for y in yrs],
         "series": [{"name": "Forest lost (ha)", "data": [round(x, 1) for x in loss], "color": "#ef4444"},
                    {"name": "CO\u2082 released (t)", "type": "line", "axis": "y2", "data": [round(x) for x in co2], "color": "#f59e0b"}],
         "y": "ha", "y2": "t CO\u2082"},
        {"title": "Cumulative forest loss (%) with projection to 2035", "kind": "line",
         "labels": [str(y) for y in yrs + proj_years],
         "series": [{"name": "Observed", "data": cum + [None] * len(proj_years), "color": "#ef4444", "fill": True},
                    {"name": "Trend projection", "data": [None] * (len(yrs) - 1) + [cum[-1] if cum else 0] + proj_cum, "color": "#f97316", "dash": True}],
         "y": "% of 2000 forest"},
    ]
    if sum(fire_ha):
        charts.append({"title": "Burned area per year (MODIS)", "kind": "bar", "labels": [str(y) for y in fire_years],
                       "series": [{"name": "Burned (ha)", "data": [round(x, 1) for x in fire_ha], "color": "#fb923c"}], "y": "ha"})
    return {"summary": insights[0], "metrics": metrics, "charts": charts, "insights": insights,
            "timeline": {"layer": "forest_loss", "from": 2001, "to": last},
            "sources": ["Hansen/UMD Global Forest Change (30 m)", "NASA GEDI L4B biomass", "MODIS MCD64A1 burned area",
                        "IPCC carbon fraction 0.47; Mokany 2006 root:shoot"]}


# ===========================================================================
# CARBON
# ===========================================================================

@safe
def carbon(c):
    gedi = gedi_biomass()
    soc = soil_carbon_stock()
    ch_img, ch_src = canopy_height()
    pix_ha = ee.Image.pixelArea().divide(1e4)
    sc100 = c.scale(100, 1e6)
    sc250 = c.scale(250, 1e6)
    npp_col = ee.ImageCollection("MODIS/061/MOD17A3HGF").select("Npp").filterBounds(c.region)
    dd = {
        "agb_mean": rr(gedi.rename("v"), c.region, sc100),
        "agb_total": rr(gedi.multiply(pix_ha).rename("v"), c.region, sc100, ee.Reducer.sum()),
        "soc_mean": rr(soc.rename("v"), c.region, sc250),
        "soc_total": rr(soc.multiply(pix_ha).rename("v"), c.region, sc250, ee.Reducer.sum()),
        "tc": rr(hansen()[0].select("treecover2000").rename("v"), c.region, c.scale(30, 1e6)),
    }
    if ch_img is not None:
        dd["height"] = rr(ch_img.updateMask(ch_img.gt(0)).rename("v"), c.region, c.scale(10, 1e6))
    d = ee.Dictionary(dd).getInfo()

    nsc = c.scale(500, 3e5)

    def npp_f(img):
        v = ee.Image(img).multiply(0.0001 * 10).rename("v")   # t C / ha / yr
        return ee.Feature(None, {"year": ee.Image(img).date().get("year"),
                                 "mean": v.reduceRegion(ee.Reducer.mean(), c.region, nsc, maxPixels=1e9, bestEffort=True).get("v"),
                                 "total": v.multiply(pix_ha).reduceRegion(ee.Reducer.sum(), c.region, nsc, maxPixels=1e9, bestEffort=True).get("v")})
    npp = [f["properties"] for f in ee.FeatureCollection(npp_col.map(npp_f)).getInfo()["features"]]
    npp = [x for x in npp if x.get("mean") is not None]
    npp.sort(key=lambda x: x["year"])

    agb_mean = (d.get("agb_mean") or {}).get("v")
    agb_total = (d.get("agb_total") or {}).get("v") or 0          # t biomass
    soc_mean = (d.get("soc_mean") or {}).get("v")
    soc_total = (d.get("soc_total") or {}).get("v") or 0          # t C
    height = (d.get("height") or {}).get("v") if "height" in d else None

    gedi_ok = agb_mean is not None
    if not gedi_ok:
        # outside GEDI coverage: IPCC default forest biomass for the climate zone x tree cover fraction
        tc = ((d.get("tc") or {}).get("v") or 0) / 100.0
        lat = abs(c.center[1])
        default = 200.0 if lat < 23.5 else (120.0 if lat < 50 else 60.0)
        agb_mean = default * tc
        agb_total = agb_mean * c.area_ha
    rr_ratio = root_ratio(agb_mean or 0)
    agc_total = agb_total * C_FRAC
    bgc_total = agb_total * rr_ratio * C_FRAC
    veg_c = agc_total + bgc_total
    eco_c = veg_c + soc_total
    co2e = eco_c * CO2_PER_C

    npp_recent = npp[-3:] if npp else []
    uptake_c = sum(x["total"] or 0 for x in npp_recent) / len(npp_recent) if npp_recent else 0
    uptake_co2 = uptake_c * CO2_PER_C

    # land-use emissions: deforestation (Hansen x biomass) + fires, avg last 5 yrs
    emis = None
    emis_series = None
    try:
        core = _forest_core(c)
        fd = core["d"]
        groups = (fd["loss"] or {}).get("groups") or []
        lby = {int(g["year"]) + 2000: g["sum"] for g in groups}
        dens, _ = _biomass_density(c, fd)
        per_ha = dens * (1 + root_ratio(dens)) * C_FRAC * CO2_PER_C
        fire = {int(x["year"]): (x.get("ha") or 0) for x in _fire_series(c)}
        # fires: combustion completeness ~0.3 of above-ground biomass (rough global average)
        fire_per_ha = (agb_mean or dens) * 0.3 * C_FRAC * CO2_PER_C
        last = core["last"]
        yrs = list(range(max(2001, last - 9), last + 1))
        emis_series = {"years": yrs,
                       "defor": [lby.get(y, 0) * per_ha for y in yrs],
                       "fire": [fire.get(y, 0) * fire_per_ha for y in yrs]}
        last5 = yrs[-5:]
        emis = sum(lby.get(y, 0) * per_ha + fire.get(y, 0) * fire_per_ha for y in last5) / len(last5)
    except Exception:  # noqa: BLE001
        pass

    net = None
    if emis is not None:
        net = uptake_co2 * 0.5 - emis   # assume ~half of NPP returns via soil respiration (NEP ~ 0.5 NPP upper bound)

    metrics = [
        M("Total ecosystem carbon", fmt(eco_c, 1), "t C", "trees + roots + topsoil (0-30 cm)", "good", True),
        M("= CO\u2082 equivalent stored", fmt(co2e, 1), "t CO\u2082", "x 3.67", "good"),
        M("Above-ground biomass", fmt(agb_mean, 0), "t/ha", "NASA GEDI space laser" if gedi_ok else "IPCC default x tree cover (outside GEDI coverage)", "info"),
        M("Carbon in vegetation", fmt(veg_c, 1), "t C", "%s t/ha incl. roots" % fmt((veg_c / c.area_ha) if c.area_ha else None, 1)),
        M("Soil organic carbon", fmt(soc_mean, 0), "t C/ha", "total %s t C" % fmt(soc_total, 1)),
        M("Plant carbon uptake (NPP)", fmt(uptake_c, 1), "t C/yr", "= %s t CO\u2082 absorbed per year" % fmt(uptake_co2, 1), "good"),
    ]
    if height is not None:
        metrics.append(M("Avg canopy height", fmt(height, 1), "m", ch_src))
    if emis is not None:
        metrics.append(M("Land-use CO\u2082 emissions", fmt(emis, 1), "t CO\u2082/yr", "deforestation + fires, avg last 5 yrs (estimate)", "bad" if emis > 0 else "good"))
        metrics.append(M("Equivalent cars", fmt(emis / CAR_T_CO2_YR, 0), "cars/yr", "emissions vs. a typical car (4.6 t CO\u2082/yr)", "warn"))
    if net is not None:
        metrics.append(M("Net carbon balance", ("+" if net >= 0 else "") + fmt(net, 1), "t CO\u2082/yr",
                         "positive = carbon SINK, negative = SOURCE (rough)", "good" if net >= 0 else "bad", True))

    insights = ["This area stores roughly %s t of carbon (%s t CO\u2082 equivalent)." % (fmt(eco_c, 1), fmt(co2e, 1))]
    if eco_c > 0:
        insights.append("%.0f%% of it is in vegetation and %.0f%% in the topsoil." % (100 * veg_c / eco_c, 100 * soc_total / eco_c))
    if npp:
        s, p, _ = sen_slope([x["year"] for x in npp], [x["mean"] for x in npp])
        if s is not None:
            insights.append("Plant productivity (NPP) is %s by %.3f t C/ha per year%s." % (
                "rising" if s > 0 else "falling", abs(s), " (significant)" if p and p < 0.05 else " (not significant)"))
    if net is not None:
        insights.append("Comparing plant uptake with land-use emissions, the area behaves like a carbon %s (about %s t CO\u2082/yr)." % (
            "sink" if net >= 0 else "source", fmt(abs(net), 1)))
    insights.append("Note: satellites cannot directly measure CO\u2082 emissions from cars or factories at this scale; emissions here are land-use estimates (deforestation and fires).")

    charts = [{"title": "Where the carbon is stored", "kind": "doughnut",
               "labels": ["Above-ground (trees/plants)", "Below-ground (roots)", "Soil 0-30 cm"],
               "series": [{"name": "t C", "data": [round(agc_total), round(bgc_total), round(soc_total)],
                           "colors": ["#16a34a", "#854d0e", "#a16207"]}]}]
    if npp:
        charts.append({"title": "Yearly plant carbon uptake (MODIS NPP)", "kind": "line", "labels": [str(x["year"]) for x in npp],
                       "series": [{"name": "t C / ha / yr", "data": [round(x["mean"], 2) for x in npp], "color": "#22c55e", "fill": True}],
                       "y": "t C/ha/yr", "yMinAuto": True})
    if emis_series:
        charts.append({"title": "Land-use CO\u2082 emissions vs plant uptake (last 10 years)", "kind": "bar",
                       "labels": [str(y) for y in emis_series["years"]], "stacked": True,
                       "series": [{"name": "Deforestation", "data": [round(x) for x in emis_series["defor"]], "color": "#ef4444"},
                                  {"name": "Fires", "data": [round(x) for x in emis_series["fire"]], "color": "#fb923c"},
                                  {"name": "Net uptake (est.)", "type": "line",
                                   "data": [round(uptake_co2 * 0.5)] * len(emis_series["years"]), "color": "#22c55e", "dash": True}],
                       "y": "t CO\u2082"})
    return {"summary": insights[0], "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["NASA GEDI L4B biomass (1 km)", "OpenLandMap soil organic carbon & bulk density", "MODIS MOD17A3HGF NPP",
                        ch_src or "", "Hansen Global Forest Change", "MODIS burned area"]}


# ===========================================================================
# WATER + EUTROPHICATION
# ===========================================================================

def tsi_class(t):
    if t is None:
        return "unknown", "info"
    if t < 40:
        return "oligotrophic (clean, low nutrients)", "good"
    if t < 50:
        return "mesotrophic (moderate nutrients)", "info"
    if t < 70:
        return "eutrophic (nutrient-rich, algae likely)", "warn"
    return "hypereutrophic (severe algae / bloom conditions)", "bad"


@safe
def water(c):
    s2 = c.s2
    gsw = ee.Image("JRC/GSW1_4/GlobalSurfaceWater")
    occ = gsw.select("occurrence")
    pix_km2 = ee.Image.pixelArea().divide(1e6)
    sc = c.scale(10, 1.5e6)
    wmask_now = s2.select("MNDWI").gt(0)
    stable = occ.gte(60)
    d = ee.Dictionary({
        "now": rr(pix_km2.updateMask(wmask_now).rename("a"), c.region, sc, ee.Reducer.sum()),
        "stable": rr(pix_km2.updateMask(stable).rename("a"), c.region, c.scale(30, 1e6), ee.Reducer.sum()),
        "wq": rr(s2.select(["CHLA", "NDCI", "NDTI", "FAI"]).updateMask(wmask_now.Or(stable)), c.region, sc,
                 ee.Reducer.mean().combine(ee.Reducer.percentile([90]), sharedInputs=True)),
        "change": rr(gsw.select("change_abs").rename("v"), c.region, c.scale(30, 1e6)),
    }).getInfo()
    area_now = (d["now"] or {}).get("a") or 0
    area_stable = (d["stable"] or {}).get("a") or 0
    wq = d["wq"] or {}

    # yearly water history 1984-2021
    yh = ee.ImageCollection("JRC/GSW1_4/YearlyHistory")
    hsc = c.scale(30, 1.5e6)

    def yf(img):
        img = ee.Image(img)
        wc = img.select("waterClass")
        g = pix_km2.addBands(wc).reduceRegion(ee.Reducer.sum().group(1, "cls"), c.region, hsc, maxPixels=1e9, bestEffort=True)
        return ee.Feature(None, {"year": img.date().get("year"), "g": g.get("groups")})
    hist = [f["properties"] for f in ee.FeatureCollection(yh.filterBounds(c.region).map(yf)).getInfo()["features"]]
    hist.sort(key=lambda x: x["year"])
    hy, perm, seas = [], [], []
    for h in hist:
        gs = {int(g["cls"]): g["sum"] for g in (h.get("g") or [])}
        hy.append(int(h["year"]))
        perm.append(round(gs.get(3, 0), 3))
        seas.append(round(gs.get(2, 0), 3))

    has_water = area_now > 0.01 or area_stable > 0.01
    charts, insights, metrics = [], [], []
    rate = None
    months_out, chl_out, tsi_out = [], [], []
    if has_water:
        # monthly chlorophyll / TSI from Sentinel-2 since 2017
        start = "2017-04-01"
        end = c.end
        mlist = month_starts(start, end)
        wsc = c.scale(20, 6e4)
        wmask = stable if area_stable > 0.01 else wmask_now
        region = c.region
        base = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(region)
                .filterDate(start, end).filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 70)))

        def mf(ds):
            s = ee.Date(ds)
            sub = base.filterDate(s, s.advance(1, "month"))

            def prep(img):
                scl = img.select("SCL")   # Sentinel-2 scene classification: drop shadow (3), clouds/cirrus/snow (8-11)
                m = scl.neq(3).And(scl.lt(8))
                return img.select(["B3", "B4", "B5", "B8", "B11"]).multiply(0.0001).updateMask(m)
            med = sub.map(prep).median()
            ndci = med.normalizedDifference(["B5", "B4"])
            mndwi = med.normalizedDifference(["B3", "B11"])
            chl = ndci.expression("14.039 + 86.115*x + 194.325*x*x", {"x": ndci}).max(0).rename("chl")
            fai = med.expression("N - (R + (S-R)*(842.0-665.0)/(1610.0-665.0))",
                                 {"N": med.select("B8"), "R": med.select("B4"), "S": med.select("B11")}).rename("fai")
            ndti = med.normalizedDifference(["B4", "B3"]).rename("ndti")
            stack = chl.addBands(fai).addBands(ndti).updateMask(wmask.And(mndwi.gt(0)))
            v = ee.Algorithms.If(sub.size().gt(0),
                                 stack.reduceRegion(ee.Reducer.mean(), region, wsc, maxPixels=1e9, bestEffort=True, tileScale=4),
                                 ee.Dictionary({}))
            return {"m": ds, "v": v}
        rows = series(mlist, mf, chunk=12, workers=3)
        for r in rows:
            v = r.get("v") or {}
            if v.get("chl") is not None:
                months_out.append(r["m"][:7])
                chl_out.append(v["chl"])
                tsi_out.append(9.81 * math.log(max(v["chl"], 0.1)) + 30.6)
        xs = [frac_year(m + "-15") for m in months_out]
        rate, p, n = sen_slope(xs, tsi_out)
        chl_rate, cp, _ = sen_slope(xs, chl_out)
        bloom_months = sum(1 for x in chl_out if x > 20)

        chl_now = wq.get("CHLA_mean")
        tsi_now = 9.81 * math.log(max(chl_now, 0.1)) + 30.6 if chl_now is not None else None
        tcls, tstat = tsi_class(tsi_now)
        metrics += [
            M("Water area now", fmt(area_now, 2), "km\u00b2", "Sentinel-2 MNDWI > 0", "info"),
            M("Permanent water (JRC)", fmt(area_stable, 2), "km\u00b2", "water >= 60% of the time since 1984"),
            M("Chlorophyll-a (algae)", fmt(chl_now, 1), "mg/m\u00b3", "90th pct: %s mg/m\u00b3" % fmt(wq.get("CHLA_p90"), 1), tstat, True),
            M("Trophic State Index", fmt(tsi_now, 0), "TSI", tcls, tstat, True),
        ]
        if rate is not None:
            metrics.append(M("Eutrophication rate", ("+" if rate >= 0 else "") + fmt(rate, 2), "TSI/yr",
                             ("worsening" if rate > 0 else "improving") + (" (significant)" if p is not None and p < 0.05 else " (not significant)"),
                             "bad" if rate > 0.3 and p is not None and p < 0.05 else ("good" if rate < -0.3 else "info"), True))
        if chl_rate is not None:
            metrics.append(M("Chlorophyll trend", ("+" if chl_rate >= 0 else "") + fmt(chl_rate, 2), "mg/m\u00b3/yr", "Sen's slope since 2017"))
        if chl_out:
            metrics.append(M("Bloom-risk months", "%d / %d" % (bloom_months, len(chl_out)), "months", "months with chlorophyll > 20 mg/m\u00b3",
                             "bad" if bloom_months > len(chl_out) * 0.3 else ("warn" if bloom_months else "good")))
        metrics.append(M("Turbidity (NDTI)", fmt(wq.get("NDTI_mean"), 3), "", "higher = muddier water", "warn" if (wq.get("NDTI_mean") or -1) > 0.05 else "info"))
        metrics.append(M("Floating algae index", fmt(wq.get("FAI_mean"), 4), "", "> 0 suggests surface scum", "bad" if (wq.get("FAI_mean") or -1) > 0 else "good"))

        insights.append("The water here is %s (TSI %s, chlorophyll-a about %s mg/m\u00b3)." % (tcls, fmt(tsi_now, 0), fmt(chl_now, 1)))
        if rate is not None:
            insights.append("Since 2017 the trophic state has been %s by %.2f TSI units per year%s." % (
                "rising" if rate > 0 else "falling", abs(rate), " - a statistically significant trend" if p is not None and p < 0.05 else " (not statistically significant)"))
        if chl_out:
            mn = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
            bym = {}
            for m, v in zip(months_out, chl_out):
                bym.setdefault(int(m[5:7]), []).append(v)
            peak = max(bym, key=lambda k: sum(bym[k]) / len(bym[k]))
            insights.append("Algae levels usually peak in %s; %d of %d observed months exceeded bloom levels." % (mn[peak - 1], bloom_months, len(chl_out)))
        if months_out:
            tl = None
            if rate is not None:
                med_x = sorted(xs)[len(xs) // 2]
                med_y = sorted(tsi_out)[len(tsi_out) // 2]
                tl = [round(med_y + rate * (x - med_x), 2) for x in xs]
            charts.append({"title": "Chlorophyll-a (algae) every month since 2017", "kind": "line", "labels": months_out,
                           "series": [{"name": "Chlorophyll-a (mg/m\u00b3)", "data": [round(x, 2) for x in chl_out], "color": "#22d3ee", "fill": True}],
                           "y": "mg/m\u00b3", "refLines": [{"y": 20, "label": "bloom risk", "color": "#ef4444"}]})
            charts.append({"title": "Trophic State Index trend (eutrophication rate)", "kind": "line", "labels": months_out,
                           "series": [{"name": "TSI", "data": [round(x, 1) for x in tsi_out], "color": "#a3e635"}] +
                                     ([{"name": "Trend (Sen's slope)", "data": tl, "color": "#f43f5e", "dash": True}] if tl else []),
                           "y": "TSI", "refLines": [{"y": 40, "label": "mesotrophic", "color": "#84cc16"},
                                                    {"y": 50, "label": "eutrophic", "color": "#f59e0b"},
                                                    {"y": 70, "label": "hypereutrophic", "color": "#ef4444"}]})
    else:
        insights.append("No significant open water was found in this box, so water-quality analysis was skipped.")
        metrics.append(M("Water area now", fmt(area_now, 3), "km\u00b2", "", "info"))

    chg = (d.get("change") or {}).get("v")
    if chg is not None:
        metrics.append(M("Long-term water change", ("+" if chg >= 0 else "") + fmt(chg, 1), "%", "1984-99 vs 2000-21 occurrence", "bad" if chg < -5 else ("good" if chg > 5 else "info")))
    if hy and (sum(perm) + sum(seas)) > 0:
        charts.append({"title": "Surface water every year since 1984 (JRC)", "kind": "bar", "stacked": True, "labels": [str(y) for y in hy],
                       "series": [{"name": "Permanent water (km\u00b2)", "data": perm, "color": "#2563eb"},
                                  {"name": "Seasonal water (km\u00b2)", "data": seas, "color": "#7dd3fc"}], "y": "km\u00b2"})
        s, p, _ = sen_slope(hy, [a + b for a, b in zip(perm, seas)])
        if s is not None:
            insights.append("Total surface water has %s by %s km\u00b2 per year since 1984%s." % (
                "grown" if s > 0 else "shrunk", fmt(abs(s), 3), " (significant)" if p and p < 0.05 else ""))
    insights.append("Chlorophyll-a is estimated from Sentinel-2's red-edge NDCI index (Mishra & Mishra 2012); it is a screening estimate, not a lab measurement.")
    return {"summary": insights[0], "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["Sentinel-2 SR (NDCI, FAI, NDTI)", "JRC Global Surface Water v1.4", "Carlson Trophic State Index"]}


# ===========================================================================
# ATMOSPHERE
# ===========================================================================

GASES = [
    ("no2", "Nitrogen dioxide (NO\u2082)", "COPERNICUS/S5P/OFFL/L3_NO2", "tropospheric_NO2_column_number_density", 1e6, "\u00b5mol/m\u00b2", "#f472b6"),
    ("ch4", "Methane (CH\u2084)", "COPERNICUS/S5P/OFFL/L3_CH4", "CH4_column_volume_mixing_ratio_dry_air", 1, "ppb", "#c084fc"),
    ("co", "Carbon monoxide (CO)", "COPERNICUS/S5P/OFFL/L3_CO", "CO_column_number_density", 1e3, "mmol/m\u00b2", "#60a5fa"),
    ("so2", "Sulfur dioxide (SO\u2082)", "COPERNICUS/S5P/OFFL/L3_SO2", "SO2_column_number_density", 1e6, "\u00b5mol/m\u00b2", "#facc15"),
    ("aer", "Aerosol index (smoke/dust)", "COPERNICUS/S5P/OFFL/L3_AER_AI", "absorbing_aerosol_index", 1, "", "#fb923c"),
]


@safe
def atmosphere(c):
    reg = c.coarse_region(25)
    sc = max(1113.0, c.scale(1113, 2e4))
    start = max(c.start, "2018-07-01")
    end = c.end if c.end > start else "2024-01-01"
    cur = {}
    for key, _, cid, band, f, _, _ in GASES:
        cur[key] = rr(ee.ImageCollection(cid).select(band).filterDate(start, end).mean().multiply(f).rename("v"), reg, sc)
    cur = ee.Dictionary(cur).getInfo()

    mlist = month_starts("2019-01-01", c.end if c.end > "2019-02-01" else today_str())

    def mf(ds):
        s = ee.Date(ds)
        out = {"m": ds}
        for key, _, cid, band, f, _, _ in GASES[:3]:
            img = ee.ImageCollection(cid).select(band).filterDate(s, s.advance(1, "month")).mean().multiply(f).rename("v")
            out[key] = img.reduceRegion(ee.Reducer.mean(), reg, sc, maxPixels=1e9, bestEffort=True).get("v")
        return out
    rows = series(mlist[:-1] if len(mlist) > 1 else mlist, mf, chunk=24)

    def v(k):
        return (cur.get(k) or {}).get("v")
    no2 = v("no2")
    metrics, insights, charts = [], [], []
    no2_level = None
    if no2 is not None:
        no2_level = ("clean background" if no2 < 30 else "moderate" if no2 < 70 else "high (urban/industrial)" if no2 < 150 else "very high (major city / heavy industry)")
        metrics.append(M("NO\u2082 pollution", fmt(no2, 1), "\u00b5mol/m\u00b2", no2_level,
                         "good" if no2 < 30 else "info" if no2 < 70 else "warn" if no2 < 150 else "bad", True))
    if v("ch4") is not None:
        metrics.append(M("Methane", fmt(v("ch4"), 0), "ppb", "global average ~1,930 ppb (2024)",
                         "warn" if v("ch4") > 1950 else "info", True))
    if v("co") is not None:
        metrics.append(M("Carbon monoxide", fmt(v("co"), 1), "mmol/m\u00b2", "fires & combustion", "warn" if v("co") > 40 else "info"))
    if v("so2") is not None:
        metrics.append(M("Sulfur dioxide", fmt(v("so2"), 0), "\u00b5mol/m\u00b2", "noisy except near big sources", "warn" if v("so2") > 300 else "info"))
    if v("aer") is not None:
        metrics.append(M("Aerosol index", fmt(v("aer"), 2), "", "positive = smoke/dust", "warn" if v("aer") > 0.5 else "info"))

    labels = [r["m"][:7] for r in rows]
    for key, name, _, _, _, unit, color in GASES[:3]:
        data = [num(r.get(key), 3) for r in rows]
        if not any(x is not None for x in data):
            continue
        xs = [frac_year(r["m"]) for r in rows]
        s, p, _ = sen_slope(xs, data)
        if s is not None:
            mean = sum(x for x in data if x is not None) / max(1, len([x for x in data if x is not None]))
            pct = 100 * s / mean if mean else 0
            metrics.append(M("%s trend" % name.split(" (")[0], ("+" if s >= 0 else "") + fmt(s, 2), unit + "/yr",
                             "%+.1f%% per year%s" % (pct, " (significant)" if p and p < 0.05 else ""),
                             "bad" if s > 0 and p and p < 0.05 else ("good" if s < 0 and p and p < 0.05 else "info")))
            insights.append("%s has been %s by %.1f%% per year since 2019%s." % (
                name, "rising" if s > 0 else "falling", abs(pct), " (statistically significant)" if p and p < 0.05 else " (not significant)"))
        charts.append({"title": "%s - monthly since 2019" % name, "kind": "line", "labels": labels,
                       "series": [{"name": name, "data": data, "color": color, "fill": True}], "y": unit, "yMinAuto": True})
    if no2_level:
        insights.insert(0, "Air pollution from NO\u2082 is %s here (%.1f \u00b5mol/m\u00b2)." % (no2_level, no2))
    insights.append("Sentinel-5P pixels are about 5x3.5 km, so small boxes are averaged over the surrounding area. CO\u2082 itself is not measured by these satellites.")
    return {"summary": insights[0] if insights else "", "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["Copernicus Sentinel-5P TROPOMI (OFFL L3)"]}


def today_str():
    return date.today().isoformat()


# ===========================================================================
# CLIMATE
# ===========================================================================

@safe
def climate(c):
    reg = c.coarse_region(25)
    sc = 11132.0 if c.area_km2 < 5e4 else c.scale(11132, 3e3)
    col = ee.ImageCollection("ECMWF/ERA5_LAND/MONTHLY_AGGR").select(["temperature_2m", "total_precipitation_sum"])
    last_full = THIS_YEAR - 1

    def yf(y):
        y = ee.Number(y)
        sub = col.filter(ee.Filter.calendarRange(y, y, "year"))
        t = sub.select("temperature_2m").mean().subtract(273.15).rename("t")
        p = sub.select("total_precipitation_sum").sum().multiply(1000).rename("p")
        d = t.addBands(p).reduceRegion(ee.Reducer.mean(), reg, sc, maxPixels=1e9, bestEffort=True)
        return {"year": y, "t": d.get("t"), "p": d.get("p"), "n": sub.size()}
    yrs = series(list(range(1981, last_full + 1)), yf, chunk=25)
    yrs = [y for y in yrs if y.get("t") is not None and y.get("n", 0) >= 12]

    def mf(m):
        m = ee.Number(m)
        sub = col.filter(ee.Filter.calendarRange(m, m, "month")).filterDate("1991-01-01", "2021-01-01")
        img = sub.select("temperature_2m").mean().subtract(273.15).rename("t").addBands(
            sub.select("total_precipitation_sum").mean().multiply(1000).rename("p"))
        d = img.reduceRegion(ee.Reducer.mean(), reg, sc, maxPixels=1e9, bestEffort=True)
        return {"m": m, "t": d.get("t"), "p": d.get("p")}
    clim = series(list(range(1, 13)), mf)
    clim.sort(key=lambda x: x["m"])

    lst = ee.ImageCollection("MODIS/061/MOD11A2").filterDate(c.start, c.end).select(["LST_Day_1km", "LST_Night_1km"]).mean().multiply(0.02).subtract(273.15)
    l = rr(lst, c.region if c.area_km2 > 2 else c.coarse_region(3), c.scale(1000, 1e5)).getInfo()

    ys = [int(y["year"]) for y in yrs]
    ts = [y["t"] for y in yrs]
    ps = [y["p"] for y in yrs]
    st, pt, _ = sen_slope(ys, ts)
    sp, pp, _ = sen_slope(ys, ps)
    base_t = [t for y, t in zip(ys, ts) if 1981 <= y <= 2010]
    recent_t = [t for y, t in zip(ys, ts) if y >= last_full - 4]
    warm = (sum(recent_t) / len(recent_t) - sum(base_t) / len(base_t)) if base_t and recent_t else None
    mean_p = sum(ps) / len(ps) if ps else None

    metrics = []
    if ts:
        metrics.append(M("Average temperature", fmt(sum(ts[-10:]) / len(ts[-10:]), 1), "\u00b0C", "last 10 years", "info", True))
    if st is not None:
        metrics.append(M("Warming rate", ("+" if st >= 0 else "") + fmt(st * 10, 2), "\u00b0C/decade",
                         "since 1981" + (" (significant)" if pt and pt < 0.05 else ""), "bad" if st * 10 > 0.2 else "info", True))
    if warm is not None:
        metrics.append(M("Warming vs 1981-2010", ("+" if warm >= 0 else "") + fmt(warm, 2), "\u00b0C", "last 5 years vs baseline", "bad" if warm > 0.5 else "info"))
    if mean_p is not None:
        metrics.append(M("Annual rainfall", fmt(mean_p, 0), "mm/yr", "1981-%d average" % last_full))
    if sp is not None and mean_p:
        metrics.append(M("Rainfall trend", "%+.1f" % (100 * sp * 10 / mean_p), "%/decade", "significant" if pp and pp < 0.05 else "not significant",
                         "warn" if sp < 0 and pp and pp < 0.05 else "info"))
    if l.get("LST_Day_1km") is not None:
        metrics.append(M("Ground temperature (day)", fmt(l["LST_Day_1km"], 1), "\u00b0C", "MODIS, your dates", "warn" if l["LST_Day_1km"] > 40 else "info"))
    if l.get("LST_Night_1km") is not None:
        metrics.append(M("Ground temperature (night)", fmt(l["LST_Night_1km"], 1), "\u00b0C", "MODIS, your dates"))

    insights = []
    if st is not None:
        insights.append("Temperatures here have risen about %.2f \u00b0C per decade since 1981%s." % (st * 10, " (statistically significant)" if pt and pt < 0.05 else ""))
    if warm is not None:
        insights.append("The last 5 years averaged %.2f \u00b0C %s than 1981-2010." % (abs(warm), "warmer" if warm > 0 else "cooler"))
    if clim:
        wet = max(clim, key=lambda x: x["p"] or 0)
        hot = max(clim, key=lambda x: x["t"] if x["t"] is not None else -99)
        mn = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        insights.append("The wettest month is usually %s and the hottest is %s." % (mn[int(wet["m"]) - 1], mn[int(hot["m"]) - 1]))

    charts = []
    if ys:
        tl = sen_line(ys, ts, st) if st is not None else None
        charts.append({"title": "Yearly average temperature since 1981", "kind": "line", "labels": [str(y) for y in ys],
                       "series": [{"name": "Temperature (\u00b0C)", "data": [round(t, 2) for t in ts], "color": "#f97316"}] +
                                 ([{"name": "Trend", "data": tl, "color": "#ef4444", "dash": True}] if tl else []),
                       "y": "\u00b0C", "yMinAuto": True, "warmingStripes": [round(t, 2) for t in ts]})
        charts.append({"title": "Yearly rainfall since 1981", "kind": "bar", "labels": [str(y) for y in ys],
                       "series": [{"name": "Rainfall (mm)", "data": [round(p) for p in ps], "color": "#3b82f6"}], "y": "mm"})
    if clim:
        charts.append({"title": "Climate chart (1991-2020 normals)", "kind": "bar",
                       "labels": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
                       "series": [{"name": "Rain (mm)", "data": [num(x["p"], 1) for x in clim], "color": "#60a5fa"},
                                  {"name": "Temperature (\u00b0C)", "type": "line", "axis": "y2", "data": [num(x["t"], 1) for x in clim], "color": "#f97316"}],
                       "y": "mm", "y2": "\u00b0C"})
    return {"summary": insights[0] if insights else "", "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["ECMWF ERA5-Land monthly (9 km)", "MODIS MOD11A2 land surface temperature"]}


# ===========================================================================
# TERRAIN
# ===========================================================================

@safe
def terrain(c):
    e = dem()
    slope = ee.Terrain.slope(e)
    aspect = ee.Terrain.aspect(e)
    sc = c.scale(30, 1.5e6)
    scls = (ee.Image(0).where(slope.gte(2), 1).where(slope.gte(5), 2).where(slope.gte(15), 3).where(slope.gte(30), 4)).rename("s")
    acls = aspect.add(22.5).mod(360).divide(45).floor().rename("a").updateMask(slope.gte(2))
    hand = ee.Image("MERIT/Hydro/v1_0_1").select("hnd")
    d = ee.Dictionary({
        "e": rr(e, c.region, sc, ee.Reducer.mean().combine(ee.Reducer.minMax(), sharedInputs=True).combine(ee.Reducer.stdDev(), sharedInputs=True)),
        "eh": rr(e, c.region, sc, ee.Reducer.histogram(25)),
        "s": rr(slope.rename("slope"), c.region, sc, ee.Reducer.mean().combine(ee.Reducer.max(), sharedInputs=True)),
        "sc": rr(scls, c.region, sc, ee.Reducer.frequencyHistogram()),
        "ac": rr(acls, c.region, sc, ee.Reducer.frequencyHistogram()),
        "hand": rr(hand.lt(5).rename("f"), c.region, c.scale(90, 1e6)),
    }).getInfo()
    ev = d["e"] or {}
    hist = (d["eh"] or {}).get("elevation") or {}
    s = d["s"] or {}
    schist = (d["sc"] or {}).get("s") or {}
    ahist = (d["ac"] or {}).get("a") or {}
    flood = (d["hand"] or {}).get("f")
    tot = sum(schist.values()) or 1
    snames = ["Flat (<2\u00b0)", "Gentle (2-5\u00b0)", "Moderate (5-15\u00b0)", "Steep (15-30\u00b0)", "Very steep (>30\u00b0)"]
    spct = [round(100 * (schist.get(str(i)) or schist.get("%d.0" % i) or 0) / tot, 1) for i in range(5)]
    atot = sum(ahist.values()) or 1
    anames = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    apct = [round(100 * (ahist.get(str(i)) or ahist.get("%d.0" % i) or 0) / atot, 1) for i in range(8)]
    relief = (ev.get("elevation_max") or 0) - (ev.get("elevation_min") or 0)
    metrics = [
        M("Mean elevation", fmt(ev.get("elevation_mean"), 0), "m", "", "info", True),
        M("Lowest / highest", "%s / %s" % (fmt(ev.get("elevation_min"), 0), fmt(ev.get("elevation_max"), 0)), "m"),
        M("Relief", fmt(relief, 0), "m", "highest minus lowest point"),
        M("Mean slope", fmt(s.get("slope_mean"), 1), "\u00b0", "max %s\u00b0" % fmt(s.get("slope_max"), 0)),
        M("Steep land (>15\u00b0)", fmt(spct[3] + spct[4], 0), "%", "erosion / landslide sensitive", "warn" if spct[3] + spct[4] > 30 else "info"),
    ]
    if flood is not None:
        metrics.append(M("Flood-prone low ground", fmt(100 * flood, 0), "%", "< 5 m above nearest drainage (MERIT Hydro)", "warn" if flood > 0.3 else "info", True))
    insights = ["Elevation ranges from %s to %s m (relief %s m), with an average slope of %s\u00b0." % (
        fmt(ev.get("elevation_min"), 0), fmt(ev.get("elevation_max"), 0), fmt(relief, 0), fmt(s.get("slope_mean"), 1))]
    if flood is not None and flood > 0.2:
        insights.append("About %.0f%% of the area sits less than 5 m above the nearest river or drain, so it may be flood-prone." % (100 * flood))
    if spct[3] + spct[4] > 20:
        insights.append("%.0f%% of the land is steeper than 15\u00b0, which limits farming and raises erosion and landslide risk." % (spct[3] + spct[4]))
    charts = []
    if hist.get("histogram"):
        bmin, bw = hist.get("bucketMin"), hist.get("bucketWidth")
        labels = ["%d" % round(bmin + i * bw) for i in range(len(hist["histogram"]))]
        tot_h = sum(hist["histogram"]) or 1
        charts.append({"title": "Elevation distribution", "kind": "bar", "labels": labels,
                       "series": [{"name": "% of area", "data": [round(100 * x / tot_h, 2) for x in hist["histogram"]], "color": "#a3a36b"}], "y": "%", "x": "metres"})
    charts.append({"title": "Slope classes", "kind": "bar", "horizontal": True, "labels": snames,
                   "series": [{"name": "% of area", "data": spct, "colors": ["#ffffcc", "#c2e699", "#78c679", "#fd8d3c", "#e31a1c"]}], "y": "%"})
    charts.append({"title": "Which way slopes face (aspect)", "kind": "polarArea", "labels": anames,
                   "series": [{"name": "%", "data": apct, "colors": ["#3b82f6", "#06b6d4", "#10b981", "#84cc16", "#eab308", "#f97316", "#ef4444", "#a855f7"]}]})
    return {"summary": insights[0], "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["Copernicus DEM GLO-30", "MERIT Hydro (height above nearest drainage)"]}


# ===========================================================================
# PEOPLE & CITIES
# ===========================================================================

@safe
def people(c):
    pid = population_collection()
    bid = built_collection()
    sc = c.scale(100, 1e6)
    pop_rows, built_rows = [], []
    if pid:
        col = ee.ImageCollection(pid).filterBounds(c.region)

        def pf(img):
            img = ee.Image(img)
            return ee.Feature(None, {"year": img.date().get("year"),
                                     "v": img.select(0).reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e10, bestEffort=True).values().get(0)})
        pop_rows = [f["properties"] for f in ee.FeatureCollection(col.map(pf)).getInfo()["features"]]
        pop_rows.sort(key=lambda x: x["year"])
    if bid:
        col = ee.ImageCollection(bid).filterBounds(c.region)

        def bf(img):
            img = ee.Image(img)
            return ee.Feature(None, {"year": img.date().get("year"),
                                     "v": img.select(0).reduceRegion(ee.Reducer.sum(), c.region, sc, maxPixels=1e10, bestEffort=True).values().get(0)})
        built_rows = [f["properties"] for f in ee.FeatureCollection(col.map(bf)).getInfo()["features"]]
        built_rows.sort(key=lambda x: x["year"])

    vi = ee.ImageCollection("NOAA/VIIRS/DNB/MONTHLY_V1/VCMSLCFG").select("avg_rad")
    nsc = c.scale(463, 3e5)

    def nf(y):
        y = ee.Number(y)
        img = vi.filter(ee.Filter.calendarRange(y, y, "year")).median()
        return {"year": y, "v": img.reduceRegion(ee.Reducer.mean(), c.region, nsc, maxPixels=1e9, bestEffort=True).get("avg_rad")}
    nl = [x for x in series(list(range(2014, THIS_YEAR)), nf) if x.get("v") is not None]

    metrics, insights, charts = [], [], []
    now_pop = None
    if pop_rows:
        cur_year = min(THIS_YEAR, 2025)
        past = [r for r in pop_rows if r["year"] <= cur_year and r.get("v") is not None]
        if past:
            now = past[-1]
            now_pop = now["v"]
            metrics.append(M("Population (%d)" % now["year"], fmt(now["v"], 0), "people", "GHSL model estimate", "info", True))
            metrics.append(M("Density", fmt(now["v"] / c.area_km2 if c.area_km2 else None, 0), "people/km\u00b2"))
            first = past[0]
            if first.get("v"):
                growth = 100 * (now["v"] - first["v"]) / first["v"]
                metrics.append(M("Growth since %d" % first["year"], "%+.0f" % growth, "%", "", "warn" if growth > 100 else "info"))
                insights.append("About %s people live here (%d), %s %.0f%% since %d." % (fmt(now["v"], 0), now["year"], "up" if growth >= 0 else "down", abs(growth), first["year"]))
        charts.append({"title": "Population 1975-2030 (GHSL; 2025-2030 are projections)", "kind": "line", "labels": [str(r["year"]) for r in pop_rows],
                       "series": [{"name": "People", "data": [round(r["v"] or 0) for r in pop_rows], "color": "#fb923c", "fill": True}], "y": "people"})
    if built_rows:
        b_now = [r for r in built_rows if r["year"] <= min(THIS_YEAR, 2025) and r.get("v") is not None]
        if b_now:
            metrics.append(M("Built-up surface (%d)" % b_now[-1]["year"], fmt((b_now[-1]["v"] or 0) / 1e6, 2), "km\u00b2", "%.1f%% of area" % (100 * (b_now[-1]["v"] or 0) / 1e6 / c.area_km2 if c.area_km2 else 0)))
            if b_now[0].get("v"):
                g = 100 * (b_now[-1]["v"] - b_now[0]["v"]) / b_now[0]["v"]
                insights.append("Built-up land has grown %.0f%% since %d (urban sprawl)." % (g, b_now[0]["year"]))
        charts.append({"title": "Built-up surface 1975-2030 (GHSL)", "kind": "bar", "labels": [str(r["year"]) for r in built_rows],
                       "series": [{"name": "Built-up (km\u00b2)", "data": [round((r["v"] or 0) / 1e6, 3) for r in built_rows], "color": "#ef4444"}], "y": "km\u00b2"})
    if nl:
        ys = [int(x["year"]) for x in nl]
        vs = [x["v"] for x in nl]
        s, p, _ = sen_slope(ys, vs)
        metrics.append(M("Night-time lights", fmt(vs[-1], 2), "nW/cm\u00b2/sr", "%d average" % ys[-1]))
        if s is not None and sum(vs):
            pct = 100 * s / (sum(vs) / len(vs))
            metrics.append(M("Night lights trend", "%+.1f" % pct, "%/yr", "economic activity / electrification" + (" (significant)" if p and p < 0.05 else "")))
            insights.append("Night-time lights are %s about %.1f%% per year since 2014, a proxy for economic activity and electrification." % ("growing" if s > 0 else "declining", abs(pct)))
        charts.append({"title": "Night-time lights (VIIRS) by year", "kind": "line", "labels": [str(y) for y in ys],
                       "series": [{"name": "Radiance", "data": [round(v, 3) for v in vs], "color": "#facc15", "fill": True}], "y": "nW/cm\u00b2/sr", "yMinAuto": True})
    if not insights:
        insights.append("Very few or no people live in this area.")
    return {"summary": insights[0], "metrics": metrics, "charts": charts, "insights": insights,
            "sources": ["JRC GHSL P2023A population & built-up", "NOAA VIIRS DNB monthly night lights"]}


# ===========================================================================
# BANDS (full spectral detail)
# ===========================================================================

@safe
def bands(c):
    s2 = c.s2
    wc = worldcover()
    sc = c.scale(10, 1.5e6)
    idx_names = list(INDEX_INFO.keys())
    red = ee.Reducer.mean().combine(ee.Reducer.stdDev(), sharedInputs=True).combine(ee.Reducer.minMax(), sharedInputs=True)
    d = ee.Dictionary({
        "b": rr(s2.select(S2_BANDS + idx_names), c.region, sc, red),
        "sig": rr(s2.select(S2_BANDS).addBands(wc.rename("cls")), c.region, c.scale(10, 1e6),
                  ee.Reducer.mean().repeat(len(S2_BANDS)).group(len(S2_BANDS), "cls")),
    }).getInfo()
    b = d["b"] or {}
    rows = []
    for k in S2_BANDS:
        name, wl, res, use = S2_INFO[k]
        rows.append([k, name, "%d nm" % wl, "%d m" % res, num(b.get(k + "_mean"), 4), num(b.get(k + "_stdDev"), 4),
                     num(b.get(k + "_min"), 4), num(b.get(k + "_max"), 4), use])
    irows = []
    for k in idx_names:
        irows.append([k, num(b.get(k + "_mean"), 3), num(b.get(k + "_stdDev"), 3), num(b.get(k + "_min"), 3), num(b.get(k + "_max"), 3), INDEX_INFO[k]])
    wls = [S2_INFO[k][1] for k in S2_BANDS]
    sig_series = [{"name": "Whole area (mean)", "data": [num(b.get(k + "_mean"), 4) for k in S2_BANDS], "color": "#ffffff", "width": 3}]
    for g in sorted((d["sig"] or {}).get("groups") or [], key=lambda g: g["cls"]):
        cls = int(g["cls"])
        if cls in WORLDCOVER:
            nm, col = WORLDCOVER[cls]
            sig_series.append({"name": nm, "data": [num(x, 4) for x in g["mean"]], "color": "#" + col})
    charts = [
        {"title": "Spectral signatures: how each land type reflects light", "kind": "line", "labels": ["%s\n%d nm" % (k, w) for k, w in zip(S2_BANDS, wls)],
         "series": sig_series, "y": "reflectance", "x": "wavelength"},
        {"title": "Average reflectance per band", "kind": "bar", "labels": S2_BANDS,
         "series": [{"name": "Mean reflectance", "data": [num(b.get(k + "_mean"), 4) for k in S2_BANDS],
                     "colors": ["#6a5acd", "#2171b5", "#238b45", "#cb181d", "#d94801", "#ae017e", "#6a51a3", "#a0522d", "#b22222", "#02818a", "#b8a600", "#b5651d"]}],
         "y": "reflectance"},
        {"title": "Spectral indices (mean)", "kind": "bar", "horizontal": True, "labels": [k for k in idx_names if k not in ("CHLA", "GCI")],
         "series": [{"name": "Mean value", "data": [num(b.get(k + "_mean"), 3) for k in idx_names if k not in ("CHLA", "GCI")], "color": "#38bdf8"}]},
    ]
    return {
        "summary": "All %d Sentinel-2 bands and %d spectral indices for your area." % (len(S2_BANDS), len(idx_names)),
        "metrics": [M("Bands analysed", len(S2_BANDS), "", "443-2190 nm"), M("Indices computed", len(idx_names), ""),
                    M("Scenes in composite", c.s2_count, "images", "median, cloud-masked")],
        "charts": charts,
        "tables": [
            {"title": "Sentinel-2 bands", "columns": ["Band", "Name", "Wavelength", "Pixel", "Mean", "Std dev", "Min", "Max", "Used for"], "rows": rows},
            {"title": "Spectral indices", "columns": ["Index", "Mean", "Std dev", "Min", "Max", "Meaning"], "rows": irows},
        ],
        "insights": ["The spectral signature chart shows the 'fingerprint' of each land type: vegetation jumps up from red (B4) to near-infrared (B8), water absorbs almost everything beyond green, and bare soil rises steadily into the SWIR."],
        "sources": ["Sentinel-2 MSI Level-2A (surface reflectance)", "ESA WorldCover (class signatures)"],
    }


# ===========================================================================
# PIXEL INSPECTOR
# ===========================================================================

@safe
def inspect(c, lon, lat):
    pt = ee.Geometry.Point([lon, lat])
    h, last = hansen()
    imgs = [c.s2.select(S2_BANDS + ["NDVI", "EVI", "NDMI", "MNDWI", "NDBI", "NBR", "CHLA"]),
            dem().rename("elevation"), ee.Terrain.slope(dem()).rename("slope"),
            worldcover().rename("landcover"), h.select(["treecover2000", "lossyear"]),
            gedi_biomass().rename("biomass"), soil_carbon_stock().rename("soil_carbon"),
            ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").rename("water_occurrence")]
    stack = ee.Image.cat(imgs)
    v = stack.reduceRegion(ee.Reducer.first(), pt, 10).getInfo()
    lc = v.get("landcover")
    v["landcover_name"] = WORLDCOVER.get(int(lc), ("Unknown",))[0] if lc is not None else None
    if v.get("lossyear"):
        v["lossyear"] = 2000 + int(v["lossyear"])
    else:
        v["lossyear"] = None
    return {"lon": lon, "lat": lat, "values": v}


MODULES = {
    "overview": overview, "vegetation": vegetation, "carbon": carbon, "forest": forest, "water": water,
    "atmosphere": atmosphere, "climate": climate, "terrain": terrain, "people": people, "bands": bands,
}
