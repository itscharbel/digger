"use strict";

const $ = (id) => document.getElementById(id);
let lastUnmatched = [];
let lastPlaylistName = "";
let _trackStateEls = new Map(); // track query → {stateEl, track}

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

function toast(msg, ms = 2600) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}

function fmtAge(ts) {
  if (!ts) return "never scanned";
  const mins = Math.round((Date.now() / 1000 - ts) / 60);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs} h ago`;
  return `${Math.round(hrs / 24)} d ago`;
}

// ---- status ---------------------------------------------------------------

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    $("library-info").textContent =
      `${s.library_count.toLocaleString()} tracks · ${fmtAge(s.last_scanned)}` +
      (s.library_dirs.length ? "" : " · no folders set");

    const pill = $("spotify-status");
    if (s.spotify_connected) {
      pill.textContent = "Spotify: connected";
      pill.className = "pill on";
      $("connect-spotify").classList.add("hidden");
    } else {
      pill.textContent = "Spotify: not connected";
      pill.className = "pill off";
      $("connect-spotify").classList.remove("hidden");
    }

    const scPill = $("sc-status");
    if (s.sc_connected) {
      scPill.textContent = "SoundCloud: connected";
      scPill.className = "pill on";
    } else {
      scPill.textContent = "SoundCloud: not connected";
      scPill.className = "pill off";
    }

    $("threshold").value = s.match_threshold;
  } catch (e) {
    toast("Could not load status: " + e.message);
  }
  refreshEngine();
}

// ---- engine (slskd) -------------------------------------------------------

async function refreshEngine() {
  try {
    const s = await api("/api/slskd/status");
    const pill = $("engine-pill");
    const info = $("engine-info");
    const startBtn = $("engine-start");
    const stopBtn = $("engine-stop");

    if (s.reachable) {
      pill.textContent = s.managed ? "running" : "running (external)";
      pill.className = "pill on";
      info.textContent = s.managed
        ? "Soulseek engine is running."
        : "Using an slskd instance already on this machine.";
      startBtn.classList.add("hidden");
      stopBtn.classList.toggle("hidden", !s.managed);
    } else {
      pill.textContent = "stopped";
      pill.className = "pill off";
      info.textContent = s.needs_account
        ? "Add your Soulseek account in ⚙ Settings, then Start."
        : (s.binary_present ? "Ready to start." : "First start will download slskd (~one-time).");
      startBtn.classList.remove("hidden");
      stopBtn.classList.add("hidden");
      startBtn.disabled = s.needs_account;
    }
  } catch (e) {
    $("engine-pill").textContent = "unknown";
  }
}

async function startEngine() {
  $("engine-start").disabled = true;
  const bar = $("engine-progress");
  bar.classList.remove("hidden");
  $("engine-fill").style.width = "0%";
  try {
    const { job_id } = await api("/api/slskd/start", { method: "POST" });
    await runJob(job_id, (ev) => {
      if (ev.stage === "slskd_download") {
        if (ev.status === "downloading" && ev.total)
          $("engine-fill").style.width = `${Math.round((ev.done / ev.total) * 100)}%`;
        $("engine-info").textContent =
          ev.status === "extracting" ? "Extracting…" :
          ev.status === "ready" ? "Starting…" :
          `Downloading slskd ${ev.version || ""}…`;
      }
    });
    toast("Engine started ✓");
  } catch (e) {
    toast("Couldn't start engine: " + e.message);
  } finally {
    bar.classList.add("hidden");
    $("engine-start").disabled = false;
    refreshEngine();
  }
}

async function stopEngine() {
  try {
    await api("/api/slskd/stop", { method: "POST" });
    toast("Engine stopped");
  } catch (e) {
    toast("Couldn't stop engine: " + e.message);
  } finally {
    refreshEngine();
  }
}

// ---- job streaming --------------------------------------------------------

function runJob(jobId, onEvent) {
  return new Promise((resolve, reject) => {
    const es = new EventSource(`/api/events/${jobId}`);
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      if (ev.stage === "done") {
        es.close();
        ev.error ? reject(new Error(ev.error)) : resolve(ev.result);
      } else if (ev.stage === "error") {
        // keep streaming until "done", which carries the final error
      } else {
        onEvent(ev);
      }
    };
    es.onerror = () => { es.close(); reject(new Error("connection lost")); };
  });
}

function showProgress(label) {
  $("progress-card").classList.remove("hidden");
  $("progress-label").textContent = label;
  $("progress-fill").style.width = "0%";
}
function setProgress(done, total, label) {
  if (total) $("progress-fill").style.width = `${Math.round((done / total) * 100)}%`;
  if (label) $("progress-label").textContent = label;
}
function hideProgress() { $("progress-card").classList.add("hidden"); }

// ---- scan -----------------------------------------------------------------

async function rescan() {
  $("rescan").disabled = true;
  showProgress("Scanning library…");
  try {
    const { job_id } = await api("/api/scan", { method: "POST" });
    await runJob(job_id, (ev) => {
      if (ev.stage === "scan") setProgress(ev.done, ev.total, `Scanning… ${ev.done}/${ev.total}`);
    });
    toast("Library updated");
    await refreshStatus();
  } catch (e) {
    toast("Scan failed: " + e.message);
  } finally {
    hideProgress();
    $("rescan").disabled = false;
  }
}

// ---- match ----------------------------------------------------------------

const onMatchEvent = (ev) => {
  if (ev.stage === "match")
    setProgress(ev.done, ev.total, `Matching… ${ev.done}/${ev.total}`);
  else if (ev.stage === "spotify" && ev.event === "loaded")
    setProgress(0, 1, `${ev.count} tracks loaded`);
  else if (ev.stage === "soundcloud" && ev.event === "track")
    setProgress(ev.done, ev.total, `Loading SoundCloud… ${ev.done}/${ev.total}`);
  else if (ev.stage === "soundcloud" && ev.event === "resolving")
    setProgress(0, 1, `Resolving ${ev.count} private track IDs…`);
  else if (ev.stage === "soundcloud" && ev.event === "loaded")
    setProgress(0, 1, `${ev.count} SoundCloud tracks loaded`);
};

async function runMatch() {
  const url = $("playlist").value.trim();
  const liked = $("liked").checked;
  if (!url && !liked) { toast("Enter a playlist URL or tick Liked Songs"); return; }

  // Capture a display name for the playlist (used for folder grouping).
  lastPlaylistName = url ? (url.split("/").pop().split("?")[0] || "") : (liked ? "Liked Songs" : "");

  $("go").disabled = true;
  $("results-card").classList.add("hidden");
  const isSC = url.toLowerCase().includes("soundcloud.com");
  showProgress(isSC ? "Fetching from SoundCloud…" : "Fetching from Spotify…");
  try {
    const body = {
      playlists: url ? [url] : [],
      liked_songs: liked,
      threshold: parseInt($("threshold").value, 10),
    };
    const { job_id } = await api("/api/match", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const result = await runJob(job_id, onMatchEvent);
    renderResults(result);
  } catch (e) {
    toast("Match failed: " + e.message);
  } finally {
    hideProgress();
    $("go").disabled = false;
  }
}

function renderResults(r) {
  lastUnmatched = r.unmatched;
  _trackStateEls = new Map();
  $("c-matched").textContent = r.summary.matched;
  $("c-uncertain").textContent = r.summary.uncertain;
  $("c-unmatched").textContent = r.summary.unmatched;

  const list = $("missing-list");
  list.innerHTML = "";
  for (const t of r.unmatched) {
    const li = document.createElement("li");
    li.innerHTML =
      `<div class="t-main"><div class="t-title">${esc(t.title)}</div>` +
      `<div class="t-artist">${esc(t.artist)}</div></div>` +
      `<span class="state"></span>`;
    const btn = document.createElement("button");
    btn.className = "btn";
    btn.textContent = "Find";
    btn.onclick = () => openPicker(t, li.querySelector(".state"));
    li.appendChild(btn);
    list.appendChild(li);
    _trackStateEls.set(t.query, { stateEl: li.querySelector(".state"), track: t });
  }
  $("download-all").disabled = r.unmatched.length === 0;
  $("results-card").classList.remove("hidden");
}

function esc(s) {
  return (s || "").replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// ---- soulseek picker ------------------------------------------------------

async function openPicker(track, stateEl) {
  $("picker-modal").classList.remove("hidden");
  $("picker-title").textContent = `${track.artist} — ${track.title}`;
  $("picker-status").textContent = "Searching Soulseek…";
  $("picker-rows").innerHTML = "";
  try {
    const { results } = await api("/api/search?query=" + encodeURIComponent(track.query));
    $("picker-status").textContent = results.length ? `${results.length} results` : "No results found.";
    const rows = $("picker-rows");
    for (const f of results) {
      const tr = document.createElement("tr");
      tr.innerHTML =
        `<td class="fn">${esc(f.display)}</td>` +
        `<td>${esc(f.username)}</td>` +
        `<td>${fmtSize(f.size)}</td>`;
      const td = document.createElement("td");
      td.className = "pick";
      const b = document.createElement("button");
      b.className = "btn primary";
      b.textContent = "Download";
      b.onclick = async () => {
        b.disabled = true;
        try {
          await api("/api/download/queue", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username: f.username, filename: f.filename, size: f.size }),
          });
          toast("Queued: " + f.display);
          if (stateEl) stateEl.textContent = "queued ✓";
          $("picker-modal").classList.add("hidden");
          startTransferPolling();
        } catch (e) {
          toast("Queue failed: " + e.message);
          b.disabled = false;
        }
      };
      td.appendChild(b);
      tr.appendChild(td);
      rows.appendChild(tr);
    }
  } catch (e) {
    $("picker-status").textContent = "Search failed: " + e.message;
  }
}

function fmtSize(s) {
  if (s >= 1e6) return (s / 1e6).toFixed(1) + " MB";
  if (s >= 1e3) return Math.round(s / 1e3) + " KB";
  return s + " B";
}

// ---- download all ---------------------------------------------------------

const _STATUS_LABEL = {
  queued:       { text: "Queued on Soulseek", cls: "rc-ok" },
  downloaded:   { text: "Downloaded", cls: "rc-ok" },
  sc_fallback:  { text: "Trying SoundCloud…", cls: "rc-warn" },
  searching:    { text: "Searching…", cls: "rc-warn" },
  searching_sc: { text: "Searching SoundCloud…", cls: "rc-warn" },
  skipped:      { text: "Not found", cls: "rc-bad" },
  error:        { text: "Error", cls: "rc-bad" },
};

async function downloadAll() {
  if (!lastUnmatched.length) return;
  $("download-all").disabled = true;
  showProgress("Searching for missing tracks…");

  // outcomes[query] = { status, error }
  const outcomes = {};

  try {
    const allowedFormats = [...document.querySelectorAll(".fmt:checked")].map(el => el.value);
    const { job_id } = await api("/api/download/auto", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        tracks: lastUnmatched,
        playlist_name: lastPlaylistName || null,
        allowed_formats: allowedFormats.length ? allowedFormats : null,
      }),
    });
    const res = await runJob(job_id, (ev) => {
      if (ev.stage === "auto" && ev.track) {
        const info = _STATUS_LABEL[ev.status] || { text: ev.status, cls: "" };
        // live-update the list item state
        const entry = _trackStateEls.get(ev.track);
        if (entry) {
          entry.stateEl.textContent = info.text;
          entry.stateEl.className = "state " + info.cls;
        }
        // record final outcome (last event per track wins)
        outcomes[ev.track] = { status: ev.status, error: ev.error || null };

        const verb = info.text;
        setProgress(ev.done, ev.total, `${ev.done}/${ev.total} — ${ev.track} (${verb})`);
      } else if (ev.stage === "sc_download") {
        if (ev.status === "downloading" && ev.pct != null) {
          const speed = ev.speed ? ` · ${ev.speed}` : "";
          const eta = ev.eta ? ` · ${ev.eta}s left` : "";
          setProgress(ev.pct, 100, `Downloading… ${ev.pct}%${speed}${eta}`);
        } else if (ev.status === "done") {
          setProgress(100, 100, "Download complete");
        } else if (ev.status === "error") {
          setProgress(0, 1, `Download error: ${ev.message || "unknown"}`);
        }
      }
    });
    startTransferPolling();
    showRecap(outcomes, res);
  } catch (e) {
    toast("Download failed: " + e.message);
  } finally {
    hideProgress();
    $("download-all").disabled = false;
  }
}

function showRecap(outcomes, res) {
  // Build per-track rows from the state map (preserves playlist order)
  const tbody = $("recap-body");
  tbody.innerHTML = "";
  let ok = 0, bad = 0;
  for (const [query, entry] of _trackStateEls) {
    const out = outcomes[query] || { status: "skipped", error: null };
    const info = _STATUS_LABEL[out.status] || { text: out.status, cls: "" };
    const isOk = out.status === "queued" || out.status === "downloaded";
    isOk ? ok++ : bad++;
    const tr = document.createElement("tr");
    const label = out.status === "error" && out.error
      ? `${info.text}: ${out.error}` : info.text;
    tr.innerHTML =
      `<td>${esc(entry.track.title)}</td>` +
      `<td style="color:var(--muted)">${esc(entry.track.artist)}</td>` +
      `<td class="rc-status ${info.cls}">${esc(label)}</td>`;
    tbody.appendChild(tr);
  }

  // Summary strip
  const summary = $("recap-summary");
  summary.innerHTML = "";
  const add = (val, label, cls) => {
    const d = document.createElement("div");
    d.className = `recap-stat ${cls}`;
    d.innerHTML = `<b>${val}</b>${label}`;
    summary.appendChild(d);
  };
  if (res.queued)        add(res.queued,        "queued on Soulseek",       "ok");
  if (res.sc_downloaded) add(res.sc_downloaded,  "downloaded from SoundCloud","ok");
  if (bad)               add(bad,                "not found / failed",        "bad");

  $("recap-modal").classList.remove("hidden");
}

// ---- transfer panel -------------------------------------------------------

const _TERMINAL = new Set(["Completed", "Errored", "Cancelled"]);
let _transferPoll = null;
let _transferPollInFlight = false;

function startTransferPolling() {
  if (_transferPoll) return;
  _transferPoll = setInterval(refreshTransfers, 3000);
  refreshTransfers();  // immediate first tick
}

function stopTransferPolling() {
  if (_transferPoll) { clearInterval(_transferPoll); _transferPoll = null; }
}

async function refreshTransfers() {
  if (_transferPollInFlight) return;
  _transferPollInFlight = true;
  try {
    const { transfers } = await api("/api/download/transfers");
    renderTransfers(transfers);
    const active = transfers.filter(t => !_TERMINAL.has(t.state));
    if (transfers.length > 0 && active.length === 0) stopTransferPolling();
  } catch (_) {
    // Silently ignore polling errors (slskd may be temporarily unreachable).
  } finally {
    _transferPollInFlight = false;
  }
}

function renderTransfers(transfers) {
  const card = $("downloads-card");
  if (!transfers.length) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");

  const active = transfers.filter(t => !_TERMINAL.has(t.state)).length;
  const completed = transfers.filter(t => t.state === "Completed").length;
  $("downloads-badge").textContent = `${active} active, ${completed} completed`;

  const tbody = $("transfers-body");
  tbody.innerHTML = "";
  for (const t of transfers) {
    const tr = document.createElement("tr");
    const pillClass = t.state === "InProgress" ? "pill warn"
      : t.state === "Completed" ? "pill on"
      : t.state === "Errored" ? "pill off"
      : "pill";
    tr.innerHTML =
      `<td class="tr-fn">${esc(t.display)}</td>` +
      `<td class="tr-user">${esc(t.username)}</td>` +
      `<td><span class="${pillClass}">${esc(t.state)}</span></td>` +
      `<td class="tr-prog"><div class="mini-bar"><div class="mini-fill" style="width:${t.pct}%"></div></div> <span class="tr-pct">${t.pct}%</span></td>` +
      `<td class="tr-speed">${esc(t.speed)}</td>`;
    tbody.appendChild(tr);
  }
}

$("downloads-toggle").onclick = () => {
  const body = $("downloads-body");
  const hidden = body.classList.toggle("hidden");
  $("downloads-toggle").textContent = hidden ? "Show" : "Hide";
};

// ---- settings -------------------------------------------------------------

// Stored secrets never come back from the server; blank means "keep what is saved".
function showSecret(id, saved) {
  const field = $(id);
  field.value = "";
  field.dataset.hint ??= field.placeholder;
  field.placeholder = saved ? "saved (leave blank to keep)" : field.dataset.hint;
}

async function openSettings() {
  try {
    const [{ redirect_uri }, s] = await Promise.all([
      api("/api/spotify/redirect-uri"),
      api("/api/settings"),
    ]);
    $("redirect-uri").textContent = redirect_uri;
    $("s-client-id").value        = s.client_id || "";
    showSecret("s-client-secret", s.client_secret_set);
    $("s-library-dirs").value     = s.library_dirs || "";
    $("s-slsk-user").value        = s.slsk_username || "";
    showSecret("s-slsk-pass", s.slsk_password_set);
    $("s-downloads").value        = s.slskd_downloads_dir || "";
    $("s-managed").checked        = !!s.slskd_managed;
    $("s-share-dirs").value       = s.slskd_share_dirs || "";
    $("s-slskd-url").value        = s.slskd_url || "";
    $("s-slskd-user").value       = s.slskd_username || "";
    showSecret("s-slskd-pass", s.slskd_password_set);
    showSecret("s-sc-token", s.sc_oauth_token_set);
    $("s-sc-cookies").value       = s.sc_cookies_file || "";
    $("s-download-source").value  = s.download_source || "both";
    $("s-format-pref").value      = s.download_format_pref || "any";
    $("s-min-bitrate").value      = s.download_min_bitrate ?? 0;
    $("s-organize").checked       = !!s.download_organize;
    $("s-playlist-folder").checked = !!s.download_playlist_folder;
  } catch (_) {}
  $("settings-modal").classList.remove("hidden");
}

async function saveSettings() {
  const minBr = parseInt($("s-min-bitrate").value, 10);
  const body = {
    client_id: $("s-client-id").value.trim() || null,
    client_secret: $("s-client-secret").value.trim() || null,
    library_dirs: $("s-library-dirs").value.trim() || null,
    slsk_username: $("s-slsk-user").value.trim() || null,
    slsk_password: $("s-slsk-pass").value.trim() || null,
    slskd_downloads_dir: $("s-downloads").value.trim() || null,
    slskd_managed: $("s-managed").checked,
    slskd_share_dirs: $("s-share-dirs").value.trim() || null,
    slskd_url: $("s-slskd-url").value.trim() || null,
    slskd_username: $("s-slskd-user").value.trim() || null,
    slskd_password: $("s-slskd-pass").value.trim() || null,
    sc_oauth_token: $("s-sc-token").value.trim() || null,
    sc_cookies_file: $("s-sc-cookies").value.trim() || null,
    download_source: $("s-download-source").value,
    download_format_pref: $("s-format-pref").value,
    download_min_bitrate: isNaN(minBr) ? 0 : minBr,
    download_organize: $("s-organize").checked,
    download_playlist_folder: $("s-playlist-folder").checked,
  };
  try {
    await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    toast("Settings saved");
    $("settings-modal").classList.add("hidden");
    await refreshStatus();
  } catch (e) {
    toast("Save failed: " + e.message);
  }
}

// ---- library viewer -------------------------------------------------------

const LIB_PAGE = 200;
let _libOffset = 0;
let _libTotal = 0;
let _libQuery = "";
let _libSearchTimer = null;

async function libLoad(offset = 0) {
  _libOffset = offset;
  const params = new URLSearchParams({ q: _libQuery, limit: LIB_PAGE, offset });
  try {
    const data = await api("/api/library?" + params);
    _libTotal = data.total;

    $("libview-badge").textContent = _libTotal.toLocaleString() + " tracks";
    $("libview-count").textContent =
      _libTotal === 0 ? "No tracks found."
      : `Showing ${offset + 1}–${Math.min(offset + LIB_PAGE, _libTotal)} of ${_libTotal.toLocaleString()}`;

    const tbody = $("libview-body");
    tbody.innerHTML = "";
    for (const t of data.tracks) {
      const tr = document.createElement("tr");
      tr.innerHTML =
        `<td>${esc(t.artist)}</td>` +
        `<td>${esc(t.title)}${t.duplicate ? ' <span class="lv-dup">dup</span>' : ""}</td>` +
        `<td>${esc(t.album)}</td>` +
        `<td class="lv-path">${esc(t.path)}</td>`;
      tbody.appendChild(tr);
    }

    const totalPages = Math.ceil(_libTotal / LIB_PAGE);
    const curPage = Math.floor(offset / LIB_PAGE) + 1;
    $("libview-page").textContent = totalPages > 1 ? `Page ${curPage} / ${totalPages}` : "";
    $("libview-prev").disabled = offset === 0;
    $("libview-next").disabled = offset + LIB_PAGE >= _libTotal;

    const exportUrl = "/api/library/export" + (_libQuery ? "?q=" + encodeURIComponent(_libQuery) : "");
    $("lib-export").href = exportUrl;
  } catch (e) {
    toast("Library load failed: " + e.message);
  }
}

function openLibraryViewer() {
  $("libview-card").classList.remove("hidden");
  $("libview-search").value = "";
  _libQuery = "";
  libLoad(0);
  $("libview-card").scrollIntoView({ behavior: "smooth", block: "start" });
}

$("libview-search").addEventListener("input", () => {
  clearTimeout(_libSearchTimer);
  _libSearchTimer = setTimeout(() => {
    _libQuery = $("libview-search").value.trim();
    libLoad(0);
  }, 300);
});

// ---- folder browser -------------------------------------------------------

let _browserTargetId = "";
let _browserMode = "replace"; // "replace" | "append" | "file"
let _browserCurrentPath = "";
let _browserParentPath = null;

async function _browserNavigate(path) {
  const fileMode = _browserMode === "file";
  try {
    const params = new URLSearchParams({ path, files: fileMode });
    const data = await api("/api/browse?" + params);
    _browserCurrentPath = data.path;
    _browserParentPath = data.parent;
    $("browser-path").textContent = data.path;
    $("browser-up").disabled = !data.parent;
    $("browser-select").classList.toggle("hidden", fileMode); // hide "Select folder" in file mode

    const list = $("browser-list");
    list.innerHTML = "";

    for (const dir of data.dirs) {
      const li = document.createElement("li");
      const name = dir.split("/").pop() || dir;
      li.innerHTML = `<span class="dir-icon">📁</span>${esc(name)}`;
      li.onclick = () => _browserNavigate(dir);
      list.appendChild(li);
    }

    for (const file of (data.files || [])) {
      const li = document.createElement("li");
      const name = file.split("/").pop() || file;
      li.innerHTML = `<span class="dir-icon" style="opacity:.5">📄</span>${esc(name)}`;
      li.style.color = "var(--text)";
      li.onclick = () => {
        $(_browserTargetId).value = file;
        $("browser-modal").classList.add("hidden");
      };
      list.appendChild(li);
    }

    if (!data.dirs.length && !(data.files || []).length) {
      const li = document.createElement("li");
      li.style.color = "var(--muted)";
      li.textContent = fileMode ? "No files or subfolders" : "No subfolders";
      list.appendChild(li);
    }
  } catch (e) {
    toast("Browse failed: " + e.message);
  }
}

function openBrowser(targetId, mode) {
  _browserTargetId = targetId;
  _browserMode = mode;
  const current = $(targetId).value.trim().split(",")[0].trim() || "~";
  $("browser-modal").classList.remove("hidden");
  _browserNavigate(current || "~");
}

function _browserSelect() {
  const input = $(_browserTargetId);
  if (_browserMode === "append") {
    const existing = input.value.trim();
    input.value = existing ? existing + ", " + _browserCurrentPath : _browserCurrentPath;
  } else {
    input.value = _browserCurrentPath;
  }
  $("browser-modal").classList.add("hidden");
}

$("browser-up").onclick    = () => { if (_browserParentPath) _browserNavigate(_browserParentPath); };
$("browser-home").onclick  = () => _browserNavigate("~");
$("browser-cancel").onclick = () => $("browser-modal").classList.add("hidden");
$("browser-select").onclick = _browserSelect;
$("browser-mkdir").onclick  = async () => {
  const name = prompt("New folder name:");
  if (!name || !name.trim()) return;
  try {
    const { path } = await api("/api/browse/mkdir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: _browserCurrentPath, name: name.trim() }),
    });
    _browserNavigate(path);
  } catch (e) {
    toast("Could not create folder: " + e.message);
  }
};

// ---- wire up --------------------------------------------------------------

$("rescan").onclick = rescan;
$("go").onclick = runMatch;
$("browse-library").onclick = openLibraryViewer;
$("libview-close").onclick = () => $("libview-card").classList.add("hidden");
$("libview-prev").onclick = () => libLoad(_libOffset - LIB_PAGE);
$("libview-next").onclick = () => libLoad(_libOffset + LIB_PAGE);
$("download-all").onclick = downloadAll;
$("engine-start").onclick = startEngine;
$("engine-stop").onclick = stopEngine;
$("connect-spotify").onclick = () => { window.location.href = "/api/spotify/login"; };
$("open-settings").onclick = openSettings;
$("settings-cancel").onclick = () => $("settings-modal").classList.add("hidden");
$("settings-save").onclick = saveSettings;
$("picker-close").onclick = () => $("picker-modal").classList.add("hidden");
$("recap-close").onclick  = () => $("recap-modal").classList.add("hidden");

const params = new URLSearchParams(location.search);
if (params.get("spotify") === "ok") toast("Spotify connected ✓");
if (params.get("spotify") === "error") toast("Spotify connection failed");
if (params.has("spotify")) history.replaceState({}, "", "/");

// A refresh must not lose a running job: pick it up and replay its progress.
async function resumeJobs() {
  const { jobs } = await api("/api/jobs/running");
  for (const { id, kind } of jobs) {
    showProgress(`Resuming ${kind}…`);
    try {
      const result = await runJob(id, (ev) => {
        if (kind === "match") onMatchEvent(ev);
        else if (ev.done != null) setProgress(ev.done, ev.total, `${kind}… ${ev.done}/${ev.total}`);
      });
      if (kind === "match") renderResults(result);
      else toast(`Finished: ${kind}`);
      await refreshStatus();
    } catch (e) {
      toast(`${kind} failed: ${e.message}`);
    } finally {
      hideProgress();
    }
  }
}

resumeJobs().catch(() => {});

refreshStatus();
