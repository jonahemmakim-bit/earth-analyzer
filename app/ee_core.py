"""Core Earth Engine helpers: sign-in, geometry, composites, spectral indices,
dataset access with fallbacks, and small statistics utilities."""

import json
import math
import os
import random
import re
import threading
import time
import traceback
from collections import OrderedDict
from datetime import date, datetime

import ee

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".earth-analyzer")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
DEFAULT_PROJECT = "earth-analyzer"
# Public mode: the app is hosted for anyone to use. It signs in to Earth Engine with a
# service account (EE_SERVICE_ACCOUNT_KEY = the key's JSON text, or EE_SERVICE_ACCOUNT_FILE),
# hides every sign-in/settings screen, and applies the limits in server.py.
PUBLIC = os.environ.get("EARTH_ANALYZER_PUBLIC", "").strip().lower() in ("1", "true", "yes")
SCOPES = [
    "https://www.googleapis.com/auth/earthengine",
    "https://www.googleapis.com/auth/cloud-platform",
]

# --------------------------------------------------------------------------
# Config + authentication state
# --------------------------------------------------------------------------

def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


STATE = {"status": "starting", "message": "", "project": DEFAULT_PROJECT}
_lock = threading.Lock()


def current_project():
    return os.environ.get("EE_PROJECT") or load_config().get("project", DEFAULT_PROJECT)


def service_account():
    """(credentials, project_id, email) from a service-account key in the environment, or None."""
    raw = os.environ.get("EE_SERVICE_ACCOUNT_KEY", "").strip()
    path = os.environ.get("EE_SERVICE_ACCOUNT_FILE", "").strip()
    if not raw and path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    if not raw:
        return None
    info = json.loads(raw)
    if info.get("type") != "service_account" or "private_key" not in info:
        raise ValueError("EE_SERVICE_ACCOUNT_KEY is not a Google service-account JSON key.")
    return ee.ServiceAccountCredentials(info.get("client_email"), key_data=raw), info.get("project_id"), info.get("client_email")


def host_credentials():
    """Public mode on Google Cloud (Cloud Run): the robot account the host runs the app as.
    Returns (credentials, project) or None when the app is not running on Google Cloud."""
    if not PUBLIC or not (os.environ.get("K_SERVICE") or os.environ.get("EE_USE_HOST_ACCOUNT")):
        return None
    import google.auth
    creds, proj = google.auth.default(scopes=SCOPES)
    return creds, proj


def credentials_exist():
    try:
        return os.path.exists(ee.oauth.get_credentials_path())
    except Exception:
        return False


