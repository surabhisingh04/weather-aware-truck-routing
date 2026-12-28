import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import 'leaflet.heat'

const API = import.meta.env.VITE_API_URL || 'http://localhost:8000'
const ROUTE_COLORS = ['#2563eb', '#9333ea', '#ea580c']
const RISK_COLORS = { Low: '#22c55e', Moderate: '#eab308', High: '#f97316', Severe: '#ef4444', 'No Travel': '#7f1d1d' }

const fmtTime = (iso) => new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
const fmtDur = (min) => `${Math.floor(min / 60)}h ${min % 60}m`

export default function App() {
  const [form, setForm] = useState(() => {
    const d = new Date(Date.now() + 3600e3); d.setMinutes(0)
    return { origin: 'Chicago, IL', destination: 'St. Louis, MO',
             departure: d.toISOString().slice(0, 16), load_lb: 35000, sample_miles: 25 }
  })
  const [data, setData] = useState(null)
  const [selected, setSelected] = useState(0)
  const [heat, setHeat] = useState(null)
  const [showHeat, setShowHeat] = useState(true)
  const [hour, setHour] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const mapRef = useRef(null), layersRef = useRef(null), heatRef = useRef(null)

  useEffect(() => {
    const map = L.map('map').setView([39.5, -98.35], 4)
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      { attribution: '© OpenStreetMap contributors' }).addTo(map)
    layersRef.current = L.layerGroup().addTo(map)
    mapRef.current = map
    return () => map.remove()
  }, [])

  useEffect(() => {
    if (!playing) return
    const t = setInterval(() => setHour(h => (h + 1) % 49), 350)
    return () => clearInterval(t)
  }, [playing])

  // Draw routes + checkpoints
  useEffect(() => {
    if (!data || !mapRef.current) return
    const g = layersRef.current; g.clearLayers()
    const bounds = []
    data.routes.forEach((r, i) => {
      const isRec = r.id === data.recommended_route_id
      const line = L.polyline(r.geometry, {
        color: ROUTE_COLORS[i], weight: i === selected ? 7 : 4,
        opacity: i === selected ? 1 : 0.55, dashArray: isRec ? null : '1 0',
      }).addTo(g)
      line.bindTooltip(`${r.name}${isRec ? ' ★ recommended' : ''} · ${r.distance_mi} mi · ${fmtDur(r.duration_min)}`)
      line.on('click', () => setSelected(i))
      bounds.push(...r.geometry)
      if (i === selected) r.checkpoints.forEach(c => {
        L.circleMarker([c.lat, c.lon], { radius: 7, color: '#fff', weight: 2,
          fillColor: RISK_COLORS[c.risk], fillOpacity: 0.95 }).addTo(g)
          .bindPopup(`<b>${r.name} · mile ${c.mile}</b><br/>ETA ${fmtTime(c.eta)}<br/>
            Risk: <b>${c.risk}</b><br/>Wind ${c.weather.wind_mph} mph · Rain ${c.weather.rain_in_hr} in/hr · Snow ${c.weather.snow_in_hr} in/hr
            ${c.reasons.length ? `<br/>${c.reasons.join('<br/>')}` : ''}`)
      })
    })
    ;[data.origin, data.destination].forEach(p =>
      L.marker([p.lat, p.lon]).addTo(g).bindTooltip(p.label))
    mapRef.current.fitBounds(bounds, { padding: [30, 30] })
  }, [data, selected])

  // Heatmap layer for current slider hour (smooth via leaflet.heat blur)
  useEffect(() => {
    if (!mapRef.current) return
    if (heatRef.current) { mapRef.current.removeLayer(heatRef.current); heatRef.current = null }
    if (!heat || !showHeat) return
    const pts = heat.points
      .map(p => [p.lat, p.lon, Math.max(p.scores[hour], 0.15) / 4])
    heatRef.current = L.heatLayer(pts, { radius: 38, blur: 28, maxZoom: 8,
      gradient: { 0.1: '#22c55e', 0.35: '#eab308', 0.55: '#f97316', 0.8: '#ef4444', 1: '#7f1d1d' } })
      .addTo(mapRef.current)
  }, [heat, hour, showHeat, data])

  async function submit(e) {
    e.preventDefault(); setBusy(true); setError(''); setHeat(null); setHour(0)
    const departure = new Date(form.departure).toISOString()
    try {
      const res = await fetch(`${API}/api/routes/`, { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...form, departure, load_lb: Number(form.load_lb),
                               sample_miles: Number(form.sample_miles) }) })
      const json = await res.json()
      if (!res.ok) throw new Error(json.error || 'Request failed')
      setData(json); setSelected(json.recommended_route_id)
      const h = await fetch(`${API}/api/heatmap/`, { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ departure, load_lb: Number(form.load_lb),
                               geometries: json.routes.map(r => r.geometry) }) })
      if (h.ok) setHeat(await h.json())
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }

  const sel = data?.routes[selected]
  return (
    <div className="layout">
      <aside>
        <h1>🚚 Weather-Aware Truck Routing</h1>
        <p className="sub">3 routes · weather at your ETA every {form.sample_miles} miles · risk by load</p>
        <form onSubmit={submit}>
          <label>Origin<input required value={form.origin}
            onChange={e => setForm({ ...form, origin: e.target.value })} /></label>
          <label>Destination<input required value={form.destination}
            onChange={e => setForm({ ...form, destination: e.target.value })} /></label>
          <label>Departure<input required type="datetime-local" value={form.departure}
            onChange={e => setForm({ ...form, departure: e.target.value })} /></label>
          <label>Load weight (lb)<input required type="number" min="0" step="500" value={form.load_lb}
            onChange={e => setForm({ ...form, load_lb: e.target.value })} /></label>
          <label>Sample weather every
            <select value={form.sample_miles} onChange={e => setForm({ ...form, sample_miles: e.target.value })}>
              {[10, 25, 50].map(m => <option key={m} value={m}>{m} miles</option>)}
            </select></label>
          <button disabled={busy}>{busy ? 'Routing & checking weather…' : 'Find safest route'}</button>
        </form>
        {error && <p className="error">{error}</p>}
        {data?.warnings?.map((w, i) => <p key={i} className="warn">⚠ {w}</p>)}

        {data && <>
          <h2>Route options</h2>
          {data.routes.map((r, i) => (
            <button key={r.id} className={`card ${i === selected ? 'sel' : ''}`}
              style={{ borderLeftColor: ROUTE_COLORS[i] }} onClick={() => setSelected(i)}>
              <b>{r.name}{r.id === data.recommended_route_id ? ' ★ Recommended' : ''}</b>
              {r.source === 'fallback_generated' && <span className="tag">via-point variant</span>}
              <span>{r.distance_mi} mi · {fmtDur(r.duration_min)} · arrive {fmtTime(r.arrival)}</span>
              <span>Severe {r.summary.severe_miles} mi · High {r.summary.high_miles} mi ·
                No-travel {r.summary.no_travel_miles} mi · avg risk {r.summary.avg_risk} · max {r.summary.max_risk}</span>
            </button>))}
          <p className="sub">Ranked by: fewest severe miles → fewest high miles → lowest average risk → shortest time.</p>

          <h2>Weather heatmap (corridor)</h2>
          <label className="check"><input type="checkbox" checked={showHeat}
            onChange={e => setShowHeat(e.target.checked)} /> Show heatmap</label>
          {heat && <>
            <input type="range" min="0" max="48" value={hour} className="slider"
              onChange={e => setHour(Number(e.target.value))} />
            <div className="row"><span>+{hour}h · {fmtTime(heat.times[hour])}</span>
              <button type="button" onClick={() => setPlaying(p => !p)}>{playing ? '⏸ Pause' : '▶ Play'}</button></div>
          </>}
          <div className="legend">{Object.entries(RISK_COLORS).map(([k, v]) =>
            <span key={k}><i style={{ background: v }} />{k}</span>)}</div>

          {sel && <><h2>{sel.name} checkpoints</h2>
            <div className="cps">{sel.checkpoints.map((c, i) => (
              <div key={i} className="cp">
                <i style={{ background: RISK_COLORS[c.risk] }} />
                <span>mi {c.mile} · {fmtTime(c.eta)}</span>
                <b>{c.risk}</b>
                <small>{c.weather.wind_mph} mph · 🌧 {c.weather.rain_in_hr} · ❄ {c.weather.snow_in_hr} in/hr</small>
              </div>))}</div></>}
        </>}
      </aside>
      <main><div id="map" /></main>
    </div>
  )
}
