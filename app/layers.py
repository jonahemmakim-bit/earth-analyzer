"""Catalog of map layers. Each layer builds an ee.Image plus visualization and a legend."""

import math

import ee

from ee_core import (DW_CLASSES, DW_COLORS, S2_INFO, WORLDCOVER, LRU, canopy_height, dem,
                     dynamic_world, gedi_biomass, hansen, landsat_col, s1_composite,
                     soil_carbon_stock, worldcover)

# Palettes (hex without '#')
P = {
    "ndvi": ["8c510a", "bf812d", "dfc27d", "f6e8c3", "c7e9c0", "74c476", "31a354", "006d2c", "00441b"],
    "rdylgn": ["a50026", "d73027", "f46d43", "fdae61", "fee08b", "d9ef8b", "a6d96a", "66bd63", "1a9850", "006837"],
    "water": ["f7fbff", "c6dbef", "6baed6", "2171b5", "08306b"],
    "moist": ["8c510a", "d8b365", "f6e8c3", "c7eae5", "5ab4ac", "01665e"],
    "burn": ["1a9850", "91cf60", "d9ef8b", "fee08b", "fc8d59", "d73027", "67001f"],
    "built": ["1a1a1a", "4d4d4d", "878787", "f4a582", "d6604d", "b2182b", "67001f"],
    "bare": ["1b7837", "a6dba0", "f7f7f7", "dfc27d", "a6611a", "543005"],
    "chl": ["2c7bb6", "00a6ca", "00ccbc", "90eb9d", "ffff8c", "f9d057", "f29e2e", "e76818", "d7191c"],
    "turb": ["023858", "045a8d", "2b8cbe", "74a9cf", "d0d1e6", "e6c88c", "b5832f", "7f4f17"],
    "magma": ["000004", "3b0f70", "8c2981", "de4968", "fe9f6d", "fcfdbf"],
    "inferno": ["000004", "420a68", "932667", "dd513a", "fca50a", "fcffa4"],
    "viridis": ["440154", "414487", "2a788e", "22a884", "7ad151", "fde725"],
    "terrain": ["0b6623", "4f9d2d", "a3c45d", "e8d88f", "c19a6b", "8b5a2b", "f5f5f5"],
    "slope": ["ffffcc", "c2e699", "78c679", "31a354", "fd8d3c", "e31a1c", "800026"],
    "temp": ["313695", "4575b4", "74add1", "abd9e9", "ffffbf", "fee090", "fdae61", "f46d43", "d73027", "a50026"],
    "rain": ["ffffd9", "edf8b1", "c7e9b4", "7fcdbb", "41b6c4", "1d91c0", "225ea8", "0c2c84"],
    "carbon": ["ffffe5", "d9f0a3", "addd8e", "78c679", "41ab5d", "238443", "005a32", "00331a"],
    "soil": ["fff7bc", "fee391", "fec44f", "fe9929", "ec7014", "cc4c02", "8c2d04", "4a1a00"],
    "no2": ["000000", "2a0a5e", "6a1b9a", "c2185b", "f57c00", "ffd54f", "ffffe0"],
    "ch4": ["0d0887", "5302a3", "8b0aa5", "b83289", "db5c68", "f48849", "febd2a", "f0f921"],
    "co": ["002147", "1f4e79", "2e75b6", "9dc3e6", "fff2cc", "f4b183", "c55a11"],
    "so2": ["000000", "1b3a4b", "3f7c85", "a0d2c8", "f2e394", "f29f05", "c1272d"],
    "aer": ["4575b4", "91bfdb", "e0f3f8", "fee090", "fc8d59", "d73027"],
    "night": ["000000", "1a1a40", "3a3a8c", "8c6bb1", "f7c948", "fff7bc", "ffffff"],
    "pop": ["fff5eb", "fdd0a2", "fdae6b", "fd8d3c", "e6550d", "a63603", "7f2704"],
    "loss": ["ffff00", "ffcc00", "ff9900", "ff6600", "ff3300", "cc0000", "800000"],
    "sim": ["0d0887", "6a00a8", "b12a90", "e16462", "fca636", "f0f921"],
    "change": ["000000", "1d1147", "51127c", "b73779", "fc8961", "fcfdbf"],
    "occ": ["ffffff", "c6dbef", "6baed6", "2171b5", "08306b"],
    "wchange": ["d7191c", "fdae61", "ffffbf", "abd9e9", "2c7bb6"],
}