def try_init():
    project = current_project()
    STATE["project"] = project
    try:
        sa = service_account()
    except Exception as e:  # noqa: BLE001
        STATE.update(status="project_error", message="The service-account key could not be read: %s" % e, detail=str(e))
        return STATE
    host = None
    if sa is None:
        try:
            host = host_credentials()
        except Exception as e:  # noqa: BLE001
            STATE.update(status="project_error", message="Could not get the host's Google account: %s" % e, detail=str(e))
            return STATE
    robot = sa is not None or host is not None
    if not robot and not credentials_exist():
        STATE.update(status="needs_login", message="Sign in with your Google account to use Earth Engine.")
        return STATE
    STATE.pop("link", None)
    STATE.pop("detail", None)
    try:
        if sa is not None:
            creds, key_project, _email = sa
            project = os.environ.get("EE_PROJECT") or key_project or project
            STATE["project"] = project
            ee.Initialize(creds, project=project)
        elif host is not None:
            creds, host_project = host
            project = os.environ.get("EE_PROJECT") or host_project or project
            STATE["project"] = project
            ee.Initialize(creds, project=project)
        else:
            ee.Initialize(project=project)
        ee.Number(1).getInfo()
        STATE.update(status="ready", message="Connected to Google Earth Engine.")
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        low = msg.lower()
        if sa is not None and ("invalid_grant" in low or "jwt" in low or "credentials" in low or "token" in low):
            STATE.update(status="project_error", detail=msg,
                         message="Google refused the service-account key (it may have been deleted). Make a new key and publish again.")
        elif "authenticate" in low or "credentials" in low or "invalid_grant" in low or "token" in low:
            STATE.update(status="needs_login", message="Your sign-in expired. Please sign in again.")
        else:
            hint = ""
            if "not registered" in low or "register" in low:
                link = "https://console.cloud.google.com/earth-engine/configuration?project=%s" % project
                hint = ("Your sign-in worked, but Cloud project '%s' is not registered for Earth Engine yet. "
                        "Open %s , choose 'Unpaid usage' / non-commercial, fill in the short form and submit. "
                        "This page reconnects automatically within a minute after you register." % (project, link))
                STATE["link"] = link
            elif "has not been used" in low or "disabled" in low or "service_disabled" in low:
                link = "https://console.cloud.google.com/apis/library/earthengine.googleapis.com?project=%s" % project
                hint = ("The Earth Engine API is not enabled for project '%s'. Open %s and click Enable. "
                        "This page reconnects automatically within a minute." % (project, link))
                STATE["link"] = link
            elif robot and ("permission" in low or "denied" in low or "caller does not have" in low or "serviceusage" in low):
                hint = ("The service account cannot use project '%s'. In Google Cloud > IAM, give it the roles "
                        "'Earth Engine Resource Viewer' and 'Service Usage Consumer'." % project)
            elif "permission" in low or "denied" in low or "caller does not have" in low:
                hint = ("Your Google account does not have access to project '%s'. Check the project ID "
                        "or make sure you signed in with the account that owns it." % project)
            STATE.update(status="project_error", message=hint or msg, detail=msg)
    return STATE


_LOGIN = {}


def start_login(redirect_uri):
    """Create a Google OAuth URL whose redirect comes straight back to this app."""
    pkce = ee.oauth._nonce_table("code_verifier")
    _LOGIN["verifier"] = pkce["code_verifier"]
    _LOGIN["redirect"] = redirect_uri
    url = ee.oauth.get_authorization_url(pkce["code_challenge"], SCOPES, redirect_uri)
    STATE.update(status="logging_in", message="Finish signing in on the Google page, then you'll come straight back here.")
    return url


def finish_login(code):
    if not _LOGIN.get("verifier"):
        raise RuntimeError("Sign-in session expired. Please press Sign in again.")
    ee.oauth._obtain_and_write_token(code, _LOGIN["verifier"], SCOPES, _LOGIN["redirect"])
    _LOGIN.clear()
    return try_init()


def public_state():
    st = {k: v for k, v in STATE.items() if not k.startswith("_")}
    if PUBLIC:
        # Visitors never see setup details, project IDs or account names.
        st = {"status": st.get("status")}
        st["message"] = {"ready": "Connected to Google Earth Engine.",
                         "starting": "Connecting to Google Earth Engine..."}.get(
            st["status"], "The public version can't reach Google Earth Engine right now. It keeps retrying.")
        if st["status"] not in ("ready", "starting"):
            st["status"] = "unavailable"
    return st


# --------------------------------------------------------------------------
# Small caches
# --------------------------------------------------------------------------

class LRU:
    def __init__(self, size=256):
        self.size = size
        self.d = OrderedDict()
        self.lock = threading.Lock()

    def get(self, k):
        with self.lock:
            if k in self.d:
                self.d.move_to_end(k)
                return self.d[k]
        return None

    def put(self, k, v):
        with self.lock:
            self.d[k] = v
            self.d.move_to_end(k)
            while len(self.d) > self.size:
                self.d.popitem(last=False)
        return v


RESULT_CACHE = LRU(400)
_probe_cache = {}


