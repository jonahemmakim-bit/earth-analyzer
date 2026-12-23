"""Earth Analyzer web server.

Local:  `python server.py`  -> http://127.0.0.1:8765, signs in with your own Google account.
Public: set EARTH_ANALYZER_PUBLIC=1 and EE_SERVICE_ACCOUNT_KEY (see deploy/huggingface/), then
        `python server.py`  -> serves everyone through one service account, with fair-use limits.
"""

import json
import logging
import math
import os
import re
import secrets
import sys
import threading
import time
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime

from flask import Flask, jsonify, redirect, request, send_file, send_from_directory

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ee_core  # noqa: E402
from ee_core import RESULT_CACHE, STATE, get_ctx, friendly_error  # noqa: E402

PUBLIC = ee_core.PUBLIC


def env_num(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


PORT = int(os.environ.get("EARTH_ANALYZER_PORT") or os.environ.get("PORT") or (7860 if PUBLIC else 8765))
HOST = os.environ.get("HOST") or ("0.0.0.0" if PUBLIC else "127.0.0.1")

# Fair-use limits (public mode). Every value can be changed with an environment variable
# (on Hugging Face: Space settings > Variables) without touching the code.
MAX_AREA_KM2 = env_num("MAX_AREA_KM2", 100000 if PUBLIC else 600000)
MAX_PERIOD_YEARS = env_num("MAX_PERIOD_YEARS", 5 if PUBLIC else 60)
VISITOR_UNITS_PER_HOUR = env_num("VISITOR_UNITS_PER_HOUR", 100)
DAILY_UNITS = env_num("DAILY_UNITS", 2000)
WORKERS = int(env_num("EE_WORKERS", 10 if PUBLIC else 8))
JOB_WAIT = env_num("JOB_WAIT_SECONDS", 20)     # a request answers within this; longer work continues as a job
# What one fresh (uncached) request costs. A full report is 10 analyses = 20 units.
COST = {"analyze": 2.0, "ai": 6.0, "ai_light": 0.25, "layer": 0.5, "inspect": 0.25, "download": 3.0}

app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
logging.getLogger("werkzeug").setLevel(logging.WARNING)


# ---------------------------------------------------------------- input checks

class BadRequest(ValueError):
    pass


def body():
    b = request.get_json(force=True, silent=True)
    return b if isinstance(b, dict) else {}


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _date(v, default):
    v = v or default
    if not isinstance(v, str) or not DATE_RE.match(v):
        raise BadRequest("Dates must look like 2024-06-30.")
    try:
        d = datetime.strptime(v, "%Y-%m-%d").date()
    except ValueError:
        raise BadRequest("%s is not a real date." % v)
    if d < date(1980, 1, 1) or d > date.today():
        raise BadRequest("Pick dates between 1980 and today.")
    return v


def num(v, lo, hi, default, cast=float):
    try:
        x = cast(v)
        if isinstance(x, float) and not math.isfinite(x):
            raise ValueError
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x))


def year(v):
    return None if v in (None, "", 0) else num(v, 1984, date.today().year, None, int)


def points(v, limit, with_cls=False):
    if not isinstance(v, list):
        return []
    if len(v) > limit:
        raise BadRequest("Too many points (the limit is %d)." % limit)
    out = []
    for p in v:
        if not isinstance(p, dict):
            continue
        q = {"lon": num(p.get("lon"), -180, 180, 0.0), "lat": num(p.get("lat"), -90, 90, 0.0)}
        if with_cls:
            q["cls"] = num(p.get("cls"), 0, 49, 0, int)
        out.append(q)
    return out


def ctx_from(b):
    bbox = b.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        raise BadRequest("Draw a box on the map first.")
    try:
        w, s, e, n = [float(x) for x in bbox]
    except (TypeError, ValueError):
        raise BadRequest("Invalid box.")
    if not all(math.isfinite(x) for x in (w, s, e, n)) or not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise BadRequest("Invalid box.")
    area = ee_core.bbox_area_km2([w, s, e, n])
    if area > MAX_AREA_KM2:
        raise BadRequest("That box is %s km\u00b2. Please draw a box under %s km\u00b2." % (f"{area:,.0f}", f"{MAX_AREA_KM2:,.0f}"))
    end = _date(b.get("end"), ee_core.today())
    start = _date(b.get("start"), ee_core.shift_date(end, -365))
    if start >= end:
        raise BadRequest("The start date must be before the end date.")
    days = datetime.strptime(end, "%Y-%m-%d").toordinal() - datetime.strptime(start, "%Y-%m-%d").toordinal()
    if days > MAX_PERIOD_YEARS * 366:
        raise BadRequest("Please pick a period of %g years or less." % MAX_PERIOD_YEARS)
    return get_ctx([w, s, e, n], start, end)