# One distinctive palette per individual Sentinel-2 band
BAND_PALETTES = {
    "B1": ["0b0c2a", "312d7a", "6a5acd", "b0a4ff", "f0ecff"],
    "B2": ["08081f", "08306b", "2171b5", "6baed6", "deebf7"],
    "B3": ["00100a", "00441b", "238b45", "74c476", "e5f5e0"],
    "B4": ["1a0000", "67000d", "cb181d", "fb6a4a", "fee0d2"],
    "B5": ["1a0a00", "7f2704", "d94801", "fd8d3c", "fee6ce"],
    "B6": ["1a0010", "6a0046", "ae017e", "f768a1", "fde0dd"],
    "B7": ["10001a", "3f007d", "6a51a3", "9e9ac8", "efedf5"],
    "B8": ["0a0a0a", "3d1f00", "a0522d", "ff7f50", "ffe4c4"],
    "B8A": ["0a0505", "4a1010", "b22222", "ff6347", "ffdab9"],
    "B9": ["00141a", "014636", "02818a", "67a9cf", "ece2f0"],
    "B11": ["0f0f00", "4d4d00", "b8a600", "f2e35b", "fffbd5"],
    "B12": ["140a00", "5e3c00", "b5651d", "e6a15c", "fbe9d7"],
}
BAND_MAX = {"B1": 0.2, "B2": 0.2, "B3": 0.25, "B4": 0.3, "B5": 0.3, "B6": 0.45, "B7": 0.5, "B8": 0.5,
            "B8A": 0.5, "B9": 0.3, "B11": 0.45, "B12": 0.4}


def grad(palette, vmin, vmax, unit="", labels=None):
    return {"type": "gradient", "palette": palette, "min": vmin, "max": vmax, "unit": unit,
            "labels": labels or []}


def classes(items):
    return {"type": "classes", "items": [{"color": c, "label": l} for c, l in items]}


def rgb(desc):
    return {"type": "rgb", "text": desc}


LAYERS = {}


def layer(lid, name, group, desc, legend, needs_s2=False):
    def deco(fn):
        LAYERS[lid] = {"id": lid, "name": name, "group": group, "desc": desc, "legend": legend,
                       "build": fn, "needs_s2": needs_s2}
        return fn
    return deco


# ---------------------------- Satellite views ----------------------------
G = "Satellite views"


@layer("true_color", "True color (what your eyes see)", G, "Natural-color Sentinel-2 image, clouds removed (10 m).",
       rgb("Red / Green / Blue bands (B4, B3, B2)"), True)
def _tc(c, p):
    return c.s2, {"bands": ["B4", "B3", "B2"], "min": 0.0, "max": 0.3, "gamma": 1.2}


@layer("false_color", "False color infrared", G, "Healthy vegetation shows bright red; cities cyan; water dark.",
       rgb("NIR / Red / Green (B8, B4, B3) - red = healthy plants"), True)
def _fc(c, p):
    return c.s2, {"bands": ["B8", "B4", "B3"], "min": 0.0, "max": 0.45, "gamma": 1.2}


@layer("agriculture", "Agriculture view", G, "Crops appear vivid green, bare fields brown/pink.",
       rgb("SWIR1 / NIR / Blue (B11, B8, B2)"), True)
def _ag(c, p):
    return c.s2, {"bands": ["B11", "B8", "B2"], "min": 0.0, "max": 0.45, "gamma": 1.1}


@layer("swir", "Shortwave infrared (moisture/fire)", G, "Sees through haze; wet areas dark, burn scars red-brown.",
       rgb("SWIR2 / Narrow NIR / Red (B12, B8A, B4)"), True)