def first_available(key, candidates):
    """Return the first asset id in `candidates` that exists (checked once)."""
    if key in _probe_cache:
        return _probe_cache[key]
    for cid, kind in candidates:
        try:
            if kind == "image":
                ee.Image(cid).bandNames().getInfo()
            else:
                ee.ImageCollection(cid).limit(1).size().getInfo()
            _probe_cache[key] = (cid, kind)
            return _probe_cache[key]
        except Exception:  # noqa: BLE001
            continue
    _probe_cache[key] = (None, None)
    return _probe_cache[key]


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------

def bbox_geom(b):
    w, s, e, n = [float(x) for x in b]
    return ee.Geometry.Rectangle([w, s, e, n], "EPSG:4326", False)


def bbox_area_km2(b):
    w, s, e, n = [math.radians(float(x)) for x in b]
    r = 6371.0088
    return abs(r * r * (e - w) * (math.sin(n) - math.sin(s)))


def today():
    return date.today().isoformat()


class Ctx:
    """Everything about one analysis request: area, dates, lazily-built composites."""

    def __init__(self, bbox, start, end):
        self.bbox = [round(float(x), 6) for x in bbox]
        self.start = start
        self.end = end
        self.region = bbox_geom(self.bbox)
        self.area_km2 = bbox_area_km2(self.bbox)
        self.area_ha = self.area_km2 * 100
        self.center = [(self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2]
        self._s2 = None
        self._s2_count = None
        self._lock = threading.Lock()

    def key(self):
        return json.dumps([self.bbox, self.start, self.end])

    def scale(self, native, target_pixels=2.0e6):
        side = math.sqrt(self.area_km2 * 1e6 / target_pixels)
        return float(max(native, round(side)))

    def coarse_region(self, min_km=12):
        """Region buffered so coarse datasets (climate, atmosphere) have pixels inside."""
        side = math.sqrt(self.area_km2)
        if side < min_km:
            return self.region.centroid(1).buffer(min_km * 500).bounds(1)
        return self.region

    # Sentinel-2 composite (with fallbacks if a short window is cloudy)
    def s2_collection(self):
        return s2_col(self.region, self.start, self.end)

    @property
    def s2(self):
        with self._lock:
            if self._s2 is None:
                col = s2_col(self.region, self.start, self.end)
                n = col.size().getInfo()
                used = (self.start, self.end)
                if n == 0:
                    # widen the window to one full year ending at `end`
                    s = shift_date(self.end, -365)
                    col = s2_col(self.region, s, self.end)
                    n = col.size().getInfo()
                    used = (s, self.end)
                if n == 0:
                    s = shift_date(self.end, -3 * 365)
                    col = s2_col(self.region, s, self.end, cs_thresh=0.5)
                    n = col.size().getInfo()
                    used = (s, self.end)
                self._s2_count = n
                self.s2_window = used
                self._s2 = add_indices(col.median()).clip(self.region)
            return self._s2

    @property
    def s2_count(self):
        _ = self.s2
        return self._s2_count


CTX_CACHE = LRU(40)


def get_ctx(bbox, start, end):
    c = Ctx(bbox, start, end)
    hit = CTX_CACHE.get(c.key())
    if hit is not None:
        return hit
    return CTX_CACHE.put(c.key(), c)


def shift_date(d, days):
    dt = datetime.strptime(d, "%Y-%m-%d").toordinal() + days
    return date.fromordinal(dt).isoformat()


# --------------------------------------------------------------------------
# Imagery
# --------------------------------------------------------------------------

S2_BANDS = ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B8A", "B9", "B11", "B12"]
S2_INFO = {
    "B1": ("Coastal aerosol", 443, 60, "Haze, aerosols and shallow coastal water"),
    "B2": ("Blue", 490, 10, "Water penetration, soil vs. vegetation, haze"),
    "B3": ("Green", 560, 10, "Plant vigour and water clarity"),
    "B4": ("Red", 665, 10, "Chlorophyll absorption; key for vegetation indices"),
    "B5": ("Red edge 1", 705, 20, "Early plant stress and chlorophyll in water"),
    "B6": ("Red edge 2", 740, 20, "Canopy structure and leaf area"),
    "B7": ("Red edge 3", 783, 20, "Leaf area index and biomass"),
    "B8": ("Near infrared (NIR)", 842, 10, "Healthy leaves reflect NIR strongly"),
    "B8A": ("Narrow NIR", 865, 20, "Vegetation and water vapour correction"),
    "B9": ("Water vapour", 945, 60, "Atmospheric water vapour"),
    "B11": ("Shortwave IR 1 (SWIR)", 1610, 20, "Soil & leaf moisture, snow vs. cloud, minerals"),
    "B12": ("Shortwave IR 2 (SWIR)", 2190, 20, "Burn scars, geology, dry vegetation"),
}


def s2_col(region, start, end, cs_thresh=0.6):
    cs = ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED")
    col = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
           .filterBounds(region).filterDate(start, end)
           .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 85)))

    def prep(img):
        m = img.select("cs").gte(cs_thresh)
        return ee.Image(img.select(S2_BANDS).multiply(0.0001).updateMask(m)
                        .copyProperties(img, ["system:time_start"]))
    return col.linkCollection(cs, ["cs"]).map(prep)


