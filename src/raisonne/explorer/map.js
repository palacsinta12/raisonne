/* Explorer map: where the works were painted, and where they hang now.
   Base map: OpenFreeMap vector tiles (OpenStreetMap data), restyled here; images load from their sources. */
(() => {
  "use strict";
  const DATA = window.MODERNISME || {};
  const PLACES = DATA.places || [];
  const STYLE_URL = "https://tiles.openfreemap.org/styles/positron";
  let HOME = [2.17, 41.39];               // the overview's centre: the collection's busiest place (set below)
  const $ = s => document.querySelector(s);
  const TIER = { excellent: 0, good: 1, basic: 2 };

  const PALETTE = {
    dark: { land: "#211c15", land2: "#272118", water: "#090d10", river: "#1a2a33", road: "#2a241b", boundary: "#5f4d31",
      label: "#a4937a", major: "#e2cfa6", halo: "#1a1611", wlabel: "#476272", relief: .5, rb: [.04, .6], arc: "#e3b56c" },
    light: { land: "#f1e7d1", land2: "#eadfc6", water: "#b7cbc6", river: "#9fb8b1", road: "#dfd0b2", boundary: "#a58a66",
      label: "#7b6850", major: "#45362a", halo: "#efe5d0", wlabel: "#6f8a84", relief: .42, rb: [.38, 1], arc: "#b4532a" },
  };
  const DASH = [[0, 4, 3], [.5, 4, 2.5], [1, 4, 2], [1.5, 4, 1.5], [2, 4, 1], [2.5, 4, .5], [3, 4, 0], [0, .5, 3, 3.5],
    [0, 1, 3, 3], [0, 1.5, 3, 2.5], [0, 2, 3, 2], [0, 2.5, 3, 1.5], [0, 3, 3, 1], [0, 3.5, 3, .5]];

  let map = null, baseStyle = null, ready = false, introDone = false;
  let lens = "made", list = [], groups = [], markers = [], selection = null, pendingSelect = null, animateIn = true;
  let dashStep = 0, dashTimer = 0, framed = "";   // framed: the places the camera last framed

  const MX = () => window.MX;
  const esc = s => MX().esc(s);
  const theme = () => document.documentElement.dataset.theme === "light" ? "light" : "dark";
  const small = th => th.replace(/width=\d+/, "width=250");   // a standard Commons thumbnail width
  const km = (a, b) => {
    const r = Math.PI / 180, x = (b[0] - a[0]) * r * Math.cos((a[1] + b[1]) * r / 2), y = (b[1] - a[1]) * r;
    return Math.hypot(x, y) * 6371;
  };
  const ll = p => [p.lon, p.lat];
  const counterpartKey = () => lens === "made" ? "ph" : "pm";

  // ---------- base map style: OpenFreeMap positron, recoloured as old paper / ink and gold ----------
  function restyle(base, t) {
    const P = PALETTE[t], s = JSON.parse(JSON.stringify(base)), layers = [];
    const drop = /highway-name|shield|airport|aeroway|railway|tunnel|pier|highway_path|highway_minor|building|label_other|landuse_residential|ice_shelf|glacier/;
    for (const l of s.layers) {
      const id = l.id; l.paint = l.paint || {}; l.layout = l.layout || {};
      if (drop.test(id)) continue;
      if (l.type === "background") l.paint["background-color"] = P.land;
      else if (id === "water") l.paint["fill-color"] = P.water;
      else if (l.type === "fill") { l.paint["fill-color"] = P.land2; l.paint["fill-opacity"] = .7; delete l.paint["fill-outline-color"]; }
      else if (id === "waterway") l.paint["line-color"] = P.river;
      else if (/boundary/.test(id)) { l.paint["line-color"] = P.boundary; l.paint["line-opacity"] = .55; }
      else if (l.type === "line") { l.paint["line-color"] = P.road; l.paint["line-opacity"] = .75; }
      else if (l.type === "symbol") {
        l.paint["text-color"] = /water/.test(id) ? P.wlabel : /country|capital|state/.test(id) ? P.major : P.label;
        l.paint["text-halo-color"] = P.halo; l.paint["text-halo-width"] = 1.3; l.paint["text-halo-blur"] = .6;
        if (/country/.test(id)) { l.layout["text-transform"] = "uppercase"; l.layout["text-letter-spacing"] = .3; }
      }
      layers.push(l);
      if (l.type === "background") layers.push({   // Natural Earth shaded relief, greyed: mountains under the paint
        id: "relief", type: "raster", source: "ne2_shaded",
        paint: { "raster-opacity": ["interpolate", ["linear"], ["zoom"], 2, P.relief, 7, P.relief * .7, 10, 0],
          "raster-saturation": -1, "raster-brightness-min": P.rb[0], "raster-brightness-max": P.rb[1], "raster-contrast": .15,
          "raster-fade-duration": 400 },
      });
    }
    s.layers = layers;
    return s;
  }
  function addOverlays() {
    if (map.getSource("arcs")) return;
    const P = PALETTE[theme()];
    map.addSource("arcs", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    map.addLayer({ id: "arcs-glow", type: "line", source: "arcs", layout: { "line-cap": "round" },
      paint: { "line-color": P.arc, "line-width": ["+", 4, ["*", 2, ["ln", ["get", "n"]]]], "line-opacity": .16, "line-blur": 4 } });
    map.addLayer({ id: "arcs", type: "line", source: "arcs", layout: { "line-cap": "round" },
      paint: { "line-color": P.arc, "line-width": ["+", 1.2, ["*", .7, ["ln", ["get", "n"]]]], "line-opacity": .9, "line-dasharray": DASH[0] } });
    map.addSource("route", { type: "geojson", data: { type: "FeatureCollection", features: [] }, lineMetrics: true });
    map.addLayer({ id: "route-glow", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": P.arc, "line-width": 9, "line-opacity": .18, "line-blur": 6 } });
    map.addLayer({ id: "route", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": P.arc, "line-width": ["match", ["get", "n"], 2, 3, 2], "line-opacity": .95 } });
    if (journey) drawRoute();
  }

  // ---------- data ----------
  function rank(w) { return [w.img ? TIER[w.img.tier] ?? 3 : 9, w.yr || 9999]; }
  function sortWorks(ws) { return ws.slice().sort((a, b) => { const x = rank(a), y = rank(b); return x[0] - y[0] || x[1] - y[1]; }); }
  function computeGroups() {
    const key = lens === "made" ? "pm" : "ph", m = new Map();
    for (const w of list) {
      const i = w[key]; if (i === undefined || !PLACES[i]) continue;
      if (!m.has(i)) m.set(i, []); m.get(i).push(w);
    }
    groups = [...m].map(([i, ws]) => ({ idx: i, place: PLACES[i], works: sortWorks(ws) }));
  }

  // ---------- markers ----------
  const markerSize = n => Math.round(Math.min(96, 34 + 11 * Math.log2(n + 1)));
  function clusters() {   // greedy, biggest first: a place joins a marker its picture would overlap
    if (journey) return groups.map(g => ({ p: null, members: [g], n: g.works.length }));
    const pts = groups.map(g => ({ g, p: map.project(ll(g.place)) })).sort((a, b) => b.g.works.length - a.g.works.length);
    const out = [];
    for (const pt of pts) {
      const s = markerSize(pt.g.works.length);
      const c = out.find(c => Math.abs(c.p.x - pt.p.x) < (c.s + s) / 2 + 8 && Math.abs(c.p.y - pt.p.y) < (c.s + s) / 2 + 22);
      if (c) { c.members.push(pt.g); c.n += pt.g.works.length; c.s = markerSize(c.n); }
      else out.push({ p: pt.p, members: [pt.g], n: pt.g.works.length, s });
    }
    return out;
  }
  function markerHTML(c, i) {
    const works = c.members.flatMap(g => g.works), n = works.length, lead = c.members[0].place;
    const cities = new Set(c.members.map(g => g.place.c));
    const label = c.members.length === 1 ? lead.n : cities.size === 1 ? lead.c : `${c.members.length} places`;
    const size = markerSize(n);
    const thumbs = sortWorks(works).filter(w => w.img).slice(0, 3);
    let sel = selection && c.members.some(g => selection.some(s => s.idx === g.idx)) ? " on" : "";
    if (journey) {   // the current stop is lit, stops ahead are dimmed
      const now = journey.j.stops[journey.i].p, first = c.members[0].first;
      sel = c.members[0].idx === now ? " on" : first > journey.i ? " future" : " past";
    }
    const body = thumbs.length
      ? `<span class="mk-stack">${thumbs.map((w, k) => `<img src="${esc(small(w.img.th))}" alt="" loading="lazy" decoding="async" style="--k:${k}" onerror="this.remove()">`).reverse().join("")}</span>`
      : `<span class="mk-seal"><i>${n.toLocaleString()}</i></span>`;   // known only from records or archive photos
    return `<button class="mk${thumbs.length ? "" : " bare"}${sel}" style="--s:${size}px;--d:${animateIn ? Math.min(i * 35, 1400) : 0}ms"
      aria-label="${esc(label)}: ${n} works">${body}${thumbs.length ? `<span class="mk-count">${n.toLocaleString()}</span>` : ""}
      <span class="mk-label"><b>${esc(label)}</b>${c.members.length === 1 && lead.k === "holder" && lead.c ? `<small>${esc(lead.c)}</small>` : ""}</span><span class="mk-dot"></span></button>`;
  }
  function drawMarkers() {
    markers.forEach(m => m.remove()); markers = [];
    if (!map) return;
    clusters().forEach((c, i) => {
      const el = document.createElement("div");
      el.className = "mk-wrap"; el.innerHTML = markerHTML(c, i);
      el.firstElementChild.addEventListener("click", ev => {
        ev.stopPropagation();
        if (journey) { journey.playing = false; goStop(journey.j.stops.findIndex(s => s.p === c.members[0].idx)); return; }
        clickCluster(c);
      });
      el.addEventListener("mouseenter", () => el.style.zIndex = 5);
      el.addEventListener("mouseleave", () => el.style.zIndex = "");
      const lead = c.members[0].place;
      markers.push(new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat(ll(lead)).addTo(map));
    });
    animateIn = false;
  }
  function clickCluster(c) {
    if (c.members.length > 1) {
      const b = new maplibregl.LngLatBounds();
      c.members.forEach(g => b.extend(ll(g.place)));
      const span = km(b.getSouthWest().toArray(), b.getNorthEast().toArray());
      if (span > .6 && map.getZoom() < 15) { map.fitBounds(b, { padding: 140, maxZoom: 15.5, duration: 1600 }); return; }
    }
    select(c.members);
  }

  // ---------- selection: drawer, arcs, camera ----------
  function counterparts(sel) {
    const key = counterpartKey(), m = new Map();
    for (const g of sel) for (const w of g.works) {
      const j = w[key]; if (j === undefined || !PLACES[j] || j === g.idx) continue;
      const k = g.idx + ":" + j;
      if (!m.has(k)) m.set(k, { from: g.place, to: PLACES[j], j, n: 0 }); m.get(k).n++;
    }
    return [...m.values()].sort((a, b) => b.n - a.n);
  }
  function arc(a, b, n) {
    const [x0, y0] = ll(a), [x1, y1] = ll(b), dx = x1 - x0, dy = y1 - y0, d = Math.hypot(dx, dy) || 1;
    const bend = Math.min(.28, .12 + d / 200), cx = (x0 + x1) / 2 - dy * bend, cy = (y0 + y1) / 2 + dx * bend;
    const pts = [];
    for (let i = 0; i <= 64; i++) { const t = i / 64, u = 1 - t;
      pts.push([u * u * x0 + 2 * u * t * cx + t * t * x1, u * u * y0 + 2 * u * t * cy + t * t * y1]); }
    return { type: "Feature", properties: { n }, geometry: { type: "LineString", coordinates: pts } };
  }
  function drawArcs() {
    const src = map?.getSource("arcs"); if (!src) return;
    const routes = selection ? counterparts(selection) : [];
    src.setData({ type: "FeatureCollection", features: routes.map(r => arc(r.from, r.to, r.n)) });
    cancelAnimationFrame(dashTimer);
    if (!routes.length || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let last = 0;
    const tick = t => {
      if (t - last > 70) { last = t; dashStep = (dashStep + 1) % DASH.length;
        if (map.getLayer("arcs")) map.setPaintProperty("arcs", "line-dasharray", DASH[dashStep]); }
      dashTimer = requestAnimationFrame(tick);
    };
    dashTimer = requestAnimationFrame(tick);
  }
  function drawerPadding() {
    const wide = innerWidth > 900;
    return { top: 170, bottom: wide ? 70 : innerHeight * .55, left: wide ? 90 : 40, right: wide ? 480 : 40 };
  }
  function select(sel, fly = true) {
    selection = sel;
    const works = sel.flatMap(g => g.works);
    MX().setSequence(works.filter(w => w.img).concat(works.filter(w => !w.img)));
    renderDrawer(sel, works);
    drawMarkers(); drawArcs();
    if (!fly) return;
    const routes = counterparts(sel), b = new maplibregl.LngLatBounds();
    sel.forEach(g => b.extend(ll(g.place)));
    routes.forEach(r => b.extend(ll(r.to)));
    const single = routes.length === 0 && sel.length === 1;
    if (single) map.flyTo({ center: ll(sel[0].place), zoom: Math.max(map.getZoom(), sel[0].place.k === "holder" ? 12.5 : 9),
      padding: drawerPadding(), speed: .9, curve: 1.5, essential: true });
    else map.fitBounds(b, { padding: drawerPadding(), maxZoom: 12, duration: 2200, essential: true });
  }
  function closeDrawer() {
    const d = $("#mapdrawer");
    if (!selection && !d.classList.contains("on")) return false;   // also the journey list and a stop's works
    const hadPlace = !!selection;
    selection = null; d.classList.remove("on"); delete d.dataset.key;
    if (journey) { const s = journey.j.stops[journey.i], ws = stopWorks(s); MX().setSequence(ws.filter(w => w.img)); return true; }
    if (hadPlace) { drawMarkers(); drawArcs(); }
    MX().setSequence(list.filter(w => w.img));
    return true;
  }
  function span(ws) {
    const ys = ws.map(w => w.yr).filter(Boolean);
    return ys.length ? (Math.min(...ys) === Math.max(...ys) ? `${ys[0]}` : `${Math.min(...ys)}–${Math.max(...ys)}`) : "";
  }
  function renderDrawer(sel, works) {
    const lead = sel[0].place, A = window.MODERNISME.artists;
    const title = sel.length === 1 ? lead.n : new Set(sel.map(g => g.place.c)).size === 1 ? lead.c : `${sel.length} places`;
    const byArtist = new Map(); works.forEach(w => byArtist.set(w.a, (byArtist.get(w.a) || 0) + 1));
    const seen = works.filter(w => w.img), unseen = works.filter(w => !w.img);
    const routes = counterparts(sel), toLens = lens === "made" ? "held" : "made";
    const routeHTML = routes.length ? `<h4>${lens === "made" ? "Where these hang now" : "Where these were painted"}</h4>
      <div class="md-routes">${routes.slice(0, 12).map(r => `<button class="md-route" data-goto="${r.j}" data-lens="${toLens}">
        <span>${esc(r.to.n)}${r.to.c && r.to.c !== r.to.n ? `<small>${esc(r.to.c)}</small>` : ""}</span><b>${r.n}</b></button>`).join("")}</div>` : "";
    const places = sel.length > 1 ? `<p class="md-sub">${sel.map(g => `${esc(g.place.n)} (${g.works.length})`).join(" · ")}</p>` : "";
    const src = [];
    if (sel.some(g => g.works.some(w => w.pms === "inventory")) && lens === "made")
      src.push("Places of the Biblioteca de Catalunya inventory come from its section titles (the works are known from archive photographs).");
    if (lens === "made" && sel.some(g => g.works.some(w => w.pms === "title")))
      src.push("Some places are read from the works' titles (\"Carrer d'Alforja\"): a good guess, not a record.");
    if (lens === "made" && sel.some(g => g.works.some(w => w.pms === "depicted")))
      src.push("Some works are placed where their subject is (Wikidata's \"depicts\"): likely, but not a record of where they were painted.");
    if (sel.some(g => g.place.llm)) src.push("The map position was written with AI help and has not been checked yet.");
    $("#mapdrawer").innerHTML = `<button class="icon md-close" id="md-close" aria-label="Close" title="Close (Esc)"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
      <div class="kicker">${lens === "made" ? "Painted here" : "Hangs here now"}${lead.c && lead.c !== title ? " · " + esc(lead.c) : ""}</div>
      <h2>${esc(title)}</h2>${places}
      <p class="md-meta"><b>${works.length.toLocaleString()}</b> ${works.length === 1 ? "work" : "works"}${span(works) ? ` · ${span(works)}` : ""}${seen.length < works.length ? ` · ${unseen.length} unseen` : ""}</p>
      <div class="md-artists">${[...byArtist].sort((a, b) => b[1] - a[1]).map(([a, n]) => `<span><i style="background:${A[a]?.color || "#888"}"></i>${esc(A[a]?.name || "?")} <small>${n}</small></span>`).join("")}</div>
      ${routeHTML}
      ${seen.length ? `<div class="md-grid">${seen.slice(0, 240).map(w => `<button class="md-tile" data-id="${esc(w.id)}" title="${esc(w.t)}, ${esc(MX().yearText(w))}">
        <img src="${esc(small(w.img.th))}" alt="" loading="lazy" decoding="async" style="aspect-ratio:${w.img.w}/${w.img.h}" onload="this.classList.add('ready')" onerror="this.closest('.md-tile').remove()">
        <span><b>${esc(w.t)}</b>${esc(MX().yearText(w))}</span></button>`).join("")}</div>` : ""}
      ${unseen.length ? `<h4>Known without a public image</h4><div class="md-list">${unseen.slice(0, 300).map(w => `<button data-id="${esc(w.id)}"><b>${esc(w.t)}</b><span>${esc(MX().yearText(w))}</span></button>`).join("")}</div>` : ""}
      ${src.length ? `<p class="md-src">${src.map(esc).join(" ")}</p>` : ""}`;
    const d = $("#mapdrawer"), key = lens + ":" + sel.map(g => g.idx).join(",");
    if (d.dataset.key !== key) d.scrollTop = 0;   // re-rendering the same place keeps its scroll position
    d.dataset.key = key; d.classList.add("on");
    $("#md-close").onclick = closeDrawer;
    d.querySelectorAll("[data-goto]").forEach(b => b.onclick = () => { pendingSelect = +b.dataset.goto; MX().setLens(b.dataset.lens); });
  }

  // ---------- journeys: the camera follows a route stop by stop, with a story card ----------
  const JOURNEYS = DATA.journeys || [];
  const BY_ID = new Map((DATA.works || []).map(w => [w.id, w]));
  let journey = null;   // { j, i, playing, timer }
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  function cover(j) { const w = BY_ID.get(j.cover); return w?.img ? small(w.img.th) : ((DATA.artists || [])[j.a]?.portrait || null); }
  function journeyCardHTML(j) {
    const c = cover(j), A = DATA.artists || [];
    return `<button class="jlist-card" data-journey="${esc(j.id)}">
      ${c ? `<img src="${esc(c)}" alt="" loading="lazy" onerror="this.remove()">` : `<span class="jlist-blank"></span>`}
      <span><b>${esc(j.title)}</b><small>${esc(j.subtitle || "")}</small>
      <em>${j.stops.length} stops${j.a >= 0 && A[j.a] ? ` · <i style="background:${A[j.a].color}"></i>${esc(A[j.a].name)}` : ""}</em></span></button>`;
  }
  function showJourneys() {
    if (journey) exitJourney(false);
    selection = null;
    const guided = JOURNEYS.filter(j => j.kind === "guided"), painters = JOURNEYS.filter(j => j.kind === "painter");
    $("#mapdrawer").innerHTML = `<button class="icon md-close" id="md-close" aria-label="Close" title="Close (Esc)"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
      <div class="kicker">Journeys</div><h2>Take a journey</h2>
      <p class="md-meta">Sit back: the map flies from place to place and tells the story, with the paintings made there.</p>
      ${guided.length ? `<h4>Guided</h4><div class="jlist">${guided.map(journeyCardHTML).join("")}</div>` : ""}
      ${painters.length ? `<h4>Follow a painter</h4><div class="jlist small">${painters.map(journeyCardHTML).join("")}</div>` : ""}`;
    const d = $("#mapdrawer"); d.dataset.key = "journeys"; d.scrollTop = 0; d.classList.add("on");
    $("#md-close").onclick = closeDrawer;
  }
  function journeyGroups(j) {
    const m = new Map();
    j.stops.forEach((s, k) => {
      if (!m.has(s.p)) m.set(s.p, { idx: s.p, place: PLACES[s.p], works: [], first: k });
      const g = m.get(s.p), have = new Set(g.works.map(w => w.id));
      s.w.forEach(id => { const w = BY_ID.get(id); if (w && !have.has(id)) g.works.push(w); });
    });
    return [...m.values()];
  }
  function startJourney(id) {
    const j = JOURNEYS.find(x => x.id === id);
    if (!j || !map) return false;
    if (selection || $("#mapdrawer").classList.contains("on")) { selection = null; $("#mapdrawer").classList.remove("on"); delete $("#mapdrawer").dataset.key; }
    journey = { j, i: 0, playing: !reduced(), timer: 0 };
    document.body.classList.add("journeying");
    groups = journeyGroups(j);
    animateIn = true;
    goStop(0);
    return true;
  }
  function exitJourney(fly = true) {
    if (!journey) return false;
    clearTimeout(journey.timer); journey = null;
    document.body.classList.remove("journeying");
    $("#jcard").classList.remove("on");
    map?.getSource("route")?.setData({ type: "FeatureCollection", features: [] });
    computeGroups(); updateHud(); drawMarkers();
    MX().setSequence(list.filter(w => w.img));
    if (fly) goHome(2200);
    return true;
  }
  function drawRoute() {
    const src = map?.getSource("route"); if (!src || !journey) return;
    const st = journey.j.stops, feats = [];
    for (let k = 1; k <= journey.i; k++) {
      const a = PLACES[st[k - 1].p], b = PLACES[st[k].p];
      if (a && b && a !== b) feats.push(arc(a, b, k === journey.i ? 2 : 1));
    }
    src.setData({ type: "FeatureCollection", features: feats });
  }
  function stopWorks(s) { return s.w.map(id => BY_ID.get(id)).filter(Boolean); }
  function goStop(i) {
    const J = journey; if (!J) return;
    clearTimeout(J.timer);
    J.i = Math.max(0, Math.min(i, J.j.stops.length - 1));
    const s = J.j.stops[J.i], p = PLACES[s.p], ws = stopWorks(s);
    MX().setSequence(ws.filter(w => w.img).concat(ws.filter(w => !w.img)));
    renderCard();
    drawMarkers(); drawRoute();
    const wide = innerWidth > 900;
    const zoom = s.zoom || (p.k === "holder" ? 12 : 8.6);
    map.flyTo({ center: ll(p), zoom, speed: reduced() ? 4 : .55, curve: 1.7, essential: true,
      padding: { top: 120, bottom: wide ? 60 : innerHeight * .5, left: wide ? 460 : 30, right: wide ? 60 : 30 } });
    if (J.playing) map.once("moveend", () => schedule());
  }
  function schedule() {
    const J = journey; if (!J || !J.playing) return;
    clearTimeout(J.timer);
    const s = J.j.stops[J.i];
    const dwell = 6500 + Math.min((s.text || "").length * 28, 7000);
    J.timer = setTimeout(function tick() {
      if (!journey || !journey.playing) return;
      if (!$("#viewer").hidden) { J.timer = setTimeout(tick, 1500); return; }   // wait while a painting is open
      if (J.i < J.j.stops.length - 1) goStop(J.i + 1); else { J.playing = false; renderCard(); }
    }, dwell);
  }
  function journeyStep(d) { if (!journey) return false; journey.playing = false; goStop(journey.i + d); return true; }
  function togglePlay() {
    if (!journey) return false;
    journey.playing = !journey.playing;
    if (journey.playing && journey.i === journey.j.stops.length - 1) { goStop(0); return true; }
    if (journey.playing) schedule(); else clearTimeout(journey.timer);
    renderCard(); return true;
  }
  function renderCard() {
    const J = journey, j = J.j, s = j.stops[J.i], ws = stopWorks(s), A = DATA.artists || [];
    const seen = ws.filter(w => w.img), last = J.i === j.stops.length - 1;
    const note = j.src === "llm"
      ? `Written with AI help from ${j.sources.length > 1 ? "these sources" : "this source"}; not checked by a person: ${j.sources.map(x => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>`).join(", ")}.`
      : "Generated from the catalog: where the painter's dated works were made, and Wikidata's places of birth, residence and death.";
    $("#jcard").innerHTML = `
      <div class="j-top"><div class="kicker">${j.a >= 0 && A[j.a] ? `<i style="background:${A[j.a].color}"></i>` : ""}${esc(j.title)}</div>
        <button class="icon j-x" data-j="exit" aria-label="End the journey" title="End the journey (Esc)"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button></div>
      <div class="j-progress">${j.stops.map((x, k) => `<button data-j="go" data-k="${k}" class="${k < J.i ? "done" : k === J.i ? "now" : ""}" title="${esc(x.title)}" aria-label="Stop ${k + 1}: ${esc(x.title)}"></button>`).join("")}</div>
      <div class="j-body" key="${J.i}">
        <div class="j-count">Stop ${J.i + 1} of ${j.stops.length}${s.years ? ` · ${esc(s.years)}` : ""}</div>
        <h2>${esc(s.title)}</h2>
        ${s.text ? `<p>${esc(s.text)}</p>` : ""}
        ${seen.length ? `<div class="j-strip">${seen.slice(0, 10).map(w => `<button class="j-thumb" data-id="${esc(w.id)}" title="${esc(w.t)}, ${esc(MX().yearText(w))}"><img src="${esc(small(w.img.th))}" alt="" loading="lazy" onerror="this.closest('.j-thumb').remove()"></button>`).join("")}</div>` : ""}
        ${ws.length ? `<button class="link j-all" data-j="place">${ws.length === 1 ? "1 work" : `All ${ws.length.toLocaleString()} works`} here${seen.length < ws.length ? ` (${ws.length - seen.length} without an image)` : ""} →</button>` : ""}
      </div>
      <div class="j-controls">
        <button class="icon solid" data-j="prev" aria-label="Previous stop" title="Previous (←)" ${J.i ? "" : "disabled"}><svg viewBox="0 0 24 24"><path d="m15 5-7 7 7 7"/></svg></button>
        <button class="j-play" data-j="play">${J.playing ? `<svg viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></svg>Pause` : last ? `<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 1 0 2.3-5.7M4 4v4h4"/></svg>Again` : `<svg viewBox="0 0 24 24"><path d="M7 5l12 7-12 7z"/></svg>Play`}</button>
        <button class="icon solid" data-j="next" aria-label="Next stop" title="Next (→)" ${last ? "disabled" : ""}><svg viewBox="0 0 24 24"><path d="m9 5 7 7-7 7"/></svg></button>
        <button class="j-play j-show" data-slideshow title="Play the journey's paintings full screen (p)"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3z"/></svg>Slideshow</button>
      </div>
      ${last && !J.playing ? `<p class="j-end">End of the journey. <button class="link" data-j="exit">Back to the map</button> · <button class="link" data-j="list">More journeys</button></p>` : ""}
      <p class="j-note">${note}</p>`;
    $("#jcard").classList.add("on");
  }
  function onCardClick(e) {
    const b = e.target.closest("[data-j]"); if (!b || !journey) return;
    const act = b.dataset.j;
    if (act === "exit") MX().setJourney(null);
    else if (act === "prev") journeyStep(-1);
    else if (act === "next") journeyStep(1);
    else if (act === "play") togglePlay();
    else if (act === "go") { journey.playing = false; goStop(+b.dataset.k); }
    else if (act === "list") { MX().setJourney(null); setTimeout(showJourneys, 50); }
    else if (act === "place") {
      const s = journey.j.stops[journey.i], g = groups.find(g => g.idx === s.p);
      journey.playing = false; clearTimeout(journey.timer); renderCard();
      if (g) { renderDrawer([{ ...g, works: stopWorks(s) }], stopWorks(s)); }
    }
  }

  // ---------- lifecycle ----------
  function homeBounds() {
    // Frame the busiest places that together hold about three quarters of the works shown, wherever they
    // are (Catalonia for Modernisme; Europe and the United States for Post-Impressionism's museums).
    const sorted = groups.slice().sort((a, b) => b.works.length - a.works.length);
    if (sorted[0] && !journey) HOME = ll(sorted[0].place);
    const total = sorted.reduce((s, g) => s + g.works.length, 0);
    const b = new maplibregl.LngLatBounds();
    let n = 0;
    for (const g of sorted) {
      if (n >= total * .75 && !b.isEmpty()) break;
      b.extend(ll(g.place)); n += g.works.length;
    }
    return b.isEmpty() ? null : b;
  }
  function goHome(duration = 1800) {
    framed = lens + ":" + groups.map(g => g.idx).sort((a, b) => a - b).join(",");
    const b = homeBounds();
    if (b) map.fitBounds(b, { padding: { top: 210, bottom: 70, left: 90, right: 90 }, maxZoom: 10, duration, essential: true });
    else map.flyTo({ center: HOME, zoom: 6, duration });
  }
  function updateHud() {
    const n = groups.reduce((s, g) => s + g.works.length, 0);
    document.querySelectorAll("#lens button").forEach(b => b.setAttribute("aria-selected", b.dataset.lens === lens));
    $("#mapnote").textContent = n
      ? `${n.toLocaleString()} of ${list.length.toLocaleString()} works ${lens === "made" ? "have a known place where they were painted" : "have a known home"} · ${groups.length} places`
      : list.length ? `None of these ${list.length.toLocaleString()} works has a known ${lens === "made" ? "place where it was painted" : "holder"} yet.` : "Nothing matches these filters.";
  }
  async function create() {
    const box = $("#map");
    if (!window.maplibregl) { box.innerHTML = `<p class="empty">The map library could not be loaded (offline?).</p>`; return; }
    try { baseStyle = baseStyle || await fetch(STYLE_URL).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }); }
    catch { box.innerHTML = `<p class="empty">The base map could not be loaded from OpenFreeMap (offline?).</p>`; return; }
    map = new maplibregl.Map({
      container: box, style: restyle(baseStyle, theme()), center: [6, 44], zoom: 2.4, minZoom: 1.6, maxZoom: 17,
      attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false, renderWorldCopies: true,
    });
    map.touchZoomRotate.disableRotation();
    map.on("style.load", () => {   // markers and the intro flight start as soon as the style is in, not after every tile
      addOverlays(); drawArcs();
      if (ready) return;
      ready = true;
      if (wantJourney && startJourney(wantJourney)) { introDone = true; return; }
      drawMarkers();
      if (!introDone) { introDone = true; setTimeout(() => goHome(4200), 300); }
    });
    map.on("zoomend", drawMarkers);
    map.on("click", () => closeDrawer());
    map.on("dragstart", () => { if (journey?.playing) { journey.playing = false; clearTimeout(journey.timer); renderCard(); } });
    new MutationObserver(() => map && map.setStyle(restyle(baseStyle, theme()), { diff: false }))
      .observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  let wantJourney = null;
  function render(works, newLens, journeyId = null) {
    $("#mapview").hidden = false;
    const lensChanged = newLens !== lens;
    lens = newLens; list = works; wantJourney = journeyId;
    if (journey && journey.j.id !== journeyId) exitJourney(!journeyId);
    if (journey) { map?.resize(); return; }   // filters do not change a running journey
    computeGroups(); updateHud();
    if (!map) { animateIn = true; create(); return; }
    map.resize();
    if (!ready) return;
    if (journeyId && startJourney(journeyId)) return;
    if (lensChanged) animateIn = true;
    if (pendingSelect !== null) {
      const g = groups.find(g => g.idx === pendingSelect); pendingSelect = null;
      if (g) { select([g]); return; }
    }
    if (selection) {   // keep the open place, with its works re-filtered
      const keep = groups.filter(g => selection.some(s => s.idx === g.idx));
      if (keep.length && !lensChanged) { select(keep, false); return; }
      closeDrawer();
    }
    drawMarkers(); drawArcs();
    const sig = lens + ":" + groups.map(g => g.idx).sort((a, b) => a - b).join(",");
    if (introDone && sig !== framed) goHome(2000);   // a new painter or filter: fly to frame its places
  }
  function hide() { $("#mapview").hidden = true; cancelAnimationFrame(dashTimer); if (journey) exitJourney(false); }

  document.addEventListener("DOMContentLoaded", () => {
    $("#lens")?.addEventListener("click", e => { const b = e.target.closest("[data-lens]"); if (b) MX().setLens(b.dataset.lens); });
    $("#map-home")?.addEventListener("click", () => { closeDrawer(); map && goHome(); });
    $("#map-journeys")?.addEventListener("click", showJourneys);
    $("#jcard")?.addEventListener("click", onCardClick);
    $("#mapdrawer")?.addEventListener("click", e => {
      const b = e.target.closest("[data-journey]"); if (b) MX().setJourney(b.dataset.journey);
    });
  });
  // The slideshow plays a journey (SPEC: Slideshow): every stop's works in order, with the stop's story and a
  // minimap. It asks for the plan here, and puts the map back on the stop it ended on.
  function journeyPlan() {
    if (!journey) return null;
    const j = journey.j, A = DATA.artists || [];
    return { id: j.id, title: j.title, color: j.a >= 0 && A[j.a] ? A[j.a].color : null, i: journey.i,
      stops: j.stops.map(s => ({ title: s.title, years: s.years, text: s.text, place: PLACES[s.p] || null, works: stopWorks(s) })) };
  }
  function syncStop(i) { if (journey && i >= 0 && i !== journey.i) { journey.playing = false; goStop(i); } }
  window.MXMap = { render, hide, closeDrawer, journeyStep, togglePlay, exitJourney: () => journey && (MX().setJourney(null), true),
    inJourney: () => !!journey, showJourneys, journeyPlan, syncStop };
})();