def _sw(c, p):
    return c.s2, {"bands": ["B12", "B8A", "B4"], "min": 0.0, "max": 0.45, "gamma": 1.1}


@layer("geology", "Geology & minerals", G, "Highlights rock types, faults and mineral differences.",
       rgb("SWIR2 / SWIR1 / Blue (B12, B11, B2)"), True)
def _geo(c, p):
    return c.s2, {"bands": ["B12", "B11", "B2"], "min": 0.0, "max": 0.45, "gamma": 1.1}


@layer("urban", "Urban false color", G, "Built-up areas purple/grey, vegetation green.",
       rgb("SWIR2 / SWIR1 / Red (B12, B11, B4)"), True)
def _urb(c, p):
    return c.s2, {"bands": ["B12", "B11", "B4"], "min": 0.0, "max": 0.4, "gamma": 1.1}


@layer("bathy", "Coastal / shallow water", G, "Shows underwater features in clear shallow water.",
       rgb("Red / Green / Coastal aerosol (B4, B3, B1)"), True)
def _bat(c, p):
    return c.s2, {"bands": ["B4", "B3", "B1"], "min": 0.0, "max": 0.2, "gamma": 1.3}


@layer("radar", "Radar (sees through clouds)", G, "Sentinel-1 radar: rough surfaces/buildings bright, water black. Works day/night & under clouds.",
       rgb("VV / VH / VV-VH ratio (dB)"))
def _rad(c, p):
    img = s1_composite(c.region, c.start, c.end).clip(c.region)
    return img, {"bands": ["VV", "VH", "ratio"], "min": [-20, -26, 2], "max": [0, -8, 14]}


# ---------------------------- Vegetation ----------------------------
G = "Vegetation"


@layer("ndvi", "NDVI - vegetation health", G, "Greenness of plants. Above 0.6 = dense healthy vegetation; below 0.2 = bare, water or built.",
       grad(P["ndvi"], -0.1, 0.9, "", ["Bare/water", "Sparse", "Healthy"]), True)
def _ndvi(c, p):
    return c.s2.select("NDVI"), {"min": -0.1, "max": 0.9, "palette": P["ndvi"]}


@layer("evi", "EVI - enhanced vegetation", G, "Like NDVI but better in dense forests and less affected by haze.",
       grad(P["rdylgn"], -0.1, 0.8), True)
def _evi(c, p):
    return c.s2.select("EVI"), {"min": -0.1, "max": 0.8, "palette": P["rdylgn"]}


@layer("savi", "SAVI - soil-adjusted vegetation", G, "Vegetation index for dry areas where soil shows between plants.",
       grad(P["rdylgn"], -0.1, 0.8), True)
def _savi(c, p):
    return c.s2.select("SAVI"), {"min": -0.1, "max": 0.8, "palette": P["rdylgn"]}


@layer("ndre", "NDRE - crop stress (red edge)", G, "Sensitive to chlorophyll; spots stressed crops before they look brown.",
       grad(P["viridis"], 0.0, 0.6), True)
def _ndre(c, p):
    return c.s2.select("NDRE"), {"min": 0.0, "max": 0.6, "palette": P["viridis"]}


@layer("gci", "Chlorophyll index (GCI)", G, "Amount of chlorophyll in leaves.",
       grad(P["carbon"], 0, 8), True)
def _gci(c, p):
    return c.s2.select("GCI"), {"min": 0, "max": 8, "palette": P["carbon"]}


@layer("ndmi", "NDMI - plant & soil moisture", G, "Water content of vegetation. Low = drought stress / dry.",
       grad(P["moist"], -0.4, 0.6, "", ["Dry", "", "Wet"]), True)
def _ndmi(c, p):
    return c.s2.select("NDMI"), {"min": -0.4, "max": 0.6, "palette": P["moist"]}


@layer("dw_landcover", "AI land cover (Dynamic World)", G, "Deep-learning land cover from Google's Dynamic World model for your dates.",
       classes([(DW_COLORS[i], DW_CLASSES[i].replace("_", " ").title()) for i in range(9)]))
