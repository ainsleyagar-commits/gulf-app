#!/usr/bin/env python3
"""Fetch Hauraki Gulf wind + sea temperature from Open-Meteo and write forecast.json.

Run hourly (cron / GitHub Actions / Cloudflare cron). Uses only the Python standard library.
  python3 fetch_forecast.py                 -> writes forecast.json
  OPEN_METEO_KEY=xxxx python3 ...           -> uses the paid (commercial) endpoint
  python3 fetch_forecast.py --from-files wind.json sea.json   -> offline test using saved API replies
The previous forecast.json is kept if anything fails or looks wrong.
"""
import json, os, sys, time, urllib.request, urllib.parse
from datetime import datetime, timezone

OUT = os.environ.get("FORECAST_OUT", "forecast.json")
PAST_DAYS, FORECAST_DAYS = 1, 14         # hourly map data: yesterday + 14 days (so every day on the weather bar moves the map)
SEA_DAYS = 8                             # Open-Meteo marine data only reaches 8 days; later hours repeat the last sea temperature
CENTRE = (-36.68, 175.12)                # one point in the middle of the Gulf for the 14-day weather bar
BAR_DAYS, MARINE_DAYS = 14, 8            # Open-Meteo: weather to 16 days, marine to 8 days
KEY = os.environ.get("OPEN_METEO_KEY")   # set once you are on a commercial plan
WIND_PTS = [(-36.239017,174.9675),(-36.239017,175.20157),(-36.449913,174.94778),(-36.449913,175.30026),
 (-36.52021,175.52942),(-36.59051,174.93456),(-36.66081,175.16383),(-36.66081,175.39973),
 (-36.731106,174.92126),(-36.731106,175.27559),(-36.801407,174.9146),(-36.871704,175.02632),
 (-36.871704,175.26317),(-36.942005,175.25693),(-37.0826,175.36328),(-36.379612,174.83704)]
SEA_PTS = [(-36.208336,174.95836),(-36.208336,175.20836),(-36.458336,174.95836),(-36.458336,175.20836),
 (-36.458336,175.54167),(-36.625,174.95836),(-36.625,175.12502),(-36.625,175.37502),(-36.708336,174.95836),
 (-36.708336,175.20836),(-36.708336,174.87502),(-36.791668,175.20836),(-36.791668,175.29167),
 (-37.041668,175.45836),(-36.375,174.87502)]

# ---- harmonic tide fit (pure Python): the tide is astronomical, so a pattern fitted to weeks of data can run on beyond the model ----
HIST_DAYS = 30
TIDE_SPEEDS = {"M2": 28.9841042, "S2": 30.0, "N2": 28.4397295, "K1": 15.0410686, "O1": 13.9430356, "Q1": 13.3986609, "M4": 57.9682084}   # degrees per hour

def _rows(t, t0):
    r = [1.0]
    for sp in TIDE_SPEEDS.values():
        a = sp * (t - t0) * 3.141592653589793 / 180
        r += [__import__("math").cos(a), __import__("math").sin(a)]
    return r

def harmonic_fit(pairs):
    t0 = sum(t for t, _ in pairs) / len(pairs)
    n = 1 + 2 * len(TIDE_SPEEDS)
    A = [[0.0] * n for _ in range(n)]; b = [0.0] * n
    for t, v in pairs:
        r = _rows(t, t0)
        for i in range(n):
            b[i] += r[i] * v
            for k in range(n): A[i][k] += r[i] * r[k]
    for i in range(n): A[i][i] += 1e-6   # tiny ridge so the solve stays stable
    M = [A[i] + [b[i]] for i in range(n)]
    for c in range(n):
        piv = max(range(c, n), key=lambda x: abs(M[x][c])); M[c], M[piv] = M[piv], M[c]
        for r2 in range(c + 1, n):
            f = M[r2][c] / M[c][c]
            for k in range(c, n + 1): M[r2][k] -= f * M[c][k]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (M[i][n] - sum(M[i][k] * x[k] for k in range(i + 1, n))) / M[i][i]
    return t0, x

