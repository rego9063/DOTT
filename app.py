from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

# =========================
# Városok és feedjeik
# =========================
# Ha valamelyik 404-et ad, csak a slugot módosítsd itt.
CITIES: Dict[str, Dict[str, Any]] = {
    "budapest": {
        "name": "Budapest",
        "url": "https://gbfs.api.ridedott.com/public/v2/budapest/free_bike_status.json",
        "center": (47.4979, 19.0402),
        "zoom": 12,
    },
    "miskolc": {
        "name": "Miskolc",
        "url": "https://gbfs.api.ridedott.com/public/v2/miskolc/free_bike_status.json",
        "center": (48.1030, 20.7784),
        "zoom": 13,
    },
    "gyor": {
        "name": "Győr",
        "url": "https://gbfs.api.ridedott.com/public/v2/gyor/free_bike_status.json",
        "center": (47.6875, 17.6504),
        "zoom": 13,
    },
    "dunaujvaros": {
        "name": "Dunaújváros",
        "url": "https://gbfs.api.ridedott.com/public/v2/dunaujvaros/free_bike_status.json",
        "center": (46.9619, 18.9355),
        "zoom": 13,
    },
    "godollo": {
        "name": "Gödöllő",
        "url": "https://gbfs.api.ridedott.com/public/v2/godollo/free_bike_status.json",
        "center": (47.5966, 19.3555),
        "zoom": 13,
    },
    "papa": {
        "name": "Pápa",
        "url": "https://gbfs.api.ridedott.com/public/v2/papa/free_bike_status.json",
        "center": (47.3300, 17.4670),
        "zoom": 13,
    },
    "hatvan": {
        "name": "Hatvan",
        "url": "https://gbfs.api.ridedott.com/public/v2/hatvan/free_bike_status.json",
        "center": (47.6667, 19.6833),
        "zoom": 13,
    },
    "siofok": {
        "name": "Siófok",
        "url": "https://gbfs.api.ridedott.com/public/v2/siofok/free_bike_status.json",
        "center": (46.9090, 18.0540),
        "zoom": 13,
    },
}

CACHE_TTL_SECONDS = 300  # 5 perc
REQUEST_TIMEOUT_S = 20

app = FastAPI(title="Dott HU – térképes kereső (GBFS)")

# cache city -> {"ts": float, "data": dict}
_cache: Dict[str, Dict[str, Any]] = {}


# =========================
# Debug/version (hogy biztosan ezt futtatod)
# =========================
@app.get("/api/version")
def version() -> JSONResponse:
    return JSONResponse({"build": "TYPEFILTER_OK_v2", "file": __file__})


# =========================
# Helpers
# =========================
def fetch_gbfs(city: str) -> Dict[str, Any]:
    """Fetch GBFS with per-city in-memory cache."""
    city = (city or "budapest").lower()
    if city not in CITIES:
        city = "budapest"

    now = time.time()
    if city in _cache and (now - _cache[city]["ts"]) < CACHE_TTL_SECONDS:
        return _cache[city]["data"]

    url = CITIES[city]["url"]
    r = requests.get(
        url,
        timeout=REQUEST_TIMEOUT_S,
        headers={
            "User-Agent": "HobbyScooterFinder/1.0 (+local dev)",
            "Accept": "application/json",
        },
    )
    r.raise_for_status()
    data = r.json()
    _cache[city] = {"ts": now, "data": data}
    return data