def _dw(c, p):
    lab = dynamic_world(c.region, c.start, c.end).select("label").mode().clip(c.region)
    return lab, {"min": 0, "max": 8, "palette": DW_COLORS}


@layer("worldcover", "Land cover map (ESA WorldCover)", G, "10 m global land cover (ESA, 2021).",
       classes([(v[1], v[0]) for v in WORLDCOVER.values()]))
def _wc(c, p):
    wc = worldcover().clip(c.region)
    vals = list(WORLDCOVER.keys())
    remap = wc.remap(vals, list(range(len(vals))))
    return remap, {"min": 0, "max": len(vals) - 1, "palette": [v[1] for v in WORLDCOVER.values()]}


@layer("npp", "Carbon uptake by plants (NPP)", G, "Net primary productivity: carbon absorbed by vegetation per year (MODIS, latest year).",
       grad(P["carbon"], 0, 12, "t C/ha/yr"))
def _npp(c, p):
    col = ee.ImageCollection("MODIS/061/MOD17A3HGF").select("Npp")
    img = col.sort("system:time_start", False).first().multiply(0.0001 * 10)
    img = img.updateMask(ee.Image(1).clip(c.region))   # clip() fails on MODIS sinusoidal grid
    return img, {"min": 0, "max": 12, "palette": P["carbon"]}


# ---------------------------- Carbon & forest ----------------------------
G = "Carbon & forest"


@layer("biomass", "Above-ground biomass (NASA GEDI)", G, "Tonnes of plant matter per hectare from NASA's GEDI space laser (1 km, 52S-52N).",
       grad(P["carbon"], 0, 300, "t/ha"))
def _bio(c, p):
    return gedi_biomass().clip(c.region), {"min": 0, "max": 300, "palette": P["carbon"]}


@layer("carbon_density", "Carbon stored in trees", G, "Above- + below-ground carbon (biomass x 0.47 + roots).",
       grad(P["carbon"], 0, 200, "t C/ha"))
def _cd(c, p):
    agb = gedi_biomass()
    bgb = agb.pow(0.89).multiply(0.489)
    return agb.add(bgb).multiply(0.47).clip(c.region), {"min": 0, "max": 200, "palette": P["carbon"]}


@layer("soil_carbon", "Soil organic carbon (0-30 cm)", G, "Carbon stored in the topsoil (OpenLandMap, 250 m).",
       grad(P["soil"], 0, 120, "t C/ha"))
def _soc(c, p):
    return soil_carbon_stock().clip(c.region), {"min": 0, "max": 120, "palette": P["soil"]}


@layer("canopy_height", "Tree canopy height", G, "Height of the forest canopy in metres (AI model from GEDI + Sentinel-2).",
       grad(P["viridis"], 0, 40, "m"))
def _ch(c, p):
    img, _ = canopy_height()
    if img is None:
        raise RuntimeError("Canopy height data unavailable")
    return img.updateMask(img.gt(0)).clip(c.region), {"min": 0, "max": 40, "palette": P["viridis"]}


@layer("tree_cover", "Tree cover in 2000", G, "Percent of each 30 m pixel covered by trees in the year 2000 (Hansen).",
       grad(["000000", "1b3a1b", "2e7d32", "66bb6a", "c8e6c9"], 0, 100, "%"))
def _tcov(c, p):
    h, _ = hansen()
    t = h.select("treecover2000")
    return t.updateMask(t.gt(0)).clip(c.region), {"min": 0, "max": 100, "palette": ["000000", "1b3a1b", "2e7d32", "66bb6a", "c8e6c9"]}


@layer("forest_loss", "Deforestation by year", G, "Forest lost 2001-present; color shows the year it was cut or burned (yellow = early, dark red = recent).",
       grad(P["loss"], 2001, 2024, "year"))
def _loss(c, p):
    h, last = hansen()
    upto = int(p.get("year") or last)
    ly = h.select("lossyear")
    img = ly.add(2000).updateMask(ly.gt(0).And(ly.add(2000).lte(upto))).clip(c.region)
    return img, {"min": 2001, "max": last, "palette": P["loss"]}