def add_indices(img):
    def nd(a, b, name):
        return img.normalizedDifference([a, b]).rename(name)
    m = {"B": img.select("B2"), "G": img.select("B3"), "R": img.select("B4"),
         "RE1": img.select("B5"), "N": img.select("B8"), "S1": img.select("B11"), "S2": img.select("B12")}
    evi = img.expression("2.5*((N-R)/(N+6*R-7.5*B+1))", m).rename("EVI")
    savi = img.expression("1.5*(N-R)/(N+R+0.5)", m).rename("SAVI")
    bsi = img.expression("((S1+R)-(N+B))/((S1+R)+(N+B))", m).rename("BSI")
    gci = img.expression("N/G - 1", m).rename("GCI")
    fai = img.expression("N - (R + (S1-R)*(842.0-665.0)/(1610.0-665.0))", m).rename("FAI")
    ndci = nd("B5", "B4", "NDCI")
    chla = ndci.expression("14.039 + 86.115*x + 194.325*x*x", {"x": ndci}).max(0).rename("CHLA")
    return img.addBands([
        nd("B8", "B4", "NDVI"), evi, savi, nd("B8", "B5", "NDRE"), gci,
        nd("B3", "B8", "NDWI"), nd("B3", "B11", "MNDWI"), nd("B8", "B11", "NDMI"),
        nd("B8", "B12", "NBR"), nd("B11", "B8", "NDBI"), bsi, ndci, chla,
        nd("B4", "B3", "NDTI"), fai,
    ])


INDEX_INFO = {
    "NDVI": "Normalized Difference Vegetation Index - overall plant greenness/health (-1..1)",
    "EVI": "Enhanced Vegetation Index - greenness that does not saturate in dense forest",
    "SAVI": "Soil-Adjusted Vegetation Index - greenness where soil shows through",
    "NDRE": "Red-edge index - early crop stress and chlorophyll content",
    "GCI": "Green Chlorophyll Index - leaf chlorophyll",
    "NDWI": "Water index (green/NIR) - open water",
    "MNDWI": "Modified water index (green/SWIR) - water vs. built-up; also snow",
    "NDMI": "Moisture index - water content of leaves and soil",
    "NBR": "Normalized Burn Ratio - burn scars and fire severity",
    "NDBI": "Built-up index - concrete, roofs and roads",
    "BSI": "Bare Soil Index - exposed soil",
    "NDCI": "Chlorophyll index for water - algae / eutrophication",
    "CHLA": "Chlorophyll-a estimate in water (mg/m3)",
    "NDTI": "Turbidity index - suspended sediment in water",
    "FAI": "Floating Algae Index - surface algae blooms and scum",
}