def normalize_bikes(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    GBFS v2 tipikusan:
      { "last_updated": ..., "ttl": ..., "version": "...", "data": { "bikes": [...] } }
    """
    data = payload.get("data", {})
    if isinstance(data, dict) and isinstance(data.get("bikes"), list):
        return data["bikes"]
    if isinstance(payload.get("bikes"), list):
        return payload["bikes"]
    return []


def battery_pct_from_bike(b: Dict[str, Any]) -> Optional[float]:
    """
    Dott feedben jellemző: current_fuel_percent (0..1).
    """
    v = b.get("current_fuel_percent")
    if v is None:
        v = b.get("battery_pct")
    if v is None:
        v = b.get("battery")

    try:
        fv = float(v)
    except (TypeError, ValueError):
        return None

    if 0.0 <= fv <= 1.0:
        return fv * 100.0
    if 0.0 <= fv <= 100.0:
        return fv
    return None


def detect_scooter_type(b: Dict[str, Any]) -> str:
    """
    Heurisztika generációra (HU megfigyelés):
      - new: ~27–30 km 100%-on
      - old: ~37–41 km 100%-on

    max_range_m = current_range_meters / current_fuel_percent
    """
    r = b.get("current_range_meters")
    fuel = b.get("current_fuel_percent")
    try:
        r = float(r)
        fuel = float(fuel)
        if fuel <= 0:
            return "unknown"
        max_range_m = r / fuel

        # Küszöbök (kicsit "lazák", hogy bírják a zajt)
        if max_range_m >= 35000:
            return "old"
        if max_range_m >= 20000:
            return "new"
    except (TypeError, ValueError):
        pass
    return "unknown"


def in_bounds(lat: float, lon: float, bounds: Optional[Tuple[float, float, float, float]]) -> bool:
    if bounds is None:
        return True
    min_lat, min_lon, max_lat, max_lon = bounds
    return (min_lat <= lat <= max_lat) and (min_lon <= lon <= max_lon)


# =========================
# API
# =========================
@app.get("/api/cities")
def cities() -> JSONResponse:
    out = {
        k: {
            "name": v["name"],
            "center": v["center"],
            "zoom": v["zoom"],
        }
        for k, v in CITIES.items()
    }
    return JSONResponse(out)


@app.get("/api/vehicles")
def vehicles(
    city: str = "budapest",
    min_battery: int = 0,          # 0..90, 10-es lépés
    mode: str = "available",       # "available" | "disabled" | "all"
    type_filter: str = "all",      # "all" | "new" | "old" | "unknown"
    # viewport bounds (opcionális)
    min_lat: float | None = None,
    min_lon: float | None = None,
    max_lat: float | None = None,
    max_lon: float | None = None,
    limit: int = 20000,
) -> JSONResponse:
    city = (city or "budapest").lower()
    if city not in CITIES:
        city = "budapest"

    # 10-es lépcső
    min_battery = max(0, min(90, int(min_battery)))
    min_battery = (min_battery // 10) * 10

    mode = (mode or "available").lower().strip()
    if mode not in {"available", "disabled", "all"}:
        mode = "available"

    type_filter = (type_filter or "all").lower().strip()
    if type_filter not in {"all", "new", "old", "unknown"}:
        type_filter = "all"

    limit = max(1, min(30000, int(limit)))

    bounds = None
    if None not in (min_lat, min_lon, max_lat, max_lon):
        # kis padding, hogy ne villogjon map drag közben
        pad = 0.01
        bounds = (min_lat - pad, min_lon - pad, max_lat + pad, max_lon + pad)

    try:
        payload = fetch_gbfs(city)
    except Exception as e:
        return JSONResponse(
            {
                "meta": {
                    "city": city,
                    "city_name": CITIES[city]["name"],
                    "error": str(e),
                    "source": CITIES[city]["url"],
                },
                "vehicles": [],
            },
            status_code=200,
        )

    bikes = normalize_bikes(payload)

    out = []
    for b in bikes:
        lat = b.get("lat")
        lon = b.get("lon")
        if lat is None or lon is None:
            continue
        lat = float(lat)
        lon = float(lon)

        if not in_bounds(lat, lon, bounds):
            continue

        # állapot szűrés
        if mode == "available":
            if b.get("is_reserved") is True:
                continue
            if b.get("is_disabled") is True:
                continue
        elif mode == "disabled":
            if b.get("is_disabled") is not True:
                continue
        # mode == "all" -> nincs extra szűrés

        bp = battery_pct_from_bike(b)
        if bp is None or bp + 1e-9 < float(min_battery):
            continue

        stype = detect_scooter_type(b)
        if type_filter != "all" and stype != type_filter:
            continue

        out.append(
            {
                "id": b.get("bike_id") or b.get("vehicle_id") or b.get("id"),
                "lat": lat,
                "lon": lon,
                "battery_pct": round(bp),
                "range_m": b.get("current_range_meters"),
                "is_reserved": b.get("is_reserved"),
                "is_disabled": b.get("is_disabled"),
                "last_reported": b.get("last_reported"),
                "rental_uris": b.get("rental_uris"),
                # több Dott feed variáns miatt:
                "vehicle_type": b.get("vehicle_type") or b.get("vehicle_type_id"),
                "type": stype,
            }
        )

        if len(out) >= limit:
            break

    meta = {
        "city": city,
        "city_name": CITIES[city]["name"],
        "count": len(out),
        "min_battery": min_battery,
        "mode": mode,
        "type_filter": type_filter,
        "source": CITIES[city]["url"],
        "cached_for_s": CACHE_TTL_SECONDS,
        "last_updated": payload.get("last_updated"),
        "ttl": payload.get("ttl"),
        "version": payload.get("version"),
        "bounds_filter": bounds is not None,
    }
    return JSONResponse({"meta": meta, "vehicles": out})


# =========================
# Frontend
# =========================
@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    options = "\n".join(
        f'<option value="{k}">{v["name"]}</option>' for k, v in CITIES.items()
    )
    cities_js = json.dumps(
        {k: {"name": v["name"], "center": v["center"], "zoom": v["zoom"]} for k, v in CITIES.items()},
        ensure_ascii=False,
    )

    html = f"""
<!doctype html>
<html lang="hu">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Dott – Magyarország térképes kereső</title>

  <link rel="stylesheet"
        href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
        crossorigin="" />

  <link rel="stylesheet"
        href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css"
        crossorigin="" />
  <link rel="stylesheet"
        href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.Default.css"
        crossorigin="" />

  <style>
    body {{ margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
    #topbar {{ padding: 10px 12px; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; border-bottom: 1px solid #eee; }}
    #map {{ height: calc(100vh - 64px); }}
    select {{ padding: 6px 8px; }}
    button {{ padding: 6px 10px; cursor: pointer; }}
    .meta {{ color: #555; font-size: 14px; }}
    .hint {{ color:#666; font-size: 13px; }}
  </style>
</head>
<body>
  <div id="topbar">
    <label><b>Város:</b>
      <select id="city">{options}</select>
    </label>

    <label><b>Min. töltöttség:</b>
      <select id="minBattery">
        <option value="0">0%</option>
        <option value="10">10%</option>
        <option value="20">20%</option>
        <option value="30">30%</option>
        <option value="40">40%</option>
        <option value="50">50%</option>
        <option value="60">60%</option>
        <option value="70">70%</option>
        <option value="80">80%</option>
        <option value="90">90%</option>
      </select>
    </label>

    <label><b>Állapot:</b>
      <select id="mode">
        <option value="available">csak elérhető</option>
        <option value="disabled">csak tiltott</option>
        <option value="all">mind</option>
      </select>
    </label>

    <label><b>Típus:</b>
      <select id="typeFilter">
        <option value="all">összes</option>
        <option value="new">új (≈29 km)</option>
        <option value="old">régi (≈41 km)</option>
        <option value="unknown">ismeretlen</option>
      </select>
    </label>

    <button id="refreshBtn">Frissítés</button>
    <span class="hint">Cluster kevésbé érzékeny (ritkábban von össze) + csak látható terület.</span>

    <span class="meta" id="meta"></span>
  </div>

  <div id="map"></div>

  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" crossorigin=""></script>
  <script src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js" crossorigin=""></script>

  <script>
    const cityData = {cities_js};

    const map = L.map('map').setView(cityData["budapest"].center, cityData["budapest"].zoom);
    L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap'
    }}).addTo(map);

    // Kevésbé "érzékeny" clustering:
    const cluster = L.markerClusterGroup({{
      chunkedLoading: true,
      chunkInterval: 50,
      chunkDelay: 25,

      maxClusterRadius: 30,
      disableClusteringAtZoom: 16,

      spiderfyOnMaxZoom: true,
      showCoverageOnHover: false,
    }});
    map.addLayer(cluster);

    let lastReqId = 0;

    function fmtDateFromUnix(ts) {{
      if (!ts) return "-";
      try {{ return new Date(ts * 1000).toLocaleString(); }} catch {{ return "-"; }}
    }}

    function kmFromMeters(m) {{
      if (m === null || m === undefined) return "-";
      const km = Math.round((m / 1000) * 10) / 10;
      return `${{km}} km`;
    }}

    async function loadVehicles() {{
      const reqId = ++lastReqId;

      const city = document.getElementById("city").value;
      const minBattery = document.getElementById("minBattery").value;
      const mode = document.getElementById("mode").value;
      const typeFilter = document.getElementById("typeFilter").value;

      const b = map.getBounds();
      const params = new URLSearchParams({{
        city: city,
        min_battery: minBattery,
        mode: mode,
        type_filter: typeFilter,
        min_lat: b.getSouth(),
        min_lon: b.getWest(),
        max_lat: b.getNorth(),
        max_lon: b.getEast(),
        limit: "20000"
      }});

      const res = await fetch("/api/vehicles?" + params.toString());
      const data = await res.json();

      if (reqId !== lastReqId) return;

      const metaEl = document.getElementById("meta");

      if (data.meta && data.meta.error) {{
        metaEl.textContent = `Hiba (${{data.meta.city_name || city}}): ${{data.meta.error}}`;
        cluster.clearLayers();
        return;
      }}

      const lu = data.meta.last_updated ? fmtDateFromUnix(data.meta.last_updated) : "?";
      metaEl.textContent =
        `Város: ${{data.meta.city_name}} | Találatok: ${{data.meta.count}} | Min: ${{data.meta.min_battery}}% | Mód: ${{data.meta.mode}} | Típus: ${{data.meta.type_filter}} | last_updated: ${{lu}}`;

      cluster.clearLayers();

      for (const v of data.vehicles) {{
        const popup = `
          <div style="min-width: 240px">
            <div><b>ID:</b> ${{v.id ?? "-"}}</div>
            <div><b>Típus (új/régi):</b> ${{v.type ?? "-"}}</div>
            <div><b>Töltöttség:</b> ${{v.battery_pct}}%</div>
            <div><b>Hatótáv:</b> ${{kmFromMeters(v.range_m)}}</div>
            <div><b>Vehicle type:</b> ${{v.vehicle_type ?? "-"}}</div>
            <div><b>Reserved:</b> ${{v.is_reserved}}</div>
            <div><b>Disabled:</b> ${{v.is_disabled}}</div>
            <div><b>Last reported:</b> ${{fmtDateFromUnix(v.last_reported)}}</div>
            ${{v.rental_uris && v.rental_uris.android ? `<div style="margin-top:6px"><a href="${{v.rental_uris.android}}" target="_blank" rel="noopener">Megnyitás (Android link)</a></div>` : ""}}
          </div>
        `;
        cluster.addLayer(L.marker([v.lat, v.lon]).bindPopup(popup));
      }}
    }}

    let moveTimer = null;
    map.on("moveend", () => {{
      clearTimeout(moveTimer);
      moveTimer = setTimeout(loadVehicles, 250);
    }});

    document.getElementById("refreshBtn").addEventListener("click", loadVehicles);
    document.getElementById("minBattery").addEventListener("change", loadVehicles);
    document.getElementById("mode").addEventListener("change", loadVehicles);
    document.getElementById("typeFilter").addEventListener("change", loadVehicles);

    document.getElementById("city").addEventListener("change", (e) => {{
      const c = cityData[e.target.value];
      map.setView(c.center, c.zoom);
      loadVehicles();
    }});

    document.getElementById("city").value = "budapest";
    loadVehicles();
    setInterval(loadVehicles, 300000);
  </script>
</body>
</html>
"""
    return HTMLResponse(html)


if __name__ == "__main__":
    import uvicorn
    # Indítás: python dott2.py
    uvicorn.run(app, host="127.0.0.1", port=8001, reload=False)