# ---------------------------------------------------------------- fair-use budget (public mode)

class LimitReached(Exception):
    def __init__(self, kind, wait):
        super().__init__(kind)
        self.kind, self.wait = kind, max(60, int(wait))


class Budget:
    """Each visitor gets VISITOR_UNITS_PER_HOUR (rolling hour); everyone together gets DAILY_UNITS
    per UTC day. Only fresh work is charged: results someone already computed are free."""

    def __init__(self):
        self.lock = threading.Lock()
        self.visitors = {}
        self.day = None
        self.day_used = 0.0

    def charge(self, who, cost):
        if not PUBLIC or cost <= 0:
            return
        now = time.time()
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        with self.lock:
            if self.day != today:
                self.day, self.day_used = today, 0.0
            if self.day_used + cost > DAILY_UNITS:
                raise LimitReached("daily", 86400 - now % 86400)
            q = self.visitors.setdefault(who, deque())
            while q and q[0][0] < now - 3600:
                q.popleft()
            if sum(c for _, c in q) + cost > VISITOR_UNITS_PER_HOUR:
                raise LimitReached("visitor", (q[0][0] + 3600 - now) if q else 3600)
            q.append((now, cost))
            self.day_used += cost
            if len(self.visitors) > 5000:   # forget visitors with nothing in the last hour
                self.visitors = {k: v for k, v in self.visitors.items() if v and v[-1][0] > now - 3600}

    def left(self, who):
        now = time.time()
        with self.lock:
            q = self.visitors.get(who) or ()
            used = sum(c for t, c in q if t > now - 3600)
        return max(0.0, VISITOR_UNITS_PER_HOUR - used)


BUDGET = Budget()


def visitor():
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[0].strip() if fwd else "") or request.remote_addr or "?"


def limit_response(e):
    mins = max(1, round(e.wait / 60))
    when = ("about %d minutes" % mins) if mins < 90 else ("about %d hours" % round(mins / 60))
    if e.kind == "daily":
        msg = ("This free public version has used its computing allowance for today. "
               "It resets at midnight UTC, in %s. Results that were already computed still open instantly." % when)
    else:
        msg = ("You've reached this hour's limit for the free public version. You can run new analyses again "
               "in %s. Everything you already ran stays available." % when)
    return jsonify({"error": msg, "limit": e.kind, "retryAfter": e.wait}), 429


# ---------------------------------------------------------------- shared work queue + jobs

POOL = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="ee")
JOBS = {}
JOBS_LOCK = threading.Lock()