def landsat_col(region, start, end):
    def prep(img):
        qa = img.select("QA_PIXEL")
        mask = qa.bitwiseAnd(31).eq(0)
        sr = img.select("SR_B.").multiply(0.0000275).add(-0.2)
        st = img.select("ST_B10").multiply(0.00341802).add(149.0).subtract(273.15).rename("LST")
        return ee.Image(sr.addBands(st).updateMask(mask).copyProperties(img, ["system:time_start"]))
    l8 = ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
    l9 = ee.ImageCollection("LANDSAT/LC09/C02/T1_L2")
    return l8.merge(l9).filterBounds(region).filterDate(start, end).map(prep)


def s1_composite(region, start, end):
    col = (ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(region).filterDate(start, end)
           .filter(ee.Filter.eq("instrumentMode", "IW"))
           .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
           .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH"))
           .select(["VV", "VH"]))
    med = col.median()
    return med.addBands(med.select("VV").subtract(med.select("VH")).rename("ratio"))


def dem():
    col = ee.ImageCollection("COPERNICUS/DEM/GLO30").select("DEM")
    return col.mosaic().setDefaultProjection(col.first().projection()).rename("elevation")


def worldcover():
    return ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")


WORLDCOVER = OrderedDict([
    (10, ("Trees", "006400")), (20, ("Shrubland", "ffbb22")), (30, ("Grassland", "ffff4c")),
    (40, ("Cropland", "f096ff")), (50, ("Built-up", "fa0000")), (60, ("Bare / sparse", "b4b4b4")),
    (70, ("Snow & ice", "f0f0f0")), (80, ("Water", "0064c8")), (90, ("Wetland", "0096a0")),
    (95, ("Mangroves", "00cf75")), (100, ("Moss & lichen", "fae6a0")),
])

DW_CLASSES = ["water", "trees", "grass", "flooded_vegetation", "crops", "shrub_and_scrub", "built", "bare", "snow_and_ice"]
DW_COLORS = ["419bdf", "397d49", "88b053", "7a87c6", "e49635", "dfc35a", "c4281b", "a59b8f", "b39fe1"]


def dynamic_world(region, start, end):
    return ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1").filterBounds(region).filterDate(start, end)


def hansen():
    cid, _ = first_available("hansen", [
        ("UMD/hansen/global_forest_change_2024_v1_12", "image"),
        ("UMD/hansen/global_forest_change_2023_v1_11", "image"),
        ("UMD/hansen/global_forest_change_2022_v1_10", "image"),
    ])
    if not cid:
        raise RuntimeError("Global Forest Change dataset is unavailable")
    last_year = int(cid.split("_")[3])
    return ee.Image(cid), last_year


def gedi_biomass():
    return ee.Image("LARSE/GEDI/GEDI04_B_002").select("MU")


def canopy_height():
    cid, kind = first_available("canopy", [
        ("users/nlang/ETH_GlobalCanopyHeight_2020_10m_v1", "image"),
        ("NASA/JPL/global_forest_canopy_height_2005", "image"),
    ])
    if not cid:
        return None, None
    img = ee.Image(cid)
    img = img.select([0]).rename("height")
    return img, ("ETH 2020 (10 m, AI model)" if "nlang" in cid else "NASA/JPL 2005 (1 km)")


def soil_carbon_stock():
    """Soil organic carbon stock 0-30 cm in t C / ha from OpenLandMap."""
    oc = ee.Image("OpenLandMap/SOL/SOL_ORGANIC-CARBON_USDA-6A1C_M/v02").multiply(5)   # g/kg
    bd = ee.Image("OpenLandMap/SOL/SOL_BULKDENS-FINEEARTH_USDA-4A1H_M/v02").multiply(10)  # kg/m3
    l1 = oc.select("b0").add(oc.select("b10")).divide(2).multiply(bd.select("b0").add(bd.select("b10")).divide(2)).multiply(0.10).divide(100)
    l2 = oc.select("b10").add(oc.select("b30")).divide(2).multiply(bd.select("b10").add(bd.select("b30")).divide(2)).multiply(0.20).divide(100)
    return l1.add(l2).rename("soc")