def harmonic_eval(coef, t):
    t0, x = coef
    return sum(a * b for a, b in zip(_rows(t, t0), x))

def holdout_rms(pairs, hold_hours):
    cut = pairs[-1][0] - hold_hours
    tr = [p for p in pairs if p[0] <= cut]; te = [p for p in pairs if p[0] > cut]
    assert len(tr) > 20 * 24 and len(te) > 24, "not enough tide history"
    c = harmonic_fit(tr)
    return (sum((harmonic_eval(c, t) - v) ** 2 for t, v in te) / len(te)) ** 0.5


def call(base, path, pts, hourly, extra):
    q = {"latitude": ",".join(str(p[0]) for p in pts), "longitude": ",".join(str(p[1]) for p in pts),
         "hourly": hourly, "timezone": "GMT", "past_days": PAST_DAYS, "forecast_days": FORECAST_DAYS, **extra}
    if not hourly: del q["hourly"]
    if KEY: q["apikey"] = KEY
    url = f"{base}/v1/{path}?{urllib.parse.urlencode(q)}"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as r: j = json.load(r)
            return j if isinstance(j, list) else [j]   # a single point comes back as a bare object
        except Exception as e:
            print("retry", attempt, e, file=sys.stderr); time.sleep(2 ** attempt * 3)
    raise SystemExit("Open-Meteo unreachable; keeping the old forecast file")

def daily(pts_w, pts_m):
    """One row per NZ day for the weather bar. Marine fields are None after day 8."""
    f = pts_w[0]; m = pts_m[0] if pts_m else None
    d, h = f["daily"], f["hourly"]
    off = f["utc_offset_seconds"]; sign = "+" if off >= 0 else "-"
    tz = f"{sign}{abs(off)//3600:02d}:{abs(off)%3600//60:02d}"
    pres = {}
    for t, v in zip(h["time"], h["pressure_msl"]):
        if v is not None: pres.setdefault(t[:10], []).append(v)
    md = {t: i for i, t in enumerate(m["daily"]["time"])} if m else {}
    def pick(src, key, i):
        v = src["daily"][key][i] if src else None
        return None if v is None else round(v, 1)
    rows = []
    for i, day in enumerate(d["time"]):
        j = md.get(day)
        pv = pres.get(day)
        rows.append({"date": day, "wmax": round(d["wind_speed_10m_max"][i], 1), "gust": round(d["wind_gusts_10m_max"][i], 1),
                     "wdir": round(d["wind_direction_10m_dominant"][i]), "rain": round(d["precipitation_sum"][i], 1),
                     "prob": d["precipitation_probability_max"][i], "tmax": round(d["temperature_2m_max"][i], 1),
                     "tmin": round(d["temperature_2m_min"][i], 1), "pres": round(sum(pv) / len(pv)) if pv else None,
                     "wave": pick(m, "wave_height_max", j) if j is not None else None,
                     "period": pick(m, "wave_period_max", j) if j is not None else None})
    return tz, rows

def linz_tide_strip(tt, path):
    """Hourly tide height (m above mean sea level) from LINZ high and low water predictions for Omaha Bridge, joined with a cosine curve.
    Source: Toitu Te Whenua Land Information New Zealand, CC BY 4.0. Returns None for hours outside the table."""
    import json, bisect, math
    d = json.load(open(path))
    ex = [(datetime.strptime(t, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp(), h) for t, h in zip(d["times"], d["h"])]
    xs = [e[0] for e in ex]; out = []
    for t in tt:
        x = datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc).timestamp()
        i = bisect.bisect_right(xs, x) - 1
        if i < 0 or i + 1 >= len(ex): out.append(None); continue
        (x0, h0), (x1, h1) = ex[i], ex[i + 1]
        assert 3 * 3600 < x1 - x0 < 9.5 * 3600, "tide table gap"
        out.append(round(h0 + (h1 - h0) * (1 - math.cos(math.pi * (x - x0) / (x1 - x0))) / 2 - d["msl"], 2))
    return out