@layer("forest_gain", "Forest gain (2000-2012)", G, "Areas where new forest grew.",
       classes([("00e5ff", "Forest gain")]))
def _gain(c, p):
    h, _ = hansen()
    g = h.select("gain")
    return g.updateMask(g).clip(c.region), {"min": 0, "max": 1, "palette": ["000000", "00e5ff"]}


@layer("burned", "Burned area (since 2001)", G, "Most recent year each pixel burned (MODIS burned area, 500 m).",
       grad(P["inferno"], 2001, 2025, "year"))
def _burn(c, p):
    col = ee.ImageCollection("MODIS/061/MCD64A1").select("BurnDate").filterBounds(c.region)
    yr = col.map(lambda i: i.gt(0).selfMask().multiply(ee.Number(ee.Date(i.get("system:time_start")).get("year"))).toInt())
    img = yr.max().clip(c.region)
    return img, {"min": 2001, "max": 2025, "palette": P["inferno"]}


@layer("nbr", "NBR - burn scars", G, "Low values = recently burned or bare; high = healthy vegetation.",
       grad(list(reversed(P["burn"])), -0.5, 0.8), True)
def _nbr(c, p):
    return c.s2.select("NBR"), {"min": -0.5, "max": 0.8, "palette": list(reversed(P["burn"]))}


@layer("fires", "Active fire hotspots", G, "NASA FIRMS fire detections during your dates (brightness temperature).",
       grad(["ffff00", "ff8800", "ff0000"], 300, 400, "K"))
def _fire(c, p):
    img = ee.ImageCollection("FIRMS").filterDate(c.start, c.end).select("T21").max().clip(c.region)
    return img, {"min": 300, "max": 400, "palette": ["ffff00", "ff8800", "ff0000"]}


# ---------------------------- Water ----------------------------
G = "Water quality"


@layer("ndwi", "NDWI - open water", G, "Water bodies appear blue (values above 0).",
       grad(P["water"], -0.5, 0.5), True)
def _ndwi(c, p):
    return c.s2.select("NDWI"), {"min": -0.5, "max": 0.5, "palette": ["8c510a", "f6e8c3"] + P["water"][1:]}


@layer("mndwi", "MNDWI - water (better near cities)", G, "Modified water index using SWIR.",
       grad(P["water"], -0.5, 0.6), True)
def _mndwi(c, p):
    return c.s2.select("MNDWI"), {"min": -0.5, "max": 0.6, "palette": ["8c510a", "f6e8c3"] + P["water"][1:]}


def _water_mask(c):
    occ = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence")
    return c.s2.select("MNDWI").gt(0).Or(occ.gt(50))


@layer("chla", "Chlorophyll-a (algae / eutrophication)", G, "Estimated algae chlorophyll in water (mg/m3) from the NDCI index. Above 20 = eutrophic, bloom risk.",
       grad(P["chl"], 0, 60, "mg/m3", ["Clear", "Eutrophic", "Bloom"]), True)
def _chla(c, p):
    img = c.s2.select("CHLA").updateMask(_water_mask(c))
    return img, {"min": 0, "max": 60, "palette": P["chl"]}


@layer("tsi", "Trophic State Index (nutrient level)", G, "Carlson TSI from chlorophyll: <40 clean, 40-50 moderate, 50-70 eutrophic, >70 hypereutrophic.",
       grad(["1a9850", "91cf60", "fee08b", "fc8d59", "d73027", "7f0000"], 20, 90, "TSI", ["Oligo", "Meso", "Eutro", "Hyper"]), True)
def _tsi(c, p):
    chl = c.s2.select("CHLA").max(0.1)
    tsi = chl.log().multiply(9.81).add(30.6).updateMask(_water_mask(c))
    return tsi, {"min": 20, "max": 90, "palette": ["1a9850", "91cf60", "fee08b", "fc8d59", "d73027", "7f0000"]}


@layer("turbidity", "Turbidity (sediment)", G, "NDTI index: brown = muddy / sediment-laden water.",
       grad(P["turb"], -0.2, 0.25), True)
