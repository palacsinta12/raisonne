/* Raisonné: wall, timeline, unseen works, map, and a deep-zoom viewer. */
(() => {
  "use strict";
  const DATA = window.MODERNISME || { artists: [], works: [] };
  const ARTISTS = DATA.artists;
  const WORKS = DATA.works;
  const COL = DATA.collection || { name: "Collection", title: "", description: "" };
  const BY_ID = new Map(WORKS.map(w => [w.id, w]));
  const PLACES = DATA.places || [];
  const COLS = window.MX_COLLECTIONS || [];             // every collection, from collections.js
  const CUR = window.MX_COLLECTION || COLS[0]?.id || null;
  const VIEWS = ["wall", "timeline", "unseen", "map"];
  // Which edition: the private one shows every image; the public one (site --public) withholds images of
  // works under copyright (`held`) and has a notice and a credits page. Same code, different data.
  const EDITION = window.MX_EDITION || { public: false };
  const $ = s => document.querySelector(s);
  const TIER_RANK = { excellent: 0, good: 1, basic: 2 };
  const BATCH = 60;

  const store = {
    get(k, d) { try { const v = localStorage.getItem("mx:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("mx:" + k, JSON.stringify(v)); } catch { /* private mode */ } },
  };

  const state = {
    artist: null, view: "wall", lens: "made", journey: null, q: "", from: null, to: null, museum: "", kind: "", hires: false, flagged: false,
    seed: store.get("seed", Math.floor(Math.random() * 1e9)), work: null,
  };
  let sequence = [];      // works in the current view's order (viewer prev/next)
  let pending = [];       // wall works not yet rendered
  let observer = null;
  let osd = null;

  // Image versions: a work with several images carries them all in `imgs` (default first). The version the
  // user picks is remembered in this browser and shown everywhere (wall, map, viewer).
  const PICKS = store.get("picks", {});
  WORKS.forEach(w => { if (!w.imgs) return;
    const i = w.imgs.findIndex(x => x.z === PICKS[w.id]); w.img = w.imgs[Math.max(i, 0)]; });

  // ---------- helpers ----------
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const artistOf = w => ARTISTS[w.a] || { name: "?", color: "#888" };
  const yearText = w => w.y || "undated";
  function rng(seed) {   // mulberry32
    return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  }
  function shuffled(list, seed) {
    const r = rng(seed), keyed = list.map(w => [w, r()]);
    keyed.sort((x, y) => (TIER_RANK[x[0].img?.tier] ?? 3) - (TIER_RANK[y[0].img?.tier] ?? 3) || x[1] - y[1]);
    return keyed.map(k => k[0]);
  }
  function toast(msg) {
    const t = $("#toast"); t.textContent = msg; t.classList.add("on");
    clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.remove("on"), 1800);
  }
  function linkLabel(kind, url) {
    const known = { lender_page: "Museum page", google_arts_culture: "Google Arts & Culture", wikidata: "Wikidata",
      archive_inventory: "Biblioteca de Catalunya inventory", exhibition_brochure: "Exhibition brochure" };
    if (kind === "catalogue_page") { try { return `Catalogue raisonné (${new URL(url).hostname.replace(/^www\./, "")})`; } catch { /* fall through */ } }
    if (kind === "lender_page") { try { return `Museum page (${new URL(url).hostname.replace(/^www\./, "")})`; } catch { /* fall through */ } }
    if (known[kind]) return known[kind];
    try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return "Link"; }
  }

  // ---------- routing (state lives in the URL hash) ----------
  function readHash() {
    const p = new URLSearchParams(location.hash.slice(1));
    const a = p.get("artist");
    state.artist = a !== null && ARTISTS[+a] ? +a : null;
    state.view = VIEWS.includes(p.get("view")) ? p.get("view") : "wall";
    state.lens = p.get("lens") === "held" ? "held" : "made";
    state.journey = state.view === "map" ? p.get("journey") : null;
    state.work = p.get("work");
  }
  function writeHash(replace = false) {
    const p = new URLSearchParams();
    if (CUR && COLS.length && CUR !== COLS[0].id) p.set("col", CUR);
    if (state.artist !== null) p.set("artist", state.artist);
    if (state.view !== "wall") p.set("view", state.view);
    if (state.view === "map" && state.lens !== "made") p.set("lens", state.lens);
    if (state.view === "map" && state.journey) p.set("journey", state.journey);
    if (state.work) p.set("work", state.work);
    const h = "#" + p.toString();
    if (h !== location.hash) (replace ? history.replaceState(null, "", h) : history.pushState(null, "", h));
  }

  // ---------- filtering ----------
  function matches(w) {
    if (state.artist !== null && w.a !== state.artist) return false;
    if (state.hires && !(w.img && (w.img.tier === "good" || w.img.tier === "excellent"))) return false;
    if (state.flagged && !w.flag) return false;
    if (state.museum && w.l !== state.museum) return false;
    if (state.kind ? w.k !== state.kind : w.k === "illustration") return false;  // illustrations only when chosen
    if (state.from && !(w.yr && w.yr >= state.from)) return false;
    if (state.to && !(w.yr && w.yr <= state.to)) return false;
    if (state.q) {
      const hay = [w.t, ...(w.alt || []), w.y, w.l, w.m, w.place, PLACES[w.pm]?.n, PLACES[w.ph]?.c, artistOf(w).name, w.desc, ...(w.subj || []), ...(w.gen || []),
        ...(w.mov || []), ...(w.mat || []), ...(w.cat || [])].join(" ").toLowerCase();
      if (!state.q.toLowerCase().split(/\s+/).every(term => hay.includes(term))) return false;
    }
    return true;
  }
  const filtered = () => WORKS.filter(matches);

  // ---------- header ----------
  function renderChips() {
    const all = `<button class="chip" data-artist="" aria-pressed="${state.artist === null}">All <small>${WORKS.length}</small></button>`;
    $("#artists").innerHTML = all + ARTISTS.map((a, i) =>
      `<button class="chip" data-artist="${i}" aria-pressed="${state.artist === i}"><span class="dot" style="background:${a.color}"></span>${esc(a.name)} <small>${a.count}</small></button>`).join("");
    document.querySelectorAll("#views button").forEach(b => b.setAttribute("aria-selected", b.dataset.view === state.view));
  }
  function fillMuseums() {
    const counts = new Map();
    WORKS.forEach(w => w.l && counts.set(w.l, (counts.get(w.l) || 0) + 1));
    const opts = [...counts].filter(([, n]) => n >= 3).sort((a, b) => b[1] - a[1]);
    $("#museum").innerHTML = `<option value="">Any</option>` + opts.map(([m, n]) => `<option value="${esc(m)}">${esc(m)} (${n})</option>`).join("");
  }

  // ---------- hero ----------
  function histogram(works, artist) {
    const years = works.map(w => w.yr).filter(Boolean);
    if (!years.length) return "";
    const lo = artist.span ? artist.span[0] : Math.min(...years), hi = artist.span ? artist.span[1] : Math.max(...years);
    const counts = {}; years.forEach(y => counts[y] = (counts[y] || 0) + 1);
    const max = Math.max(...Object.values(counts)), n = hi - lo + 1, bw = 100 / n;
    const bars = [];
    for (let y = lo; y <= hi; y++) {
      const c = counts[y] || 0; if (!c) continue;
      const h = Math.max(3, 60 * c / max), on = state.from === y && state.to === y ? " on" : "";
      bars.push(`<rect class="${on}" data-year="${y}" x="${(y - lo) * bw}%" y="${64 - h}" width="${Math.max(bw - .4, .6)}%" height="${h}"><title>${y}: ${c}</title></rect>`);
    }
    return `<svg class="hist" viewBox="0 0 100 64" preserveAspectRatio="none" aria-label="Works per year">${bars.join("")}</svg>
      <div class="hist-axis"><span>${lo}</span><span>works per year · click a bar</span><span>${hi}</span></div>`;
  }
  function renderHero() {
    const hero = $("#hero");
    if (state.artist === null) {
      const total = WORKS.length, withImg = WORKS.filter(w => w.img).length;
      hero.innerHTML = `<div class="intro">
        <div class="kicker">${esc(COL.name)} · ${total.toLocaleString()} works · ${withImg.toLocaleString()} to look at</div>
        <h1>${esc(COL.title || COL.name)}</h1>
        <p>${esc(COL.description || "")}</p>
        <div class="intro-actions"><button class="cta" data-view="map"><svg viewBox="0 0 24 24"><path d="M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2zM9 4v14M15 6v14"/></svg>Explore the map</button>
          ${JOURNEYS.some(j => j.kind === "guided") ? `<button class="cta ghost" id="cta-journeys"><svg viewBox="0 0 24 24"><circle cx="5" cy="18" r="2"/><circle cx="19" cy="6" r="2"/><path d="M7 18c6 0 3-12 10-12"/></svg>Take a journey</button>` : ""}
          <button class="cta ghost" data-slideshow><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>Slideshow</button></div>
        <div class="artist-cards">${ARTISTS.map((a, i) => `<button class="artist-card" data-artist="${i}">
          ${a.portrait ? `<img src="${esc(a.portrait)}" alt="" loading="lazy">` : `<img alt="">`}
          <div><strong>${esc(a.name)}</strong><span>${a.born || "?"}–${a.died || "?"} · ${a.count} works</span></div></button>`).join("")}</div>
        ${journeyCards()}${otherCollections()}</div>`;
      return;
    }
    const a = ARTISTS[state.artist], works = WORKS.filter(w => w.a === state.artist);
    const life = [a.born && `${a.born}${a.born_in ? ", " + a.born_in : ""}`, a.died && `${a.died}${a.died_in ? ", " + a.died_in : ""}`].filter(Boolean).join(" – ");
    const bio = a.bio ? `<p class="bio clamp" id="bio">${esc(a.bio.text)}</p>
        <div class="attribution"><button class="link" id="bio-more">Read more</button> · From <a href="${esc(a.bio.url)}" target="_blank" rel="noopener">Wikipedia</a>, ${esc(a.bio.license)}</div>`
      : `<p class="bio">${esc(a.description || "")}</p>`;
    hero.innerHTML = `<div class="artist-hero">
      ${a.portrait ? `<img class="portrait" src="${esc(a.portrait)}" alt="Portrait of ${esc(a.name)}">` : `<div class="portrait"></div>`}
      <div><div class="kicker">${esc((a.movements || []).slice(0, 2).join(" · ") || "Painter")}</div>
        <h1>${esc(a.label || a.name)}</h1><p class="facts">${esc(life)}</p>${bio}</div>
      ${artistJourneys(state.artist)}
      <div class="stats"><div class="stat-row">
        <div class="stat"><b>${a.count}</b><span>works known</span></div>
        <div class="stat"><b>${a.with_image}</b><span>with an image</span></div>
        ${a.span ? `<div class="stat"><b>${a.span[0]}–${String(a.span[1]).slice(2)}</b><span>dated works</span></div>` : ""}
      </div>${histogram(works, a)}</div></div>`;
  }

  // ---------- collections ----------
  function goCollection(id) {
    location.hash = id === COLS[0]?.id ? "" : "col=" + encodeURIComponent(id);
    location.reload();
  }
  function renderColpick() {
    const btn = $("#colpick"), menu = $("#colmenu");
    if (COLS.length < 2) return;
    btn.hidden = false;
    btn.innerHTML = `${esc(COL.name)}<svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>`;
    menu.innerHTML = COLS.map(c => `<button role="menuitem" data-col="${esc(c.id)}" aria-current="${c.id === CUR}">
      ${c.cover ? `<img src="${esc(c.cover)}" alt="" loading="lazy" onerror="this.remove()">` : "<span></span>"}
      <span><b>${esc(c.name)}</b><small>${c.works.toLocaleString()} works · ${esc(c.artists.slice(0, 3).join(", "))}${c.artists.length > 3 ? "…" : ""}</small></span></button>`).join("");
    btn.onclick = e => { e.stopPropagation(); menu.hidden = !menu.hidden; btn.setAttribute("aria-expanded", !menu.hidden); };
    menu.onclick = e => { const b = e.target.closest("[data-col]"); if (b && b.dataset.col !== CUR) goCollection(b.dataset.col); };
    document.addEventListener("click", e => { if (!e.target.closest(".colpick-wrap")) { menu.hidden = true; btn.setAttribute("aria-expanded", "false"); } });
  }
  function otherCollections() {
    const others = COLS.filter(c => c.id !== CUR);
    if (!others.length) return "";
    return `<div class="journeys-row"><div class="kicker">Also in the explorer</div>
      <div class="jcards">${others.map(c => `<button class="jcard-home" data-col="${esc(c.id)}">
        ${c.cover ? `<img src="${esc(c.cover)}" alt="" loading="lazy" onerror="this.remove()">` : ""}<span><small>${c.works.toLocaleString()} works</small><b>${esc(c.name)}</b></span></button>`).join("")}</div></div>`;
  }

  // ---------- journeys (played on the map by map.js) ----------
  const JOURNEYS = DATA.journeys || [];
  function journeyCover(j) { const w = BY_ID.get(j.cover); return w?.img ? w.img.th : (ARTISTS[j.a]?.portrait || null); }
  function journeyCards() {
    const guided = JOURNEYS.filter(j => j.kind === "guided");
    if (!guided.length) return "";
    return `<div class="journeys-row"><div class="kicker">Journeys · let the map tell the story</div>
      <div class="jcards">${guided.map(j => { const c = journeyCover(j); return `<button class="jcard-home" data-journey="${esc(j.id)}">
        ${c ? `<img src="${esc(c)}" alt="" loading="lazy" onerror="this.remove()">` : ""}<span><small>${j.stops.length} stops</small><b>${esc(j.title)}</b></span></button>`; }).join("")}</div></div>`;
  }
  function artistJourneys(i) {
    const js = JOURNEYS.filter(j => j.a === i);
    return `<div class="artist-journeys">${js.map(j => `<button class="journey-btn" data-journey="${esc(j.id)}">
      <svg viewBox="0 0 24 24"><circle cx="5" cy="18" r="2"/><circle cx="19" cy="6" r="2"/><path d="M7 18c6 0 3-12 10-12"/></svg>${esc(j.kind === "painter" ? "Follow on the map" : j.title)}</button>`).join("")}
      <button class="journey-btn" data-slideshow><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>Slideshow</button></div>`;
  }

  // ---------- views ----------
  function tileHTML(w) {
    const r = w.img.w && w.img.h ? `style="aspect-ratio:${w.img.w}/${w.img.h}"` : "";
    return `<button class="tile" data-id="${esc(w.id)}" aria-label="${esc(w.t)}, ${esc(yearText(w))}">
      <img ${r} src="${esc(w.img.th)}" alt="" loading="lazy" decoding="async" onload="this.classList.add('ready')" onerror="this.closest('.tile').remove()">
      ${w.flag ? `<span class="flag" title="Identified with AI help"></span>` : ""}
      <span class="cap"><b>${esc(w.t)}</b><span>${state.artist === null ? esc(artistOf(w).name) + " · " : ""}${esc(yearText(w))}</span></span></button>`;
  }
  function renderWall(list) {
    const withImg = shuffled(list.filter(w => w.img), state.seed);
    sequence = withImg;
    const main = $("#content");
    if (!withImg.length) { main.innerHTML = `<p class="empty">Nothing to show with these filters.</p>`; return; }
    main.innerHTML = `<div class="wall" id="wall"></div><div class="sentinel" id="sentinel"></div>`;
    pending = withImg.slice();
    appendBatch();
    observer?.disconnect();
    observer = new IntersectionObserver(es => es.some(e => e.isIntersecting) && appendBatch(), { rootMargin: "1200px" });
    observer.observe($("#sentinel"));
  }
  function appendBatch() {
    const wall = $("#wall"); if (!wall || !pending.length) return;
    wall.insertAdjacentHTML("beforeend", pending.splice(0, BATCH).map(tileHTML).join(""));
  }
  function renderTimeline(list) {
    const dated = list.filter(w => w.yr).sort((a, b) => a.yr - b.yr || (a.img ? 0 : 1) - (b.img ? 0 : 1));
    const undated = list.filter(w => !w.yr);
    sequence = [...dated, ...undated];
    const groups = new Map();
    dated.forEach(w => { if (!groups.has(w.yr)) groups.set(w.yr, []); groups.get(w.yr).push(w); });
    const row = (label, ws) => {
      const seen = ws.filter(w => w.img).length;
      return `<section class="year"><h3>${label}<small>${ws.length} works${seen < ws.length ? ` · ${ws.length - seen} unseen` : ""}</small></h3>
        <div class="strip">${ws.slice(0, 80).map(w => w.img ? tileHTML(w).replace('class="tile"', 'class="tile"') :
          `<button class="tile text" data-id="${esc(w.id)}"><b>${esc(w.t)}</b><span>${esc(w.l || artistOf(w).name)}</span></button>`).join("")}</div></section>`;
    };
    $("#content").innerHTML = (groups.size ? [...groups].map(([y, ws]) => row(y, ws)).join("") : "") +
      (undated.length ? row("Undated", undated) : "") || `<p class="empty">Nothing to show with these filters.</p>`;
  }
  function renderUnseen(list) {
    const unseen = list.filter(w => !w.img).sort((a, b) => (a.yr || 9999) - (b.yr || 9999));
    sequence = unseen;
    $("#content").innerHTML = `<p class="unseen-intro">${unseen.length.toLocaleString()} works are known but have no public image yet: private collections, archive photographs, museum pages that can only be linked. Each one is a lead.</p>
      <div class="cards">${unseen.map(w => `<button class="card" data-id="${esc(w.id)}">
        ${w.flag ? `<span class="flag" title="Identified with AI help"></span>` : ""}
        <span>${state.artist === null ? esc(artistOf(w).name) + " · " : ""}${esc(yearText(w))}</span>
        <b>${esc(w.t)}</b><span class="owner">${esc(w.l || "")}</span></button>`).join("")}</div>`;
  }
  function renderMap(list) {
    sequence = list.filter(w => w.img);
    $("#content").innerHTML = "";
    if (window.MXMap) MXMap.render(list, state.lens, state.journey);
  }
  function render(resetScroll = true) {
    const onMap = state.view === "map";
    document.body.classList.toggle("mapmode", onMap);
    document.documentElement.style.setProperty("--bar-h", $(".bar").offsetHeight + "px");
    if (!onMap) window.MXMap?.hide();
    renderChips(); renderHero();
    const list = filtered();
    $("#count").textContent = `${list.length.toLocaleString()} works match`;
    ({ wall: renderWall, timeline: renderTimeline, unseen: renderUnseen, map: renderMap })[state.view](list);
    if (resetScroll) window.scrollTo({ top: 0 });
  }

  // ---------- viewer ----------
  function ensureOSD() {
    if (osd || !window.OpenSeadragon) return osd;
    osd = OpenSeadragon({
      element: $("#osd"), showNavigationControl: false, animationTime: 0.7, springStiffness: 8,
      maxZoomPixelRatio: 2.5, visibilityRatio: 0.6, gestureSettingsMouse: { clickToZoom: false, dblClickToZoom: true },
      immediateRender: true, blendTime: 0.3,
    });
    osd.addHandler("open", opened);
    osd.addHandler("open-failed", e => openFailed(e));
    // the user takes over: the pan & zoom drift stops
    ["canvas-press", "canvas-scroll", "canvas-drag", "canvas-pinch"].forEach(ev => osd.addHandler(ev, () => stopKenBurns()));
    return osd;
  }
  function openWork(id, push = true) {
    const w = BY_ID.get(id); if (!w) return;
    state.work = id; if (push) writeHash();
    const v = $("#viewer"); v.hidden = false; document.body.style.overflow = "hidden";
    const idx = sequence.findIndex(x => x.id === id);
    $("#pos").textContent = idx >= 0 ? `${idx + 1} / ${sequence.length}` : "";
    $("#prev").hidden = $("#next").hidden = idx < 0 || sequence.length < 2;
    $("#download").hidden = !w.img; closeDownload();
    if (w.img) showImage(w);
    else {
      $("#viewer-bg").style.backgroundImage = "none";
      $("#versions").hidden = true;
      $("#osd").hidden = true; $("#loading").hidden = true; $("#noimage").hidden = false;
      $("#noimage").innerHTML = `<div><b>${esc(w.t)}</b><span>${w.held ? esc(heldText(w.held)) : "No public image is known for this work yet."}</span></div>`;
    }
    renderVersions(w);
    renderPanel(w);
    if (show) setPanel(false, false);   // a slideshow hides the details without changing the saved choice
    else setPanel(store.get("panel", true));
  }
  // What the viewer is opening: the zoom image first, then (if that fails) the thumbnail, then a message.
  // A version that cannot be loaded must never leave the previous version on screen (SPEC: image versions).
  // Every request is known by the exact URL asked for (`opening.url`): a success or failure that arrives
  // for any other URL is a stale answer to an earlier request (a quick click on another version or work)
  // and is ignored; a stale image that did land on screen is replaced by the chosen one. A source that has
  // not answered within OPEN_TIMEOUT counts as failed, so a slideshow never stalls on it.
  const OPEN_TIMEOUT = 25000;
  let opening = null, openTimer = null;
  const urlOf = src => (src && typeof src === "object" ? src.url : src) || null;
  function request(url) {
    opening.url = url;
    clearTimeout(openTimer);
    openTimer = setTimeout(() => { if (opening?.url === url) openFailed({ timeout: true }); }, OPEN_TIMEOUT);
    osd.open({ type: "image", url });
  }
  function showImage(w) {
    $("#viewer-bg").style.backgroundImage = `url("${w.img.th}")`;
    $("#osd").hidden = false; $("#noimage").hidden = true; $("#loading").hidden = false;
    const viewer = ensureOSD();
    if (!viewer) { $("#loading").hidden = true; toast("Zoom library not loaded (offline?)."); return; }
    stopKenBurns();
    viewer.close();   // the old version leaves the screen at once, even if the new one never loads
    if (show) clearTimeout(show.timer);   // the next slide's time starts when its image has loaded
    opening = { img: w.img, stage: "zoom" };
    request(w.img.z);
  }
  function opened(e) {
    const url = urlOf(e?.source);
    if (!opening || (url && url !== opening.url)) {   // a stale image finished after another was asked for
      if (opening) { opening.done = false; $("#loading").hidden = false; request(opening.url); } else osd.close();
      return;
    }
    clearTimeout(openTimer); opening.done = true;
    $("#loading").hidden = true;
    if (show) slideOpened();
  }
  function openFailed(e) {
    const w = BY_ID.get(state.work);
    if (!opening || !w || opening.img !== w.img || opening.done) return;   // another version or work since
    if (!e?.timeout && urlOf(e?.source) && urlOf(e.source) !== opening.url) return;   // an earlier request's failure
    clearTimeout(openTimer);
    const im = opening.img;
    if (opening.stage === "zoom" && im.th && im.th !== im.z) {
      opening.stage = "thumb";
      request(im.th.replace(/width=\d+/, "width=1600"));
      toast(e?.timeout ? "The full image is taking too long; showing a smaller copy." : "The full image could not be loaded from its source; showing a smaller copy.");
      return;
    }
    opening = null; osd.close();
    $("#loading").hidden = true; $("#osd").hidden = true; $("#noimage").hidden = false;
    $("#viewer-bg").style.backgroundImage = "none";
    $("#noimage").innerHTML = `<div><b>${esc(w.t)}</b><span>This version could not be loaded from its source.
      <a href="${esc(im.src)}" target="_blank" rel="noopener">Open it at ${esc(sourceName(im))}</a>, or pick another version.</span></div>`;
    if (show && !show.paused) show.timer = setTimeout(() => step(1), 1500);   // a slideshow moves on
  }
  function renderVersions(w) {
    const box = $("#versions"), list = w.imgs || [];
    box.hidden = list.length < 2;
    if (box.hidden) { box.innerHTML = ""; return; }
    const cur = list.indexOf(w.img);
    box.innerHTML = `<span class="vlabel">Version ${cur + 1} of ${list.length}</span>` + list.map((im, i) =>
      `<button class="vthumb" data-version="${i}" aria-pressed="${i === cur}" title="${esc(sourceName(im))} · ${im.w}×${im.h} px${i === 0 ? " · default" : ""}">
        <img src="${esc(im.th.replace(/width=\d+/, "width=120"))}" alt="" loading="lazy" onerror="this.parentNode.classList.add('broken')"></button>`).join("");
  }
  function pickVersion(d, absolute = false) {
    const w = BY_ID.get(state.work); if (!w?.imgs || w.imgs.length < 2) return;
    const n = w.imgs.length, cur = w.imgs.indexOf(w.img), i = absolute ? d : (cur + d + n) % n;
    if (i === cur) return;
    const old = w.img; w.img = w.imgs[i];
    if (i === 0) delete PICKS[w.id]; else PICKS[w.id] = w.img.z;
    store.set("picks", PICKS);
    document.querySelectorAll(`[data-id="${CSS.escape(w.id)}"] img`).forEach(el => {   // tiles already on the page
      const width = (el.getAttribute("src") || "").match(/width=\d+/);
      el.src = width ? w.img.th.replace(/width=\d+/, width[0]) : w.img.th;
      if (el.style.aspectRatio && w.img.w && w.img.h) el.style.aspectRatio = `${w.img.w}/${w.img.h}`;
    });
    if (old !== w.img) { showImage(w); renderVersions(w); renderPanel(w); }
    toast(i === 0 ? "Default version" : `Version ${i + 1} will be shown for this painting`);
  }
  const sourceName = im => im.kind === "commons" ? "Wikimedia Commons" : "Europeana / holder";
  function heldText(h) {
    if (!h) return "";
    if (h.why === "term") return `The image is not shown here: the artist's work is under copyright until the end of ${h.until}.`;
    if (h.why === "note") return `The image is not shown here: ${h.note}`;
    return "The image is not shown here: the artist's copyright status is not known yet.";
  }
  function renderEdition() {
    if (!EDITION.public) return;
    document.documentElement.classList.add("public");
    $("#home").insertAdjacentHTML("beforeend", `<em class="edition" title="Images of works under copyright are not shown">Public edition</em>`);
    // The wall loads as you scroll, so a footer is never reached: the notice lives in the help box (?) and the
    // header carries a Credits link; the footer shows it too where a view ends (timeline, unseen).
    $("#help").insertAdjacentHTML("beforebegin", `<a class="edition-link" href="credits.html" title="Image credits and licenses">Credits</a>`);
    const notice = `<p>A non-commercial catalogue. Images are shown from their sources (Wikimedia Commons, Europeana) and are not copied;
      each one's author, license and source are given with it and on the <a href="credits.html">credits page</a>.
      Images of works still under copyright are not shown. Facts come from Wikidata (CC0) and the sources linked on each work.</p>
      <p>${EDITION.contact ? `Corrections or takedown requests: <a href="${esc(EDITION.contact)}">${esc(EDITION.contact.replace(/^mailto:/, ""))}</a>` : "Corrections or takedown requests: contact to be added."}</p>`;
    $(".help-card dl").insertAdjacentHTML("afterend", `<h2>About this edition</h2><div class="help-notice">${notice}</div>`);
    const f = $("#foot"); f.hidden = false; f.innerHTML = notice;
  }
  function closeViewer(push = true) {
    stopShow(false); closeDownload();
    $("#viewer").hidden = true; document.body.style.overflow = "";
    if (document.fullscreenElement) document.exitFullscreen?.();
    state.work = null; if (push) writeHash();
  }
  function step(d) {
    if (!state.work || !sequence.length) return;
    const i = sequence.findIndex(x => x.id === state.work);
    openWork(sequence[(i + d + sequence.length) % sequence.length].id, false);
    writeHash(true);
  }
  function setPanel(on, remember = true) {
    $("#viewer").classList.toggle("no-panel", !on);
    $("#viewer").style.setProperty("--panel-w", on && innerWidth > 900 ? "400px" : "0px");
    if (remember) store.set("panel", on);
    setTimeout(() => osd?.viewport?.goHome?.(), 30);
  }
  function renderPanel(w) {
    const a = artistOf(w);
    const list = xs => (xs || []).join(", ");
    const facts = [["Also known as", (w.alt || []).slice(0, 3).join(" · ")], ["Kind", list(w.cat) || (w.k !== "other" ? w.k : "")], ["Date", w.y], ["Made in", w.place || (PLACES[w.pm] ? PLACES[w.pm].n + ({ title: " (read from the title)", inventory: " (inventory section)", depicted: " (the place it depicts)" }[w.pms] || "") : "")],
      ["Medium", list(w.mat) || w.m], ["Size", w.d && `${w.d} cm`], ["Style", list(w.mov)], ["Genre", list(w.gen)],
      ["Held by", w.l], ["Formerly", w.lf], ["Copyright", w.cr]]
      .filter(([, v]) => v).map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
    const held = w.held ? `<h4>Image</h4><p>${esc(heldText(w.held))}</p>` : "";
    const hist = (w.hist || []).slice().sort((x, y) => (x.start || "9999").localeCompare(y.start || "9999"));
    const kindLabel = { owner: "Owned by", collection: "In the collection of", exhibition: "Shown at" };
    const histHTML = hist.length ? `<h4>History</h4><ul class="timeline-list">${hist.map(h => `<li>${esc(kindLabel[h.kind] || h.kind)} <b>${esc(h.label)}</b>
      ${h.start || h.end ? `<small>${esc(h.start || "")}${h.end ? "–" + esc(h.end) : h.start ? "–" : ""}</small>` : ""}</li>`).join("")}</ul>` : "";
    const img = w.img ? `<h4>Image</h4><dl>
      <dt>Quality</dt><dd><span class="badge ${esc(w.img.tier)}">${esc(w.img.tier || "?")}</span> ${w.img.w}×${w.img.h} px</dd>
      <dt>License</dt><dd>${w.img.licu ? `<a href="${esc(w.img.licu)}" target="_blank" rel="noopener">${esc(w.img.lic || w.img.licu)}</a>` : esc(w.img.lic || "not stated")}</dd>
      ${w.img.au ? `<dt>Photo</dt><dd>${esc(w.img.au)}</dd>` : ""}
      ${w.img.credit && w.img.credit !== w.img.au ? `<dt>Credit</dt><dd>${esc(w.img.credit)}</dd>` : ""}
      <dt>Source</dt><dd><a href="${esc(w.img.src)}" target="_blank" rel="noopener">${esc(sourceName(w.img))}</a></dd>
      ${(w.imgs || []).length > 1 ? `<dt>Version</dt><dd>${w.imgs.indexOf(w.img) + 1} of ${w.imgs.length}${w.img === w.imgs[0] ? " (default: largest)" : " (your choice)"}</dd>` : ""}</dl>` : "";
    const links = (w.links || []).length ? `<h4>Elsewhere</h4><div class="links">${w.links.map(l =>
      `<a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(linkLabel(l.kind, l.url))} ↗</a>`).join("")}</div>` : "";
    const chk = (w.chk || []).length ? `<div class="chk-note"><b>Fact check</b>${w.chk.map(c => `<p>${esc(c)}</p>`).join("")}</div>` : "";
    const ai = w.flag ? `<div class="ai-note">Parts of this record were identified with AI help${w.llm.length ? ` (${esc(w.llm.join(", "))})` : ""} and have not been checked by a person.</div>` : "";
    const notes = (w.notes || []).length ? `<details class="notes"><summary>Research notes (${w.notes.length})</summary>${w.notes.map(n => `<p>${esc(n)}</p>`).join("")}</details>` : "";
    $("#panel").innerHTML = `<div class="kicker"><span class="dot" style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${a.color};margin-right:6px"></span>${esc(a.name)}</div>
      <h2>${esc(w.t)}</h2><p class="sub">${esc(yearText(w))}${w.l ? " · " + esc(w.l) : ""}</p>
      ${w.desc ? `<p>${esc(w.desc)}</p>${w.llm.includes("description") ? `<div class="attribution">AI-written from the image and the record; not checked by a person</div>` : ""}` : ""}
      ${w.wp ? `<p>${esc(w.wp.text)}</p><div class="attribution">From <a href="${esc(w.wp.url)}" target="_blank" rel="noopener">Wikipedia</a>, ${esc(w.wp.license)}</div>` : ""}
      ${(w.subj || []).length ? `<div class="tags">${w.subj.map(s => `<span class="tag">${esc(s)}</span>`).join("")}</div>` : ""}
      <h4>About the work</h4><dl>${facts || "<dt>—</dt><dd>No details recorded yet.</dd>"}</dl>
      ${chk}${histHTML}${img}${held}${links}${ai}${notes}`;
    $("#panel").scrollTop = 0;
  }

  // ---------- download (SPEC: Download) ----------
  // The browser fetches the file from its source and saves it: nothing passes through or is kept by us.
  // A source that will not hand the file to a page (some Europeana providers) is opened in a new tab instead.
  const fmt = n => Number(n).toLocaleString();
  const safe = s => String(s || "").replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 120);
  const extOf = url => (String(url).split("?")[0].match(/\.([a-z0-9]{2,5})$/i)?.[1] || "").toLowerCase();
  function fileName(w, url, jpeg) {
    let ext = jpeg ? "jpg" : extOf(url) || "jpg";
    if (ext === "jpeg") ext = "jpg";
    return `${safe(artistOf(w).name)} - ${safe(w.t)}${w.y ? ` (${safe(w.y)})` : ""}.${ext}`;
  }
  function downloadOptions(im) {
    const ext = extOf(im.o).toUpperCase(), size = im.w && im.h ? `${fmt(im.w)} × ${fmt(im.h)} px` : "size not stated";
    const opts = [];
    if (im.dl) opts.push({ url: im.dl, jpeg: true, label: "JPEG", sub: `${fmt(im.dlw)} px wide · a few MB · may take a moment to prepare` });
    opts.push({ url: im.o, jpeg: false, label: im.dl ? `Original file${ext ? ` (${ext})` : ""}` : `Full size${ext ? ` · ${ext}` : ""}`,
      sub: size + (im.dl ? " · can be very large" : "") });
    return opts;
  }
  function closeDownload() { $("#dlmenu").hidden = true; $("#download").setAttribute("aria-expanded", "false"); }
  function toggleDownload() {
    const w = BY_ID.get(state.work), box = $("#dlmenu");
    if (!w?.img || !box.hidden) { closeDownload(); return; }
    const im = w.img, opts = downloadOptions(im);
    box.innerHTML = `<h4>Download this version</h4>${opts.map((o, i) =>
      `<button class="dlopt" data-dl="${i}" role="menuitem"><b>${esc(o.label)}</b><small>${esc(o.sub)}</small></button>`).join("")}
      <p class="dlterms">License: ${im.licu ? `<a href="${esc(im.licu)}" target="_blank" rel="noopener">${esc(im.lic || im.licu)}</a>` : esc(im.lic || "not stated")}${im.au ? ` · Photo: ${esc(im.au)}` : ""}${im.credit && im.credit !== im.au ? ` · ${esc(im.credit)}` : ""}<br>
      From <a href="${esc(im.src)}" target="_blank" rel="noopener">${esc(sourceName(im))}</a>. Check the license before reusing the image.</p>`;
    box.onclick = e => { const b = e.target.closest("[data-dl]"); if (b) { closeDownload(); download(w, opts[+b.dataset.dl]); } };
    box.hidden = false; $("#download").setAttribute("aria-expanded", "true");
  }
  async function download(w, o) {
    const name = fileName(w, o.url, o.jpeg);
    toast("Downloading…");
    try {
      const r = await fetch(o.url, { mode: "cors" });
      if (!r.ok) throw new Error(String(r.status));
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob()); a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      toast(`Saved: ${name}`);
    } catch {
      window.open(o.url, "_blank", "noopener");
      toast("The source would not hand the file to this page; it opened in a new tab to save from there.");
    }
  }

  // ---------- slideshow (SPEC: Slideshow) ----------
  // Plays the current view's works (with an image) full screen, in the view's order, shuffled or by date.
  // Settings are remembered in this browser. A slide's time starts once its image has loaded.
  const SHOW = Object.assign({ secs: 15, order: "view", caption: "short", kb: false, story: "full", minimap: true }, store.get("show", {}));
  let show = null;   // while playing: { pool, saved (the view's sequence), timer, paused, lock, fs, journey? }
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
  function orderShow(pool) {
    if (SHOW.order === "chrono") return pool.slice().sort((a, b) => (a.yr || 9999) - (b.yr || 9999));
    if (SHOW.order === "shuffle") { const r = rng(Math.floor(Math.random() * 1e9)); return pool.map(w => [w, r()]).sort((a, b) => a[1] - b[1]).map(x => x[0]); }
    return pool.slice();
  }
  // During a journey on the map, the slideshow plays the whole journey: every stop's works in the stop order,
  // with the stop's story (full, title only or off) and a minimap of the route (on or off).
  function journeyFrom(plan) {
    const pool = [], stopOf = new Map();
    plan.stops.forEach((s, k) => s.works.forEach(w => { if (w?.img && !stopOf.has(w.id)) { stopOf.set(w.id, k); pool.push(w); } }));
    return pool.length ? { plan, stopOf, pool, shown: -1 } : null;
  }
  function journeyShow() {
    const plan = state.view === "map" && window.MXMap?.inJourney() ? MXMap.journeyPlan() : null;
    return plan ? journeyFrom(plan) : null;
  }
  // `preset`: a saved slideshow (the screensaver's playlist): { pool, journey } instead of the current view
  function startShow(preset) {
    const journey = preset ? preset.journey : journeyShow();
    const saved = preset || journey ? sequence : sequence.some(w => w.img) ? sequence : filtered().filter(w => w.img);
    const pool = preset ? preset.pool : journey ? journey.pool : saved.filter(w => w.img);
    if (!pool.length) { toast("Nothing to play: no images in this view"); return; }
    const cur = BY_ID.get(state.work);
    show = { pool, saved, timer: null, paused: false, lock: null, fs: false, journey };
    sequence = journey ? pool.slice() : orderShow(pool);
    if (!journey && cur && sequence.includes(cur) && SHOW.order === "shuffle") sequence = [cur, ...sequence.filter(w => w !== cur)];
    const first = journey ? (pool.find(w => journey.stopOf.get(w.id) >= journey.plan.i) || pool[0])
      : cur && sequence.includes(cur) ? cur : sequence[0];
    const v = $("#viewer");
    v.classList.add("slideshow"); $("#showbar").hidden = false; $("#showbar").classList.toggle("journey", !!journey);
    syncShowbar(); playButton(true);
    openWork(first.id, false); writeHash(true);
    if (!document.fullscreenElement && v.requestFullscreen) v.requestFullscreen().then(() => { if (show) show.fs = true; }).catch(() => {});
    navigator.wakeLock?.request("screen").then(l => { if (show) show.lock = l; else l.release(); }).catch(() => {});
    wake();
  }
  function stopShow(exitFullscreen = true) {
    if (!show) return;
    clearTimeout(show.timer);
    try { show.lock?.release(); } catch { /* already released */ }
    const fs = show.fs, stop = show.journey?.stopOf.get(state.work);
    sequence = show.saved; show = null;
    const v = $("#viewer"); v.classList.remove("slideshow", "awake");
    $("#showbar").hidden = true; $("#caption").hidden = true; $("#stopcard").hidden = true; $("#minimap").hidden = true;
    stopKenBurns(); springs(0.7); playButton(false);
    if (stop !== undefined) window.MXMap?.syncStop(stop);   // the map's journey continues where the slideshow ended
    if (exitFullscreen && fs && document.fullscreenElement) document.exitFullscreen?.();
    if (!v.hidden) {
      setPanel(store.get("panel", true));
      const i = sequence.findIndex(x => x.id === state.work);
      $("#pos").textContent = i >= 0 ? `${i + 1} / ${sequence.length}` : "";
    }
  }
  function playButton(playing) {
    const b = $("#play");
    b.innerHTML = playing ? `<svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="1"/></svg>` : `<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>`;
    b.title = playing ? "Stop the slideshow (p)" : "Slideshow (p)"; b.setAttribute("aria-label", playing ? "Stop the slideshow" : "Slideshow");
  }
  function slideOpened() {
    clearTimeout(show.timer);
    const w = BY_ID.get(state.work);
    renderCaption(w); renderJourney(w);
    if (SHOW.kb && !reduceMotion.matches) kenBurns(); else springs(0.7);
    const i = sequence.findIndex(x => x.id === state.work), next = sequence[(i + 1) % sequence.length];
    if (next?.img) new Image().src = next.img.z;   // preload: no black gap between slides
    if (!show.paused) show.timer = setTimeout(() => step(1), SHOW.secs * 1000);
  }
  function togglePause() {
    if (!show) return;
    show.paused = !show.paused; clearTimeout(show.timer);
    if (!show.paused) show.timer = setTimeout(() => step(1), SHOW.secs * 1000);
    $("#show-pause").innerHTML = show.paused ? `<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>` : `<svg viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></svg>`;
    $("#show-pause").title = show.paused ? "Play (space)" : "Pause (space)";
    toast(show.paused ? "Paused" : "Playing"); wake();
  }
  // Pan & zoom: a slow, even drift between the whole painting (fitted to the screen) and a closer view of it,
  // over the slide's whole time, driven frame by frame (OpenSeadragon's own springs front-load the motion).
  // The closer view never leaves the painting: on each axis it stays inside the painting when it is smaller
  // than the painting, and stays centred when it is larger (a tall painting on a wide screen keeps its margins).
  function springs(t) { const vp = osd?.viewport; if (vp) [vp.centerSpringX, vp.centerSpringY, vp.zoomSpring].forEach(s => { if (s) s.animationTime = t; }); }
  let kb = null;
  function stopKenBurns() { if (kb) { cancelAnimationFrame(kb.raf); kb = null; } }
  function kenBurns() {
    stopKenBurns(); springs(0.7);
    const vp = osd?.viewport, item = osd?.world.getItemAt(0), el = osd?.container;
    if (!vp || !item || !el?.clientWidth || !el.clientHeight) return;
    const I = item.getBounds(), A = el.clientWidth / el.clientHeight;
    let fw = I.width, fh = I.height;                       // the whole painting at the screen's shape
    if (fw / fh > A) fh = fw / A; else fw = fh * A;
    const full = { x: I.x + (I.width - fw) / 2, y: I.y + (I.height - fh) / 2, w: fw, h: fh };
    const z = 1.22 + Math.random() * 0.16, w = fw / z, h = fh / z;
    const along = (start, size, len) => size <= len ? start + Math.random() * (len - size) : start + (len - size) / 2;
    const close = { x: along(I.x, w, I.width), y: along(I.y, h, I.height), w, h };
    const [a, b] = Math.random() < 0.65 ? [full, close] : [close, full];   // mostly in, sometimes out
    const t0 = performance.now(), dur = SHOW.secs * 1000, ease = t => 0.5 - Math.cos(Math.PI * t) / 2;
    const frame = now => {
      if (!kb) return;
      const e = ease(Math.min(1, (now - t0) / dur)), mix = (p, q) => p + (q - p) * e;
      vp.fitBounds(new OpenSeadragon.Rect(mix(a.x, b.x), mix(a.y, b.y), mix(a.w, b.w), mix(a.h, b.h)), true);
      if (now - t0 < dur) kb.raf = requestAnimationFrame(frame);
    };
    kb = { raf: requestAnimationFrame(frame) };
  }
  // The journey's stop card (shown whole for the stop's time) and the route minimap.
  function renderJourney(w) {
    const J = show?.journey, card = $("#stopcard"), mm = $("#minimap");
    if (!J || !w) { card.hidden = mm.hidden = true; return; }
    const k = J.stopOf.get(w.id) ?? 0, s = J.plan.stops[k];
    if (SHOW.story === "off") card.hidden = true;
    else if (k !== J.shown || card.hidden) {
      const where = s.place?.n && s.place.n !== s.title ? ` · ${esc(s.place.n)}` : "";
      card.innerHTML = `<div class="kicker">${J.plan.color ? `<i style="background:${J.plan.color}"></i>` : ""}${esc(J.plan.title)}</div>
        <div class="j-count">Stop ${k + 1} of ${J.plan.stops.length}${s.years ? ` · ${esc(s.years)}` : ""}${where}</div>
        <h3>${esc(s.title)}</h3>${SHOW.story === "full" && s.text ? `<p>${esc(s.text)}</p>` : ""}`;
      card.hidden = false; card.classList.remove("on"); void card.offsetWidth; card.classList.add("on");
    }
    J.shown = k;
    mm.hidden = !SHOW.minimap;
    if (SHOW.minimap) drawMinimap(J.plan, k);
  }
  // A sketch of the route, not a map: the stops' places projected into a small box, the way so far drawn
  // solid, the rest faint, the current stop lit. No tiles, so it is instant and costs nothing.
  function drawMinimap(plan, k) {
    const W = 220, H = 150, pad = 16, mm = $("#minimap");
    const ps = plan.stops.map(s => s.place && Number.isFinite(s.place.lat) ? s.place : null);
    const ok = ps.filter(Boolean);
    if (!ok.length) { mm.hidden = true; return; }
    const cos = Math.cos(ok.reduce((t, p) => t + p.lat, 0) / ok.length * Math.PI / 180);
    const xs = ok.map(p => p.lon * cos), ys = ok.map(p => -p.lat);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const sc = Math.min((W - 2 * pad) / Math.max(x1 - x0, 1e-6), (H - 2 * pad) / Math.max(y1 - y0, 1e-6));
    const ox = (W - (x1 - x0) * sc) / 2, oy = (H - (y1 - y0) * sc) / 2;
    const xy = p => p && [ox + (p.lon * cos - x0) * sc, oy + (-p.lat - y0) * sc];
    const pts = ps.map(xy);
    const line = (from, to) => pts.slice(from, to + 1).filter(Boolean).map(q => q.map(n => n.toFixed(1)).join(",")).join(" ");
    const dots = [...new Map(ps.map((p, i) => [p?.id ?? i, i])).values()].filter(i => pts[i])
      .map(i => `<circle cx="${pts[i][0].toFixed(1)}" cy="${pts[i][1].toFixed(1)}" r="3" class="${i <= k ? "done" : ""}"/>`).join("");
    const cur = pts[k];
    mm.firstElementChild.innerHTML = `<polyline class="ahead" points="${line(0, pts.length - 1)}"/><polyline class="way" points="${line(0, k)}"/>${dots}
      ${cur ? `<circle class="now-ring" cx="${cur[0].toFixed(1)}" cy="${cur[1].toFixed(1)}" r="9"/><circle class="now" cx="${cur[0].toFixed(1)}" cy="${cur[1].toFixed(1)}" r="5"/>` : ""}
      <text x="10" y="${H - 9}">${esc(ps[k]?.n || "")}</text>`;
  }
  // Caption: short (title, painter and date, holder and movement or collection), more info, or off.
  function renderCaption(w) {
    const c = $("#caption");
    clearTimeout(c.timer);
    if (!show || SHOW.caption === "off" || !w) { c.classList.remove("on"); c.hidden = true; return; }
    const mov = (w.mov || []).slice(0, 2).join(", ");
    const line3 = [w.l, mov || COL.name].filter(Boolean).join(" · ");
    let more = "";
    if (SHOW.caption === "full") {
      const rows = [["Medium", (w.mat || []).join(", ") || w.m], ["Size", w.d && `${w.d} cm`],
        ["Made in", w.place || PLACES[w.pm]?.n], ["Genre", (w.gen || []).join(", ")], ["Movement", mov],
        // Commons often names the painter as the file's author: that is not a photographer
        ["Collection", COL.name], ["Photo", w.img?.au !== artistOf(w).name && w.img?.au], ["License", w.img?.lic]].filter(([, v]) => v);
      more = `<dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>${w.desc ? `<p class="cdesc">${esc(w.desc)}</p>` : ""}`;
    }
    c.innerHTML = `<b>${esc(w.t)}</b><span>${esc(artistOf(w).name)} · ${esc(yearText(w))}</span>${line3 ? `<span>${esc(line3)}</span>` : ""}${more}`;
    c.hidden = false; c.classList.remove("on"); void c.offsetWidth; c.classList.add("on");
    if (SHOW.caption === "short") c.timer = setTimeout(() => c.classList.remove("on"), 7000);   // "more info" stays
  }
  const PRESET_SECS = [8, 15, 30, 60];
  function syncSecs() {   // a time that is not a preset shows as "Other…" with its number
    const other = !PRESET_SECS.includes(SHOW.secs);
    $("#show-secs").value = other ? "other" : String(SHOW.secs);
    $("#show-secs-other").hidden = $("#show-secs-unit").hidden = !other;
    if (other) $("#show-secs-other").value = SHOW.secs;
  }
  function syncShowbar() {
    syncSecs(); $("#show-order").value = SHOW.order;
    $("#show-story").value = SHOW.story; $("#show-minimap").checked = SHOW.minimap;
    $("#show-caption").value = SHOW.caption; $("#show-kb").checked = SHOW.kb;
    $("#show-pause").innerHTML = `<svg viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></svg>`;
  }
  function setShow(key, value) {
    SHOW[key] = value; store.set("show", SHOW);
    if (!show) return;
    const w = BY_ID.get(state.work);
    if (key === "secs" && !show.paused) { clearTimeout(show.timer); show.timer = setTimeout(() => step(1), SHOW.secs * 1000);
      if (SHOW.kb && kb && !reduceMotion.matches) kenBurns(); }   // the drift follows the new length
    if (key === "story" || key === "minimap") { if (show.journey) { show.journey.shown = -1; renderJourney(w); } }
    if (key === "order" && !show.journey) { sequence = orderShow(show.pool); if (w && SHOW.order === "shuffle") sequence = [w, ...sequence.filter(x => x !== w)];
      const i = sequence.indexOf(w); $("#pos").textContent = i >= 0 ? `${i + 1} / ${sequence.length}` : ""; }
    if (key === "caption") renderCaption(w);
    if (key === "kb") { if (value && !reduceMotion.matches) kenBurns(); else { stopKenBurns(); osd?.viewport.goHome(); } }
  }
  function cycleCaption() {
    const modes = ["short", "full", "off"], next = modes[(modes.indexOf(SHOW.caption) + 1) % 3];
    setShow("caption", next); $("#show-caption").value = next;
    toast({ short: "Caption: short", full: "Caption: more info", off: "Caption off" }[next]);
  }
  // Save as screensaver: the screensaver program (site/screensaver.js, written by `python -m raisonne
  // screensaver`) with this slideshow's playlist appended, downloaded as a .scr. It plays the same paintings in
  // the same order (or the same set reshuffled, when shuffled), with these settings and, for a journey, its stops.
  function loadScript(src) {
    return new Promise((ok, fail) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = fail; document.head.appendChild(s); });
  }
  async function exportScreensaver() {
    if (!show) return;
    if (location.protocol !== "file:") { toast("Saving a screensaver works from the explorer's folder on this computer."); return; }
    if (!window.MX_SCR) {
      try { await loadScript("screensaver.js"); } catch { /* not built */ }
      if (!window.MX_SCR) { toast("Build the screensaver first: python -m raisonne screensaver"); return; }
    }
    const J = show.journey, a = state.artist !== null ? ARTISTS[state.artist]?.name : null;
    const name = J ? J.plan.title : [a || COL.name, state.q && `“${state.q}”`].filter(Boolean).join(" · ");
    const list = { v: 1, name, secs: SHOW.secs, caption: SHOW.caption, kb: SHOW.kb, story: SHOW.story, minimap: SHOW.minimap,
      order: !J && SHOW.order === "shuffle" ? "shuffle" : "view" };
    if (J) Object.assign(list, { title: J.plan.title, color: J.plan.color, stops: J.plan.stops.map(s => ({ title: s.title, years: s.years, text: s.text,
      place: s.place ? { id: s.place.id, n: s.place.n, lat: s.place.lat, lon: s.place.lon } : null, ids: s.works.filter(w => w.img).map(w => w.id) })) });
    else list.ids = sequence.map(w => w.id);
    const site = decodeURIComponent(location.pathname).replace(/^\/([A-Za-z]:)/, "$1").replace(/\/[^/]*$/, "").replace(/\//g, "\\");
    const oneLine = s => String(s).replace(/[\r\n]+/g, " ");
    const payload = `\n#MODERNISME-PLAYLIST#\nsite=${oneLine(site)}\ncol=${oneLine(CUR || "")}\nname=${oneLine(name)}\ncount=${show.pool.length}\n${JSON.stringify(list)}`;
    const bin = Uint8Array.from(atob(window.MX_SCR), c => c.charCodeAt(0));
    const a2 = document.createElement("a");
    a2.href = URL.createObjectURL(new Blob([bin, new TextEncoder().encode(payload)], { type: "application/octet-stream" }));
    a2.download = `Raisonné - ${safe(name)}.scr`;
    document.body.appendChild(a2); a2.click(); a2.remove();
    setTimeout(() => URL.revokeObjectURL(a2.href), 60000);
    toast(`Saved “${a2.download}”: right-click it and choose Install`);
  }
  // The controls show while the mouse moves and fade away after a moment.
  function wake() {
    if (!show) return;
    const v = $("#viewer"); v.classList.add("awake");
    clearTimeout(wake.t);
    wake.t = setTimeout(() => { if (show && !$("#showbar").matches(":hover, :focus-within")) v.classList.remove("awake"); }, 2500);
  }

  // ---------- events ----------
  function bind() {
    document.addEventListener("click", e => {
      if (e.target.closest("[data-slideshow]")) { startShow(); return; }
      if (!$("#dlmenu").hidden && !e.target.closest("#dlmenu, #download")) closeDownload();
      const cb = e.target.closest(".jcard-home[data-col]");
      if (cb) { goCollection(cb.dataset.col); return; }
      const jb = e.target.closest("[data-journey]");
      if (jb && !e.target.closest("#mapdrawer")) { window.MX.setJourney(jb.dataset.journey); return; }
      const vb = e.target.closest("[data-version]");
      if (vb) { pickVersion(+vb.dataset.version, true); return; }
      const t = e.target.closest("[data-id]"); if (t && !e.target.closest("a")) { openWork(t.dataset.id); return; }
      const ar = e.target.closest("[data-artist]");
      if (ar) { state.artist = ar.dataset.artist === "" ? null : +ar.dataset.artist; state.from = state.to = null; syncInputs(); writeHash(); render(); return; }
      const v = e.target.closest("[data-view]");
      if (v) { state.view = v.dataset.view; writeHash(); render(); return; }
      const bar = e.target.closest(".hist rect");
      if (bar) { const y = +bar.dataset.year; const same = state.from === y && state.to === y;
        state.from = state.to = same ? null : y; syncInputs(); render(false); toast(same ? "All years" : `Works from ${y}`); return; }
      if (e.target.closest("#cta-journeys")) { state.view = "map"; writeHash(); render(); setTimeout(() => window.MXMap?.showJourneys(), 60); return; }
      if (e.target.closest("#bio-more")) { const b = $("#bio"); b.classList.toggle("clamp"); e.target.textContent = b.classList.contains("clamp") ? "Read more" : "Show less"; }
    });
    $("#home").onclick = () => { state.artist = null; state.view = "wall"; resetFilters(); writeHash(); render(); };
    let qt; $("#q").addEventListener("input", e => { clearTimeout(qt); qt = setTimeout(() => { state.q = e.target.value.trim(); render(false); }, 160); });
    $("#from").onchange = e => { state.from = +e.target.value || null; render(false); };
    $("#to").onchange = e => { state.to = +e.target.value || null; render(false); };
    $("#museum").onchange = e => { state.museum = e.target.value; render(false); };
    $("#kind").onchange = e => { state.kind = e.target.value; render(false); };
    $("#hires").onchange = e => { state.hires = e.target.checked; render(false); };
    $("#flagged").onchange = e => { state.flagged = e.target.checked; render(false); };
    $("#reset").onclick = () => { resetFilters(); render(false); };
    $("#toggle-filters").onclick = e => { const f = $("#filters"); f.hidden = !f.hidden; e.currentTarget.setAttribute("aria-expanded", !f.hidden); };
    $("#shuffle").onclick = shuffle;
    $("#theme").onclick = () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = t; store.set("theme", t); };
    $("#help").onclick = () => $("#helpbox").hidden = false;
    $("#help-close").onclick = () => $("#helpbox").hidden = true;
    $("#helpbox").onclick = e => { if (e.target.id === "helpbox") $("#helpbox").hidden = true; };
    $("#close").onclick = () => closeViewer();
    $("#prev").onclick = () => step(-1);
    $("#next").onclick = () => step(1);
    $("#info").onclick = () => setPanel($("#viewer").classList.contains("no-panel"));
    $("#zoom-in").onclick = () => osd?.viewport.zoomBy(1.6);
    $("#zoom-out").onclick = () => osd?.viewport.zoomBy(1 / 1.6);
    $("#zoom-home").onclick = () => osd?.viewport.goHome();
    $("#fullscreen").onclick = toggleFullscreen;
    $("#download").onclick = toggleDownload;
    $("#play").onclick = () => show ? stopShow() : startShow();
    $("#slideshow").onclick = startShow;
    $("#showbar").onclick = e => {
      const b = e.target.closest("[data-show]"); if (!b) return;
      ({ prev: () => step(-1), next: () => step(1), pause: togglePause, stop: () => stopShow(), export: exportScreensaver })[b.dataset.show]();
    };
    $("#show-secs").onchange = e => {
      if (e.target.value !== "other") { setShow("secs", +e.target.value); syncSecs(); return; }
      const box = $("#show-secs-other"); box.hidden = $("#show-secs-unit").hidden = false;
      box.value = SHOW.secs; box.focus(); box.select();
    };
    $("#show-secs-other").onchange = e => {
      const v = Math.round(+e.target.value);
      if (v >= 3 && v <= 600) setShow("secs", v); else toast("Between 3 and 600 seconds");
      syncSecs();
    };
    $("#show-order").onchange = e => setShow("order", e.target.value);
    $("#show-caption").onchange = e => setShow("caption", e.target.value);
    $("#show-story").onchange = e => setShow("story", e.target.value);
    $("#show-minimap").onchange = e => setShow("minimap", e.target.checked);
    $("#show-kb").onchange = e => setShow("kb", e.target.checked);
    $("#viewer").addEventListener("mousemove", wake);
    $("#viewer").addEventListener("touchstart", wake, { passive: true });
    // Esc in full screen is taken by the browser (it leaves full screen): leaving it ends the slideshow
    document.addEventListener("fullscreenchange", () => { if (show?.fs && !document.fullscreenElement) stopShow(false); });
    window.addEventListener("hashchange", () => {
      const col = new URLSearchParams(location.hash.slice(1)).get("col") || COLS[0]?.id || null;
      if (COLS.length && col !== CUR) { location.reload(); return; }   // another collection: load its data
      readHash(); render(); state.work ? openWork(state.work, false) : closeViewer(false); });
    window.addEventListener("resize", () => {
      document.documentElement.style.setProperty("--bar-h", $(".bar").offsetHeight + "px");
      if (!$("#viewer").hidden) setPanel(!$("#viewer").classList.contains("no-panel"));
    });
    document.addEventListener("keydown", onKey);
  }
  function onKey(e) {
    if (e.target.matches("input, select, textarea")) { if (e.key === "Escape") e.target.blur(); return; }
    const open = !$("#viewer").hidden;
    const k = e.key;
    if (k === "/") { e.preventDefault(); $("#q").focus(); }
    else if (k === "?") $("#helpbox").hidden = !$("#helpbox").hidden;
    else if (k === "Escape") { if (!$("#helpbox").hidden) $("#helpbox").hidden = true; else if (!$("#dlmenu").hidden) closeDownload(); else if (show) stopShow(); else if (open) closeViewer(); else if (state.view === "map") window.MXMap?.closeDrawer() || window.MXMap?.exitJourney(); }
    else if (!open && state.view === "map" && window.MXMap?.inJourney() && (k === "ArrowRight" || k === "ArrowLeft" || k === " ")) {
      e.preventDefault(); k === " " ? MXMap.togglePlay() : MXMap.journeyStep(k === "ArrowRight" ? 1 : -1);
    }
    else if (k === "j" && !open) { if (state.view !== "map") { state.view = "map"; writeHash(); render(); } setTimeout(() => window.MXMap?.showJourneys(), 60); }
    else if (k === "m" && !open) { state.view = state.view === "map" ? "wall" : "map"; writeHash(); render(); }
    else if (k === "s" && !open) shuffle();
    else if (k === "p") show ? stopShow() : startShow();
    else if (show && k === " ") { e.preventDefault(); togglePause(); }
    else if (show && k === "c") cycleCaption();
    else if (k === "r") { const pool = WORKS.filter(w => w.img && matches(w)); if (pool.length) { if (!sequence.length) sequence = pool; openWork(pool[Math.floor(Math.random() * pool.length)].id); } }
    else if (!open) return;
    else if (k === "ArrowRight") step(1);
    else if (k === "ArrowLeft") step(-1);
    else if (k === "i") $("#info").click();
    else if (k === "d") toggleDownload();
    else if (k === "]") pickVersion(1);
    else if (k === "[") pickVersion(-1);
    else if (k === "f") toggleFullscreen();
    else if (k === "+" || k === "=") osd?.viewport.zoomBy(1.6);
    else if (k === "-") osd?.viewport.zoomBy(1 / 1.6);
    else if (k === "0") osd?.viewport.goHome();
  }
  function shuffle() { state.seed = Math.floor(Math.random() * 1e9); store.set("seed", state.seed); if (state.view === "wall") render(); toast("Shuffled"); }
  function toggleFullscreen() { document.fullscreenElement ? document.exitFullscreen() : $("#viewer").requestFullscreen?.(); }
  function resetFilters() { Object.assign(state, { q: "", from: null, to: null, museum: "", kind: "", hires: false, flagged: false }); syncInputs(); }
  function syncInputs() {
    $("#q").value = state.q; $("#from").value = state.from ?? ""; $("#to").value = state.to ?? "";
    $("#museum").value = state.museum; $("#kind").value = state.kind; $("#hires").checked = state.hires; $("#flagged").checked = state.flagged;
  }

  // ---------- shared with map.js ----------
  window.MX = {
    esc, yearText, openWork,
    setSequence(list) { sequence = list; },
    setLens(l) { if (l === state.lens) return; state.lens = l; writeHash(); render(false); },
    setJourney(id) { state.journey = id || null; if (id) state.view = "map"; writeHash(); render(false); },
  };

  // ---------- start ----------
  document.documentElement.dataset.theme = store.get("theme", "dark");
  // The map sits under the header, whose height changes as fonts load and chips wrap.
  new ResizeObserver(() => document.documentElement.style.setProperty("--bar-h", $(".bar").offsetHeight + "px")).observe($(".bar"));
  renderEdition(); fillMuseums(); readHash(); bind(); renderColpick(); render();
  if (state.work) openWork(state.work, false);
  autoplay();

  // `#play=1` starts the slideshow at once (the Windows screensaver opens the explorer this way), with optional
  // settings in the link: secs (3-600), order (view, shuffle, chrono), caption (short, full, off), kb (1, 0).
  function autoplay() {
    const p = new URLSearchParams(location.hash.slice(1));
    if (p.get("play") !== "1") return;
    const L = window.MX_PLAYLIST;
    if (L && Array.isArray(L.stops || L.ids)) {   // a saved slideshow: its works, order and settings
      for (const k of ["secs", "caption", "kb", "story", "minimap"]) if (L[k] !== undefined) SHOW[k] = L[k];
      SHOW.order = L.order === "shuffle" ? "shuffle" : "view";
      store.set("show", SHOW);
      const get = id => BY_ID.get(id);
      const journey = L.stops ? journeyFrom({ title: L.title, color: L.color, i: 0,
        stops: L.stops.map(s => ({ title: s.title, years: s.years, text: s.text, place: s.place, works: (s.ids || []).map(get).filter(Boolean) })) }) : null;
      const pool = journey ? journey.pool : L.ids.map(get).filter(w => w?.img);
      if (pool.length) { startShow({ pool, journey }); return; }
      toast("The saved slideshow's paintings were not found in this explorer.");
    }
    const secs = Math.round(+p.get("secs"));
    if (secs >= 3 && secs <= 600) SHOW.secs = secs;
    if (["view", "shuffle", "chrono"].includes(p.get("order"))) SHOW.order = p.get("order");
    if (["short", "full", "off"].includes(p.get("caption"))) SHOW.caption = p.get("caption");
    if (p.has("kb")) SHOW.kb = p.get("kb") === "1";
    store.set("show", SHOW);
    startShow();
  }
})();