def build(w, s):
    t = w[0]["hourly"]["time"]
    for d in w:
        assert d["hourly"]["time"] == t, "hours do not line up"
        for k, v in d["hourly"].items():
            if k != "time": assert len(v) == len(t) and None not in v, f"gaps in {k}"
    for d in s:
        st = d["hourly"]["time"]
        assert st == t[:len(st)], "sea hours do not line up"
        v = d["hourly"]["sea_surface_temperature"]
        assert len(v) == len(st) and None not in v, "gaps in sea temperature"
    assert w[0]["hourly_units"]["wind_speed_10m"] == "kn"
    g = {}                                   # average sea points that came back at the same spot
    for d in s: g.setdefault((round(d["latitude"], 3), round(d["longitude"], 3)), []).append(d["hourly"]["sea_surface_temperature"])
    sea = [[lo, la, [round(sum(c) / len(c), 2) for c in zip(*v)]] for (la, lo), v in g.items()]
    for p in sea: p[2] += [p[2][-1]] * (len(t) - len(p[2]))   # repeat the last known value past the marine range
    wind = [[round(d["longitude"], 3), round(d["latitude"], 3), d["hourly"]["wind_speed_10m"], d["hourly"]["wind_direction_10m"],
             d["hourly"]["wind_gusts_10m"], d["hourly"]["precipitation"]] for d in w]
    sv = [x for p in wind for x in p[2]]; tv = [x for p in sea for x in p[2]]
    gv = [x for p in wind for x in p[4]]; rv = [x for p in wind for x in p[5]]
    assert 0 <= min(gv) and max(gv) < 150 and 0 <= min(rv) and max(rv) < 200, "gust/rain look wrong"
    assert 0 <= min(sv) and max(sv) < 120 and 0 < min(tv) and max(tv) < 35, "values look wrong"
    return {"start": t[0] + ":00Z", "n": len(t), "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "wind": wind, "sea": sea}

if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--from-files":
        w, s = json.load(open(sys.argv[2])), json.load(open(sys.argv[3]))
    else:
        host = "customer-" if KEY else ""
        w = call(f"https://{host}api.open-meteo.com", "forecast", WIND_PTS, "wind_speed_10m,wind_direction_10m,wind_gusts_10m,precipitation", {"wind_speed_unit": "kn"})
        s = call(f"https://{host}marine-api.open-meteo.com", "marine", SEA_PTS, "sea_surface_temperature", {"cell_selection": "sea", "forecast_days": SEA_DAYS})
    fc = build(w, s)
    if not (len(sys.argv) == 4 and sys.argv[1] == "--from-files"):
        try:   # the weather bar is optional: if this part fails the map layers still update
            wx = call(f"https://{host}api.open-meteo.com", "forecast", [CENTRE], "pressure_msl", {"wind_speed_unit": "kn", "timezone": "Pacific/Auckland",
                  "daily": "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,precipitation_sum,precipitation_probability_max,temperature_2m_max,temperature_2m_min"} | {"forecast_days": BAR_DAYS, "past_days": 0})
            mr = call(f"https://{host}marine-api.open-meteo.com", "marine", [CENTRE], "", {"timezone": "Pacific/Auckland", "daily": "wave_height_max,wave_period_max",
                  "cell_selection": "sea"} | {"forecast_days": MARINE_DAYS, "past_days": 0})
            fc["dailyTz"], fc["daily"] = daily(wx, mr)
        except BaseException as e:
            print("weather bar skipped:", e, file=sys.stderr)
        try:   # official LINZ predictions first (Omaha Bridge, 2026 and 2027)
            import os
            lt = linz_tide_strip(w[0]["hourly"]["time"], os.path.join(os.path.dirname(os.path.abspath(__file__)), "omaha_bridge_tides.json"))
            if sum(v is not None for v in lt) > 0.9 * len(lt):
                fc["tide"] = lt; fc["tideSrc"] = "LINZ Omaha Bridge"
        except BaseException as e:
            print("LINZ tide table skipped:", e, file=sys.stderr)
        try:   # Manukau Harbour entrance tide: LINZ Onehunga predictions shifted to Paratutae Island with the Nautical Almanac secondary-port offsets
            import os
            lt2 = linz_tide_strip(w[0]["hourly"]["time"], os.path.join(os.path.dirname(os.path.abspath(__file__)), "manukau_entrance_tides.json"))
            if sum(v is not None for v in lt2) > 0.9 * len(lt2):
                fc["tide2"] = lt2; fc["tide2Src"] = "LINZ Onehunga, shifted to Paratutae Island"
        except BaseException as e:
            print("Manukau tide table skipped:", e, file=sys.stderr)
        try:   # tide height strip (Open-Meteo marine model, about 8 km, not for navigation)
            if "tideSrc" in fc: raise StopIteration
            tm = call(f"https://{host}marine-api.open-meteo.com", "marine", [CENTRE], "sea_level_height_msl", {"cell_selection": "sea", "forecast_days": SEA_DAYS, "past_days": HIST_DAYS})[0]["hourly"]
            idx = {t: i for i, t in enumerate(tm["time"])}
            tt = w[0]["hourly"]["time"]
            fc["tide"] = [None if (t not in idx or tm["sea_level_height_msl"][idx[t]] is None) else round(tm["sea_level_height_msl"][idx[t]], 2) for t in tt]
            try:   # days beyond the model: extend with a tide pattern fitted to the model's own past and forecast
                ep = lambda t: datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc).timestamp() / 3600
                pairs = [(ep(t), v) for t, v in zip(tm["time"], tm["sea_level_height_msl"]) if v is not None]
                last = pairs[-1][0]; rms = holdout_rms(pairs, 8 * 24)
                print("tide holdout rms (m):", round(rms, 3), file=sys.stderr)
                assert rms < 0.15, "tide pattern does not reproduce the model well enough"
                coef = harmonic_fit(pairs)
                first_pred = None
                for k, t in enumerate(tt):
                    if fc["tide"][k] is None and ep(t) > last:
                        fc["tide"][k] = round(harmonic_eval(coef, ep(t)), 2)
                        if first_pred is None: first_pred = k
                if first_pred is not None: fc["tidePredFrom"] = first_pred
            except BaseException as e:
                print("tide extension skipped:", e, file=sys.stderr)
        except BaseException as e:
            if not isinstance(e, StopIteration): print("tide strip skipped:", e, file=sys.stderr)
        try:   # tidal and ocean currents (Open-Meteo marine, MeteoFrance SMOC about 8 km, not for navigation)
            cm = call(f"https://{host}marine-api.open-meteo.com", "marine", SEA_PTS, "ocean_current_velocity,ocean_current_direction", {"cell_selection": "sea", "forecast_days": SEA_DAYS})
            tt = w[0]["hourly"]["time"]; seen = {}; cur = []
            for d in cm:
                key = (round(d["latitude"], 3), round(d["longitude"], 3))
                if key in seen: continue
                seen[key] = 1
                assert d["hourly_units"]["ocean_current_velocity"] == "km/h", "current unit changed"
                h = d["hourly"]; ix = {t: i for i, t in enumerate(h["time"])}
                sp, dr = [], []
                for t in tt:
                    i = ix.get(t)
                    v = None if i is None else h["ocean_current_velocity"][i]
                    a = None if i is None else h["ocean_current_direction"][i]
                    ok = v is not None and a is not None
                    sp.append(round(v / 1.852, 2) if ok else None); dr.append(round(a) if ok else None)
                cur.append([key[1], key[0], sp, dr])
            good = [x for p in cur for x in p[2] if x is not None]
            assert good and 0 <= min(good) and max(good) < 12, "current values look wrong"
            fc["cur"] = cur
        except BaseException as e:
            print("current lines skipped:", e, file=sys.stderr)
    tmp = OUT + ".tmp"; json.dump(fc, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, OUT)
    print("wrote", OUT, fc["n"], "hours,", len(fc["wind"]), "wind pts,", len(fc["sea"]), "sea pts")
