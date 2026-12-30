/* Open-Meteo, 4 locations in one request. See weather.py for the snapshot format. */
async function loadSky(start, az) {
  "use strict";
  const hour = 3600000;
  const jst = 9 * hour;
  // Treat the API's local calendar labels as UTC for date arithmetic only.
  const base = Date.parse(start + "T00:00:00Z");
  const stamp = (h) => new Date(base + h * hour).toISOString().slice(0, 16);
  if (typeof start !== "string" || !Number.isFinite(base) || stamp(0).slice(0, 10) !== start) {
    throw new Error("予報の開始日が正しくありません。");
  }
  if (!Number.isFinite(az)) throw new Error("日没方位が正しくありません。");

  const rad = Math.PI / 180;
  const phi = 33.115 * rad;
  const lam = 139.782 * rad;
  const theta = (Number(az.toFixed(2)) % 360) * rad;
  const locations = [0, 20, 50, 100].map((distance) => {
    const arc = distance / 6371;
    const lat = Math.asin(
      Math.sin(phi) * Math.cos(arc) + Math.cos(phi) * Math.sin(arc) * Math.cos(theta),
    );
    const lon =
      lam +
      Math.atan2(
        Math.sin(theta) * Math.sin(arc) * Math.cos(phi),
        Math.cos(arc) - Math.sin(phi) * Math.sin(lat),
      );
    return { lat: Number((lat / rad).toFixed(5)), lon: Number((lon / rad).toFixed(5)) };
  });

  const sources = { JMA: "jma_seamless", GFS: "gfs_seamless", ECMWF: "ecmwf_ifs025" };
  const fields = {
    low: ["cloud_cover_low", "%"],
    mid: ["cloud_cover_mid", "%"],
    high: ["cloud_cover_high", "%"],
    cover: ["cloud_cover", "%"],
    rain: ["precipitation", "mm"],
    temp: ["temperature_2m", "°C"],
    rh: ["relative_humidity_2m", "%"],
    dew: ["dew_point_2m", "°C"],
    vis: ["visibility", "m"],
    wind: ["wind_speed_10m", "m/s"],
  };
  const query = new URLSearchParams({
    latitude: locations.map((p) => p.lat).join(","),
    longitude: locations.map((p) => p.lon).join(","),
    cell_selection: "nearest",
    elevation: locations.map(() => "nan").join(","),
    hourly: Object.values(fields)
      .map(([key]) => key)
      .join(","),
    models: Object.values(sources).join(","),
    start_date: start,
    end_date: stamp(7 * 24).slice(0, 10),
    timezone: "Asia/Tokyo",
    wind_speed_unit: "ms",
  });

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 20000);
  let rows;
  try {
    const response = await fetch("https://api.open-meteo.com/v1/forecast?" + query, {
      signal: controller.signal,
      credentials: "omit",
      referrerPolicy: "no-referrer",
    });
    if (!response.ok) throw new Error("予報の取得に失敗しました（HTTP " + response.status + "）。");
    rows = await response.json();
  } catch (error) {
    if (controller.signal.aborted) throw new Error("予報の取得がタイムアウトしました。");
    throw error;
  } finally {
    clearTimeout(timer);
  }
  const retrieved = new Date(Date.now() + jst).toISOString().slice(0, 19) + "+09:00";
  if (!Array.isArray(rows) || rows.length !== locations.length) {
    throw new Error("予報の地点数が一致しません。");
  }

  function normalize(field, unit, value) {
    if (!Number.isFinite(value)) return null;
    if (unit === "%" && (value < 0 || value > 100)) return null;
    if (["rain", "vis", "wind"].includes(field) && value < 0) return null;
    return field === "vis" ? value / 1000 : value;
  }

  const times = Array.from({ length: 8 * 24 }, (_, i) => stamp(i));
  const models = { JMA: [], GFS: [], ECMWF: [] };
  for (const [i, row] of rows.entries()) {
    // The response reports a nearby grid centre, not the exact query point.
    if (
      !row ||
      (row.location_id ?? 0) !== i ||
      !Number.isFinite(row.latitude) ||
      !Number.isFinite(row.longitude) ||
      Math.abs(row.latitude - locations[i].lat) > 0.5 ||
      Math.abs(row.longitude - locations[i].lon) > 0.5
    ) {
      throw new Error("予報の地点を照合できません。");
    }
    const timesInRow = row.hourly?.time;
    if (
      row.utc_offset_seconds !== 32400 ||
      !Array.isArray(timesInRow) ||
      timesInRow.length !== times.length ||
      times.some((t, n) => t !== timesInRow[n])
    ) {
      throw new Error("予報の対象日時が一致しません。");
    }
    for (const [model, id] of Object.entries(sources)) {
      const site = Object.fromEntries(times.map((t) => [t, {}]));
      for (const [label, [param, unit]] of Object.entries(fields)) {
        const key = param + "_" + id;
        const values = row.hourly[key];
        // Unsupported visibility is all-null and typically has "undefined" units.
        if (
          !Array.isArray(values) ||
          values.length !== times.length ||
          (row.hourly_units?.[key] !== unit && values.some((v) => v !== null))
        ) {
          throw new Error(model + " の予報形式を確認できません。");
        }
        values.forEach((value, n) => {
          site[times[n]][label] = normalize(label, unit, value);
        });
      }
      models[model].push(site);
    }
  }
  return { retrieved, locations, models };
}
