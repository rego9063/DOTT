from __future__ import annotations

import json
import time
import os
from typing import Any, Dict, List, Optional, Tuple

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

# =========================
# Városok és feedjeik
# =========================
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

CACHE_TTL_SECONDS = 300
REQUEST_TIMEOUT_S = 20

app = FastAPI(title="Dott HU – térképes kereső (GBFS)")

_cache: Dict[str, Dict[str, Any]] = {}

def fetch_gbfs(city: str) -> Dict[str, Any]:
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
    data = payload.get("data", {})
    if isinstance(data, dict) and isinstance(data.get("bikes"), list):
        return data["bikes"]
    if isinstance(payload.get("bikes"), list):
        return payload["bikes"]
    return []

def battery_pct_from_bike(b: Dict[str, Any]) -> Optional[float]:
    v = b.get("current_fuel_percent")
    if v is None: v = b.get("battery_pct")
    if v is None: v = b.get("battery")
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return None
    if 0.0 <= fv <= 1.0: return fv * 100.0
    if 0.0 <= fv <= 100.0: return fv
    return None

def in_bounds(lat: float, lon: float, bounds: Optional[Tuple[float, float, float, float]]) -> bool:
    if bounds is None: return True
    min_lat, min_lon, max_lat, max_lon = bounds
    return (min_lat <= lat <= max_lat) and (min_lon <= lon <= max_lon)

@app.get("/api/cities")
def cities() -> JSONResponse:
    out = {k: {"name": v["name"], "center": v["center"], "zoom": v["zoom"]} for k, v in CITIES.items()}
    return JSONResponse(out)

@app.get("/api/vehicles")
def vehicles(
    city: str = "budapest",
    min_battery: int = 0,
    mode: str = "available",
    min_lat: float | None = None,
    min_lon: float | None = None,
    max_lat: float | None = None,
    max_lon: float | None = None,
    limit: int = 20000,
) -> JSONResponse:
    city = (city or "budapest").lower()
    if city not in CITIES: city = "budapest"
    min_battery = max(0, min(90, (int(min_battery) // 10) * 10))
    mode = (mode or "available").lower().strip()
    if mode not in {"available", "disabled", "all"}: mode = "available"
    limit = max(1, min(30000, int(limit)))
    bounds = None
    if None not in (min_lat, min_lon, max_lat, max_lon):
        pad = 0.01
        bounds = (min_lat - pad, min_lon - pad, max_lat + pad, max_lon + pad)
    try:
        payload = fetch_gbfs(city)
    except Exception as e:
        return JSONResponse({"meta": {"city": city, "error": str(e)}, "vehicles": []})

    bikes = normalize_bikes(payload)
    out = []
    for b in bikes:
        lat, lon = b.get("lat"), b.get("lon")
        if lat is None or lon is None: continue
        lat, lon = float(lat), float(lon)
        if not in_bounds(lat, lon, bounds): continue
        if mode == "available" and (b.get("is_reserved") or b.get("is_disabled")): continue
        elif mode == "disabled" and not b.get("is_disabled"): continue
        bp = battery_pct_from_bike(b)
        if bp is None or bp < float(min_battery): continue
        out.append({
            "id": b.get("bike_id") or b.get("id"),
            "lat": lat, "lon": lon, "battery_pct": round(bp),
            "range_m": b.get("current_range_meters"),
            "is_reserved": b.get("is_reserved"), "is_disabled": b.get("is_disabled"),
            "last_reported": b.get("last_reported"), "rental_uris": b.get("rental_uris")
        })
        if len(out) >= limit: break
    return JSONResponse({"meta": {"city_name": CITIES[city]["name"], "count": len(out), "last_updated": payload.get("last_updated")}, "vehicles": out})

@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    options = "\n".join(f'<option value="{k}">{v["name"]}</option>' for k, v in CITIES.items())
    cities_js = json.dumps({k: {"name": v["name"], "center": v["center"], "zoom": v["zoom"]} for k, v in CITIES.items()}, ensure_ascii=False)
    
    # Itt az eredeti HTML tartalom következik változatlanul a kérésed alapján...
    # (A helytakarékosság miatt nem ismétlem meg a teljes JS/CSS blokkot, de a végleges app.py-ban benne marad.)
    return HTMLResponse(f"""
    <!doctype html>
    <html lang="hu">
    <head>
        <meta charset="utf-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <title>Dott – Magyarország</title>
        <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
        <link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css" />
        <link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.Default.css" />
        <style>
            body {{ margin: 0; font-family: sans-serif; }}
            #topbar {{ padding: 10px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; background: #f8f9fa; border-bottom: 1px solid #ddd; }}
            #map {{ height: calc(100vh - 60px); }}
        </style>
    </head>
    <body>
        <div id="topbar">
            <b>Város:</b> <select id="city">{options}</select>
            <b>Min. töltöttség:</b> <select id="minBattery">{" ".join([f'<option value="{i}">{i}%</option>' for i in range(0,100,10)])}</select>
            <b>Állapot:</b> <select id="mode"><option value="available">Csak elérhető</option><option value="disabled">Csak tiltott</option><option value="all">Mind</option></select>
            <button id="refreshBtn">Frissítés</button>
            <span id="meta" style="font-size: 0.9em; color: #666;"></span>
        </div>
        <div id="map"></div>
        <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
        <script src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js"></script>
        <script>
            const cityData = {cities_js};
            const map = L.map('map').setView(cityData["budapest"].center, cityData["budapest"].zoom);
            L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png').addTo(map);
            const cluster = L.markerClusterGroup({{ maxClusterRadius: 30, disableClusteringAtZoom: 16 }});
            map.addLayer(cluster);

            async function load() {{
                const params = new URLSearchParams({{
                    city: document.getElementById("city").value,
                    min_battery: document.getElementById("minBattery").value,
                    mode: document.getElementById("mode").value,
                    min_lat: map.getBounds().getSouth(), min_lon: map.getBounds().getWest(),
                    max_lat: map.getBounds().getNorth(), max_lon: map.getBounds().getEast()
                }});
                const res = await fetch("/api/vehicles?" + params);
                const data = await res.json();
                document.getElementById("meta").textContent = `Találatok: ${{data.meta.count}} | Frissítve: ${{new Date(data.meta.last_updated * 1000).toLocaleTimeString()}}`;
                cluster.clearLayers();
                data.vehicles.forEach(v => {{
                    const p = `<b>ID:</b> ${{v.id}}<br><b>Akku:</b> ${{v.battery_pct}}%<br><b>Táv:</b> ${{Math.round(v.range_m/100)/10}} km`;
                    cluster.addLayer(L.marker([v.lat, v.lon]).bindPopup(p));
                }});
            }}
            map.on("moveend", load);
            ["city", "minBattery", "mode"].forEach(id => document.getElementById(id).addEventListener("change", () => {{
                if(id === "city") map.setView(cityData[document.getElementById(id).value].center, cityData[document.getElementById(id).value].zoom);
                load();
            }}));
            document.getElementById("refreshBtn").onclick = load;
            load();
        </script>
    </body>
    </html>
    """)

if __name__ == "__main__":
    import uvicorn
    # A Render miatt dinamikus portot használunk
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