def embeddings(region, year):
    col = ee.ImageCollection("GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL").filterBounds(region)
    return col.filterDate("%d-01-01" % year, "%d-01-01" % (year + 1)).mosaic()


_emb_years = {}


def embedding_years(region_key, region):
    if region_key in _emb_years:
        return _emb_years[region_key]
    col = ee.ImageCollection("GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL").filterBounds(region)
    years = sorted(set(int(y) for y in col.aggregate_array("system:time_start")
                       .map(lambda t: ee.Date(t).get("year")).distinct().getInfo()))
    _emb_years[region_key] = years
    return years


def population_collection():
    cid, _ = first_available("ghsl_pop", [("JRC/GHSL/P2023A/GHS_POP", "col")])
    return cid


def built_collection():
    cid, _ = first_available("ghsl_built", [("JRC/GHSL/P2023A/GHS_BUILT_S", "col")])
    return cid


# --------------------------------------------------------------------------
# Reductions and series
# --------------------------------------------------------------------------

def rr(img, region, scale, reducer=None):
    return img.reduceRegion(reducer=reducer or ee.Reducer.mean(), geometry=region, scale=scale,
                            maxPixels=1e10, bestEffort=True, tileScale=4)


def is_busy(e):
    m = str(e).lower()
    return "too many concurrent" in m or "429" in m or "rate limit" in m or "quota exceeded" in m


_orig_getinfo = ee.ComputedObject.getInfo


def _getinfo_with_retry(self, *a, **k):
    """Every getInfo in the app backs off and retries when Earth Engine says it is busy."""
    for i in range(5):
        try:
            return _orig_getinfo(self, *a, **k)
        except Exception as e:  # noqa: BLE001
            if is_busy(e) and i < 4:
                time.sleep(2.0 * (i + 1) + random.random() * 1.5)
                continue
            raise


ee.ComputedObject.getInfo = _getinfo_with_retry


def getinfo(obj):
    return obj.getInfo()


def series(seq, fn, chunk=30, workers=1):
    """Map `fn(x)` -> dict over a list and fetch the results in small batches
    (Earth Engine limits how many aggregations run at once)."""
    if isinstance(seq, (list, tuple, range)):
        seq = list(seq)
        parts = [seq[i:i + chunk] for i in range(0, len(seq), chunk)]

        def fetch(part):
            fc = ee.FeatureCollection(ee.List(part).map(lambda x: ee.Feature(None, fn(x))))
            return [f["properties"] for f in getinfo(fc)["features"]]
        if workers > 1 and len(parts) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(workers) as ex:
                results = list(ex.map(fetch, parts))
        else:
            results = [fetch(p) for p in parts]
        return [row for part in results for row in part]
    fc = ee.FeatureCollection(ee.List(seq).map(lambda x: ee.Feature(None, fn(x))))
    return [f["properties"] for f in getinfo(fc)["features"]]