def _finish(jid, fut, timeout):
    try:
        out = fut.result(timeout=timeout)
    except FutureTimeout:
        return jsonify({"job": jid}), 202
    except BadRequest as e:
        out = {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        out = {"error": friendly_error(e)}
    with JOBS_LOCK:
        JOBS.pop(jid, None)
    return jsonify(out)


def run(fn, cost=0.0, cached=None):
    """Answer from cache, or charge the visitor's budget and run `fn` on the shared Earth Engine
    queue. If it takes longer than JOB_WAIT seconds the browser gets a job id and checks back,
    so no single web request stays open for minutes (hosting proxies cut those off)."""
    if cached is not None:
        return jsonify(cached)
    try:
        BUDGET.charge(visitor(), cost)
    except LimitReached as e:
        return limit_response(e)
    now = time.time()
    jid = secrets.token_urlsafe(12)
    fut = POOL.submit(fn)
    with JOBS_LOCK:
        for k in [k for k, v in JOBS.items() if v[1] < now - 1800]:   # results nobody came back for
            JOBS.pop(k, None)
        JOBS[jid] = (fut, now)
    return _finish(jid, fut, JOB_WAIT)


@app.route("/api/job/<jid>")
def job(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
    if not j:
        return jsonify({"error": "This request expired. Please run it again."}), 404
    return _finish(jid, j[0], JOB_WAIT)


def need_ready():
    if STATE.get("status") != "ready":
        msg = ee_core.public_state().get("message", "")
        return jsonify({"error": "Not connected to Earth Engine yet. " + msg}), 503
    return None


def guarded(fn):
    def wrapper(*a, **k):
        nr = need_ready()
        if nr:
            return nr
        try:
            return fn(*a, **k)
        except BadRequest as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return jsonify({"error": friendly_error(e)}), 400
    wrapper.__name__ = fn.__name__
    return wrapper


def local_only(fn):
    def wrapper(*a, **k):
        if PUBLIC:
            return jsonify({"error": "Not available in the public version."}), 403
        return fn(*a, **k)
    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------- pages + setup

REDIRECT = "http://localhost:%d/" % PORT


@app.route("/")
def index():
    if not PUBLIC:
        code = request.args.get("code")
        if code:   # Google sent the user back after sign-in
            try:
                ee_core.finish_login(code)
            except Exception as e:  # noqa: BLE001
                ee_core.STATE.update(status="needs_login", message="Sign-in failed: %s" % e)
            return redirect("/")
        if request.args.get("error"):
            ee_core.STATE.update(status="needs_login", message="Google sign-in was cancelled (%s). Press Sign in to try again." % request.args.get("error"))
            return redirect("/")
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/status")
def status():
    out = ee_core.public_state()
    out["public"] = PUBLIC
    out["limits"] = {"maxAreaKm2": MAX_AREA_KM2, "maxPeriodYears": MAX_PERIOD_YEARS}
    if PUBLIC:
        left = BUDGET.left(visitor())
        out["limits"].update(reportsPerHour=int(VISITOR_UNITS_PER_HOUR // (10 * COST["analyze"])),
                             reportsLeft=int(left // (10 * COST["analyze"])))
    else:
        out["project"] = ee_core.current_project()
    return jsonify(out)


@app.route("/api/login", methods=["POST"])
@local_only
def login():
    return jsonify({"url": ee_core.start_login(REDIRECT)})


@app.route("/api/retry", methods=["POST"])
def retry():
    if not PUBLIC or STATE.get("status") != "ready":
        if not PUBLIC or time.time() - retry.last > 30:
            retry.last = time.time()
            ee_core.try_init()
    return jsonify(ee_core.public_state())


retry.last = 0.0


@app.route("/api/project", methods=["POST"])
@local_only
def set_project():
    pid = (body().get("project") or "").strip()
    if not pid:
        return jsonify({"error": "Project ID required"}), 400
    cfg = ee_core.load_config()
    cfg["project"] = pid
    ee_core.save_config(cfg)
    ee_core.try_init()
    return jsonify(ee_core.public_state())


@app.route("/api/catalog")
def catalog():
    from layers import catalog as cat
    return jsonify(cat())


# ---------------------------------------------------------------- Earth Engine work

def _layer_args(b):
    params = b.get("params") or {}
    if not isinstance(params, dict) or len(params) > 8:
        raise BadRequest("Invalid layer options.")
    clean = {}
    for k, v in params.items():
        if v is None or isinstance(v, (bool, int, float)):
            clean[str(k)[:40]] = v
        elif isinstance(v, str):
            clean[str(k)[:40]] = v[:80]
    lid = b.get("layer")
    if not isinstance(lid, str):
        raise BadRequest("Pick a layer.")
    return lid, clean


@app.route("/api/layer", methods=["POST"])
@guarded
def layer():
    from layers import LAYERS, TILE_CACHE, build_layer
    b = body()
    c = ctx_from(b)
    lid, params = _layer_args(b)
    if lid not in LAYERS:
        raise BadRequest("Unknown layer.")
    hit = TILE_CACHE.get((c.key(), lid, tuple(sorted(params.items()))))
    return run(lambda: build_layer(c, lid, params), COST["layer"], hit)


@app.route("/api/download", methods=["POST"])
@guarded
def download():
    from layers import LAYERS, build_download
    b = body()
    c = ctx_from(b)
    lid, params = _layer_args(b)
    if lid not in LAYERS:
        raise BadRequest("Unknown layer.")
    return run(lambda: {"url": build_download(c, lid, params)}, COST["download"])


@app.route("/api/analyze/<module>", methods=["POST"])
@guarded
def analyze(module):
    from analyses import MODULES
    if module not in MODULES:
        return jsonify({"error": "unknown module"}), 404
    b = body()
    c = ctx_from(b)
    key = ("mod", module, c.key())
    hit = RESULT_CACHE.get(key)
    if hit is not None and (PUBLIC or not b.get("refresh")):
        return jsonify(hit)

    def work():
        out = MODULES[module](c)
        if "error" not in out:
            RESULT_CACHE.put(key, out)
        return out
    return run(work, COST["analyze"])


@app.route("/api/inspect", methods=["POST"])
@guarded
def inspect():
    from analyses import inspect as insp
    b = body()
    c = ctx_from(b)
    lon, lat = num(b.get("lon"), -180, 180, None), num(b.get("lat"), -90, 90, None)
    if lon is None or lat is None:
        raise BadRequest("Click a point on the map.")
    return run(lambda: insp(c, lon, lat), COST["inspect"])


@app.route("/api/ai/<task>", methods=["POST"])
@guarded
def ai_task(task):
    import ai
    b = body()
    c = ctx_from(b)
    emb = b.get("useEmbeddings", True) is not False
    # Read and check every input now, before anything is charged or queued.
    k, yr, ya, yb = num(b.get("k"), 2, 12, 6, int), year(b.get("year")), year(b.get("yearA")), year(b.get("yearB"))
    sim_pts = points(b.get("points"), 50) if task == "similar" else []
    cls_pts = points(b.get("points"), 600, True) if task == "classify" else []
    classes = []
    for x in (b.get("classes") or [])[:50] if isinstance(b.get("classes"), list) else []:
        if isinstance(x, dict):
            col = str(x.get("color") or "#888888")
            classes.append({"name": str(x.get("name") or "Class")[:40],
                            "color": col if re.match(r"^#?[0-9a-fA-F]{6}$", col) else "#888888"})
    if any(p["cls"] >= len(classes) for p in cls_pts):
        raise BadRequest("Every example point needs a class.")
    tasks = {
        "zones": lambda: ai.zones(c, k, yr),
        "similar": lambda: ai.similar(c, sim_pts, yr, num(b.get("threshold"), 0.5, 0.995, 0.9)),
        "change": lambda: ai.change(c, ya, yb, num(b.get("threshold"), 0.01, 1.0, 0.25)),
        "classify": lambda: ai.classify(c, cls_pts, classes, emb),
        "autolandcover": lambda: ai.auto_landcover(c, emb),
        "biomass": lambda: ai.biomass_ai(c),
        "years": lambda: {"years": ee_core.embedding_years(str(c.bbox), c.region)},
    }
    if task not in tasks:
        return jsonify({"error": "unknown AI task"}), 404
    fn = tasks[task]
    key = None
    if PUBLIC:
        args = {k: v for k, v in b.items() if k not in ("bbox", "start", "end")}
        key = ("ai", task, c.key(), json.dumps(args, sort_keys=True, default=str)[:20000])

    def work():
        out = fn()
        if key and isinstance(out, dict) and "error" not in out:
            RESULT_CACHE.put(key, out)
        return out
    return run(work, COST["ai_light" if task == "years" else "ai"], RESULT_CACHE.get(key) if key else None)


@app.route("/api/globe.png")
def globe_png():
    """Real-data Earth texture for the landing globe (bundled; rebuilt by Earth Engine only if missing)."""
    import urllib.request
    if os.path.exists(ee_core.BUNDLED_GLOBE):
        return send_file(ee_core.BUNDLED_GLOBE, mimetype="image/png", max_age=7 * 86400)
    path = ee_core.GLOBE_FILE
    if not os.path.exists(path):
        if STATE.get("status") != "ready":
            return ("", 404)
        try:
            with urllib.request.urlopen(ee_core.globe_texture_url(), timeout=90) as r:
                data = r.read()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        except Exception as e:  # noqa: BLE001
            print("globe texture failed:", e, flush=True)
            return ("", 404)
    return send_file(path, mimetype="image/png", max_age=7 * 86400)


@app.after_request
def headers(resp):
    if request.path.startswith("/static") or request.path == "/":
        resp.headers["Cache-Control"] = "no-cache" if PUBLIC else "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return resp


# ---------------------------------------------------------------- start

def keep_connected():
    """Public mode: retry the Earth Engine connection in the background until it works."""
    while True:
        if STATE.get("status") != "ready":
            ee_core.try_init()
            if STATE.get("status") != "ready":
                print("Earth Engine not ready:", STATE.get("detail") or STATE.get("message"), flush=True)
        time.sleep(60)


def main():
    if PUBLIC:
        threading.Thread(target=keep_connected, daemon=True).start()
        print("\n  Earth Analyzer (public mode) on http://%s:%d\n" % (HOST, PORT), flush=True)
        try:
            from waitress import serve
        except ImportError:
            serve = None
        if serve:
            serve(app, host=HOST, port=PORT, threads=48, channel_timeout=300, connection_limit=400,
                  ident="EarthAnalyzer")
            return
        app.run(host=HOST, port=PORT, threaded=True, debug=False, use_reloader=False)
        return
    threading.Thread(target=ee_core.try_init, daemon=True).start()
    url = "http://localhost:%d" % PORT
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print("\n  Earth Analyzer is running at %s\n  (keep this window open; close it to stop the app)\n" % url, flush=True)
    app.run(host=HOST, port=PORT, threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