def _turb(c, p):
    return c.s2.select("NDTI").updateMask(_water_mask(c)), {"min": -0.2, "max": 0.25, "palette": P["turb"]}


@layer("fai", "Floating algae (scum / blooms)", G, "Floating Algae Index; bright = algae mats on the surface.",
       grad(["08306b", "2171b5", "41ab5d", "addd8e", "ffff00"], -0.02, 0.08), True)
def _fai(c, p):
    return c.s2.select("FAI").updateMask(_water_mask(c)), {"min": -0.02, "max": 0.08, "palette": ["08306b", "2171b5", "41ab5d", "addd8e", "ffff00"]}


@layer("water_occurrence", "Water history (1984-2021)", G, "How often each place was covered by water over 37 years (JRC).",
       grad(P["occ"], 0, 100, "% of time"))
def _wocc(c, p):
    o = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence")
    return o.updateMask(o.gt(0)).clip(c.region), {"min": 0, "max": 100, "palette": P["occ"]}


@layer("water_change", "Water gain / loss", G, "Change in water occurrence between 1984-99 and 2000-21. Red = drying, blue = new water.",
       grad(P["wchange"], -100, 100, "%"))
def _wch(c, p):
    o = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("change_abs")
    return o.clip(c.region), {"min": -100, "max": 100, "palette": P["wchange"]}


# ---------------------------- Land & soil ----------------------------
G = "Land, soil & cities"


@layer("ndbi", "NDBI - built-up areas", G, "Concrete, roofs, roads appear red.",
       grad(P["built"], -0.4, 0.3), True)
def _ndbi(c, p):
    return c.s2.select("NDBI"), {"min": -0.4, "max": 0.3, "palette": P["built"]}


@layer("bsi", "Bare soil index", G, "Exposed soil (brown) vs vegetated (green).",
       grad(P["bare"], -0.4, 0.4), True)
def _bsi(c, p):
    return c.s2.select("BSI"), {"min": -0.4, "max": 0.4, "palette": P["bare"]}


@layer("snow", "Snow & ice (NDSI)", G, "Snow index; values above 0.4 are usually snow or ice.",
       grad(["3b2f2f", "7f7f7f", "bfe6ff", "ffffff"], -0.2, 0.9), True)
def _snow(c, p):
    return c.s2.select("MNDWI").rename("NDSI"), {"min": -0.2, "max": 0.9, "palette": ["3b2f2f", "7f7f7f", "bfe6ff", "ffffff"]}


@layer("lst", "Land surface temperature (30 m)", G, "Ground temperature from Landsat 8/9 thermal band - finds urban heat islands.",
       grad(P["temp"], 10, 50, "C"))
def _lst(c, p):
    col = landsat_col(c.region, c.start, c.end)
    img = col.select("LST").median().clip(c.region)
    return img, {"min": 10, "max": 50, "palette": P["temp"]}


@layer("night_lights", "Night-time lights", G, "Average VIIRS night light radiance - human activity, cities, gas flares.",
       grad(P["night"], 0, 40, "nW/cm2/sr"))
def _nl(c, p):
    col = ee.ImageCollection("NOAA/VIIRS/DNB/MONTHLY_V1/VCMSLCFG").select("avg_rad")
    img = col.filterDate(c.start, c.end)
    img = ee.Image(ee.Algorithms.If(img.size().gt(0), img.mean(), col.sort("system:time_start", False).limit(12).mean()))
    return img.clip(c.region), {"min": 0, "max": 40, "palette": P["night"]}


@layer("population", "Population density", G, "People per 100 m cell (GHSL 2020).",
       grad(P["pop"], 0, 200, "people/ha"))
def _pop(c, p):
    img = (ee.ImageCollection("JRC/GHSL/P2023A/GHS_POP").filter(ee.Filter.calendarRange(2020, 2020, "year"))
           .first().select(0))
    return img.updateMask(img.gt(0.5)).clip(c.region), {"min": 0, "max": 200, "palette": P["pop"]}


@layer("elevation", "Elevation", G, "Height above sea level (Copernicus 30 m DEM).",
       grad(P["terrain"], 0, 3000, "m"))