def month_starts(start, end):
    """List of YYYY-MM-01 strings from start to end (inclusive months)."""
    y, m = int(start[:4]), int(start[5:7])
    ey, em = int(end[:4]), int(end[5:7])
    out = []
    while (y, m) <= (ey, em):
        out.append("%04d-%02d-01" % (y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def num(x, nd=2):
    if x is None:
        return None
    try:
        if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
            return None
        return round(float(x), nd)
    except Exception:  # noqa: BLE001
        return None


def sen_slope(xs, ys):
    """Sen's slope + Mann-Kendall p-value. Returns (slope, p, n)."""
    pts = [(x, y) for x, y in zip(xs, ys) if y is not None]
    n = len(pts)
    if n < 4:
        return None, None, n
    slopes = []
    s = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = pts[j][0] - pts[i][0]
            dy = pts[j][1] - pts[i][1]
            if dx != 0:
                slopes.append(dy / dx)
            s += (dy > 0) - (dy < 0)
    slopes.sort()
    k = len(slopes)
    slope = slopes[k // 2] if k % 2 else (slopes[k // 2 - 1] + slopes[k // 2]) / 2
    var = n * (n - 1) * (2 * n + 5) / 18.0
    z = 0 if s == 0 else (s - (1 if s > 0 else -1)) / math.sqrt(var)
    p = math.erfc(abs(z) / math.sqrt(2))
    return slope, p, n


def ols(xs, ys):
    pts = [(x, y) for x, y in zip(xs, ys) if y is not None]
    n = len(pts)
    if n < 3:
        return None, None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    if sxx == 0:
        return None, None
    b = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx
    return b, my - b * mx


def frac_year(d):
    y, m, dd = int(d[:4]), int(d[5:7]), int(d[8:10]) if len(d) >= 10 else 1
    return y + (m - 1) / 12.0 + (dd - 1) / 365.0


def safe(fn):
    """Run an analysis function and turn errors into friendly messages."""
    def wrapper(*a, **k):
        t0 = time.time()
        for attempt in range(3):
            try:
                out = fn(*a, **k)
                if isinstance(out, dict):
                    out["seconds"] = round(time.time() - t0, 1)
                return out
            except Exception as e:  # noqa: BLE001
                if is_busy(e) and attempt < 2:
                    time.sleep(6 * (attempt + 1))
                    continue
                traceback.print_exc()
                return {"error": friendly_error(e)}
    wrapper.__name__ = fn.__name__
    return wrapper


def friendly_error(e):
    msg = str(e)
    low = msg.lower()
    if "computation timed out" in low or "deadline" in low:
        return "Earth Engine took too long. Try a smaller box or a shorter date range."
    if "user memory limit" in low or "too many pixels" in low or "memory" in low:
        return "This area is too big for this analysis. Try drawing a smaller box."
    if "no bands" in low or "0 bands" in low:
        return "No usable satellite images for this place and date range (maybe too cloudy). Try a longer date range."
    if "too many concurrent" in low or "quota" in low or "rate" in low:
        return "Earth Engine is busy (too many requests at once). Wait a few seconds and try again."
    if PUBLIC:
        msg = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "[account]", msg)          # service-account e-mail
        msg = re.sub(r"projects/[\w-]+", "projects/[project]", msg)
    return msg[:400]


# ---------------------------------------------------------------- landing-page globe
GLOBE_FILE = os.path.join(CONFIG_DIR, "globe_v1.png")
BUNDLED_GLOBE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "globe.png")


def globe_texture_url(width=2048):
    """Equirectangular Earth texture for the landing-page globe, built from real data.
    R = surface elevation (ETOPO1, 0-5500 m), G = brightness (bright deserts and ice,
    dark rainforest, from MODIS NDVI), B = ocean mask."""
    etopo = ee.Image("NOAA/NGDC/ETOPO1")
    surf = etopo.select("ice_surface")
    land = surf.gt(0)
    elev = surf.max(0).divide(5500).min(1).multiply(255)
    ndvi = (ee.ImageCollection("MODIS/061/MOD13A2").filterDate("2023-01-01", "2024-01-01")
            .select("NDVI").mean().multiply(0.0001).unmask(0))
    bright = ee.Image(1).subtract(ndvi.clamp(0, 0.85).divide(0.85)).multiply(0.8).add(0.2)
    ice = surf.subtract(etopo.select("bedrock")).gt(20)
    bright = bright.where(ice, 1).multiply(255)
    img = ee.Image.cat([elev, bright, land.Not().multiply(255)]).toByte()
    region = ee.Geometry.Rectangle([-180, -90, 180, 90], None, False)
    return img.getThumbURL({"region": region, "dimensions": "%dx%d" % (width, width // 2),
                            "format": "png", "crs": "EPSG:4326", "min": 0, "max": 255})