def _elev(c, p):
    return dem().clip(c.region), {"min": float(p.get("min", 0)), "max": float(p.get("max", 3000)), "palette": P["terrain"]}


@layer("slope", "Slope steepness", G, "Terrain steepness in degrees.",
       grad(P["slope"], 0, 45, "deg"))
def _slope(c, p):
    return ee.Terrain.slope(dem()).clip(c.region), {"min": 0, "max": 45, "palette": P["slope"]}


@layer("hillshade", "3D hillshade", G, "Shaded relief to show mountains and valleys.",
       grad(["000000", "ffffff"], 0, 255))
def _hs(c, p):
    return ee.Terrain.hillshade(dem()).clip(c.region), {"min": 0, "max": 255}


@layer("flood_prone", "Flood-prone low ground", G, "Height above nearest river/drain (MERIT Hydro). Red = less than 5 m above drainage.",
       grad(["d7191c", "fdae61", "ffffbf", "abd9e9", "2c7bb6"], 0, 30, "m"))
def _hand(c, p):
    h = ee.Image("MERIT/Hydro/v1_0_1").select("hnd")
    return h.clip(c.region), {"min": 0, "max": 30, "palette": ["d7191c", "fdae61", "ffffbf", "abd9e9", "2c7bb6"]}


# ---------------------------- Atmosphere ----------------------------
G = "Air & atmosphere"


def _s5p(c, cid, band, factor):
    col = ee.ImageCollection(cid).select(band).filterBounds(c.region)
    sub = col.filterDate(c.start, c.end)
    img = ee.Image(ee.Algorithms.If(sub.size().gt(0), sub.mean(), col.filterDate("2023-01-01", "2024-01-01").mean()))
    return img.multiply(factor).clip(c.coarse_region(30))


@layer("no2", "Nitrogen dioxide (NO2)", G, "Traffic, power plants and industry pollution (Sentinel-5P).",
       grad(P["no2"], 0, 150, "umol/m2"))
def _no2(c, p):
    return _s5p(c, "COPERNICUS/S5P/OFFL/L3_NO2", "tropospheric_NO2_column_number_density", 1e6), {"min": 0, "max": 150, "palette": P["no2"]}


@layer("ch4", "Methane (CH4)", G, "Methane, a strong greenhouse gas, from wetlands, cattle, landfills, oil & gas (Sentinel-5P).",
       grad(P["ch4"], 1850, 2000, "ppb"))
def _ch4(c, p):
    return _s5p(c, "COPERNICUS/S5P/OFFL/L3_CH4", "CH4_column_volume_mixing_ratio_dry_air", 1), {"min": 1850, "max": 2000, "palette": P["ch4"]}


@layer("co", "Carbon monoxide (CO)", G, "From fires and incomplete burning of fuels (Sentinel-5P).",
       grad(P["co"], 20, 50, "mmol/m2"))
def _co(c, p):
    return _s5p(c, "COPERNICUS/S5P/OFFL/L3_CO", "CO_column_number_density", 1e3), {"min": 20, "max": 50, "palette": P["co"]}


@layer("so2", "Sulfur dioxide (SO2)", G, "From volcanoes, coal burning and smelters (Sentinel-5P).",
       grad(P["so2"], 0, 500, "umol/m2"))
def _so2(c, p):
    return _s5p(c, "COPERNICUS/S5P/OFFL/L3_SO2", "SO2_column_number_density", 1e6), {"min": 0, "max": 500, "palette": P["so2"]}


@layer("aerosol", "Aerosols / smoke / dust", G, "UV aerosol index: positive = smoke or dust in the air.",
       grad(P["aer"], -1, 2.5, "index"))
def _aer(c, p):
    return _s5p(c, "COPERNICUS/S5P/OFFL/L3_AER_AI", "absorbing_aerosol_index", 1), {"min": -1, "max": 2.5, "palette": P["aer"]}


@layer("temperature", "Air temperature (period mean)", G, "ERA5-Land 2 m air temperature averaged over your dates.",
       grad(P["temp"], -10, 35, "C"))
def _temp(c, p):
    col = ee.ImageCollection("ECMWF/ERA5_LAND/MONTHLY_AGGR").select("temperature_2m")
    sub = col.filterDate(c.start, c.end)
    img = ee.Image(ee.Algorithms.If(sub.size().gt(0), sub.mean(), col.sort("system:time_start", False).limit(12).mean()))
    return img.subtract(273.15).clip(c.coarse_region(30)), {"min": -10, "max": 35, "palette": P["temp"]}


@layer("rainfall", "Rainfall (period total)", G, "Total precipitation over your dates (ERA5-Land).",
       grad(P["rain"], 0, 1500, "mm"))
def _rain(c, p):
    col = ee.ImageCollection("ECMWF/ERA5_LAND/MONTHLY_AGGR").select("total_precipitation_sum")
    sub = col.filterDate(c.start, c.end)
    img = ee.Image(ee.Algorithms.If(sub.size().gt(0), sub.sum(), col.sort("system:time_start", False).limit(12).sum()))
    return img.multiply(1000).clip(c.coarse_region(30)), {"min": 0, "max": 1500, "palette": P["rain"]}


# ---------------------------- Individual bands ----------------------------
G = "Individual bands"
for _b in ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B8A", "B9", "B11", "B12"]:
    _name, _wl, _res, _use = S2_INFO[_b]

    def _mk(b):
        def f(c, p):
            return c.s2.select(b), {"min": 0, "max": BAND_MAX[b], "palette": BAND_PALETTES[b]}
        return f
    LAYERS["band_" + _b] = {
        "id": "band_" + _b, "name": "%s - %s (%d nm)" % (_b, _name, _wl), "group": G,
        "desc": "%s. Native resolution %d m." % (_use, _res),
        "legend": grad(BAND_PALETTES[_b], 0, BAND_MAX[_b], "reflectance"), "build": _mk(_b), "needs_s2": True,
    }


@layer("band_thermal", "Thermal infrared (Landsat B10)", G, "Heat emitted by the ground (Landsat 8/9, 100 m resampled to 30 m).",
       grad(P["inferno"], 0, 50, "C"))
def _th(c, p):
    col = landsat_col(c.region, c.start, c.end)
    return col.select("LST").median().clip(c.region), {"min": 0, "max": 50, "palette": P["inferno"]}


# ---------------------------- Tile URL generation ----------------------------
TILE_CACHE = LRU(500)


def tile_url(img, vis):
    m = img.getMapId(vis)
    return m["tile_fetcher"].url_format


def build_layer(ctx, lid, params=None):
    params = params or {}
    if lid not in LAYERS:
        raise KeyError("Unknown layer %s" % lid)
    key = (ctx.key(), lid, tuple(sorted(params.items())))
    hit = TILE_CACHE.get(key)
    if hit:
        return hit
    spec = LAYERS[lid]
    img, vis = spec["build"](ctx, params)
    url = tile_url(img, vis)
    out = {"id": lid, "url": url, "legend": spec["legend"], "name": spec["name"]}
    if lid == "forest_loss":
        _, last = hansen()
        out["legend"] = grad(P["loss"], 2001, last, "year")
    if spec.get("needs_s2"):
        out["window"] = getattr(ctx, "s2_window", None)
        out["scenes"] = ctx.s2_count
    return TILE_CACHE.put(key, out)


def build_download(ctx, lid, params=None):
    spec = LAYERS[lid]
    img, vis = spec["build"](ctx, params or {})
    bands = vis.get("bands")
    if bands:
        img = img.select(bands)
    scale = max(10, math.sqrt(ctx.area_km2 * 1e6 / 8e6))
    return img.getDownloadURL({"region": ctx.region, "scale": scale, "format": "GEO_TIFF",
                               "name": "earth_analyzer_" + lid, "filePerBand": False})


def catalog():
    out = []
    for lid, s in LAYERS.items():
        out.append({"id": lid, "name": s["name"], "group": s["group"], "desc": s["desc"], "legend": s["legend"]})
    return out
