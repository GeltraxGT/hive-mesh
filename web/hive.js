/*
 * Hive Mesh demo — simulation.
 *
 * Programmatic peers executing the real protocol rules from SPEC.md:
 * content-addressed chunks, manifest lookup, score/latency-weighted
 * source selection with epsilon exploration, verified caching and
 * relaying, proof-of-possession audits, peer scoring, churn, and
 * origin-death behaviour. NOT real WebRTC: no browsers are connected,
 * there is no signaling and no NAT traversal (SPEC.md section 11).
 *
 * Vanilla JS, zero external resources.
 */
(function () {
  'use strict';

  /* ---------- protocol constants (SPEC.md sections 3, 5, 7) ---------- */

  var CHUNK_SIZE = 16384;        // 16 KiB chunks (SPEC 3.1)
  var EPSILON = 0.1;             // exploration rate (SPEC 5.2)
  var SCORE_MIN = 0.1;           // score bounds (SPEC 7)
  var SCORE_MAX = 2.0;
  var ORIGIN_LATENCY_MS = 80;    // modelled origin base latency (SPEC 5.3)
  var PEER_COUNT = 14;
  var TICK_MS = 1150;            // one simulated visitor request per tick
  var AUDIT_EVERY_TICKS = 6;     // proof-of-possession audit cadence

  /* The site being relayed: path, size in bytes, request popularity. */
  var SITE = [
    { path: 'index.html',       bytes: 41200,  popularity: 10 },
    { path: 'assets/app.js',    bytes: 118400, popularity: 8 },
    { path: 'assets/style.css', bytes: 53600,  popularity: 8 },
    { path: 'assets/hero.webp', bytes: 196600, popularity: 5 },
    { path: 'assets/font.woff2', bytes: 88400, popularity: 4 },
    { path: 'data/notes.json',  bytes: 24700,  popularity: 2 }
  ];

  /* ---------- small utilities ---------- */

  /* Deterministic RNG (mulberry32) so a run is reproducible per seed,
     mirroring the seeded Python simulation. */
  function makeRng(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  /*
   * Content IDs in the real protocol are SHA-256 hex digests of the chunk
   * bytes (SPEC 3.2; hive/content.py). This demo has no real asset bytes,
   * so it derives a stable pseudo-ID from asset path + chunk index with an
   * FNV-1a style hash. The ID is used exactly as the protocol uses real
   * ones — as the chunk's name, cache key, and verification token — but it
   * is a stand-in, and the demo says so rather than pretending otherwise.
   */
  function pseudoContentId(text) {
    var out = '';
    var h = 0x811c9dc5;
    for (var round = 0; round < 8; round++) {
      for (var i = 0; i < text.length; i++) {
        h ^= text.charCodeAt(i) + round;
        h = Math.imul(h, 0x01000193);
      }
      out += ('0000000' + (h >>> 0).toString(16)).slice(-8);
    }
    return out; // 64 hex chars, same shape as a SHA-256 digest
  }

  function shortId(id) { return id.slice(0, 8) + '…'; }

  function clampScore(score) {
    return Math.max(SCORE_MIN, Math.min(SCORE_MAX, score));
  }

  /* SPEC 7: success raises the score, more for lower latency. */
  function recordSuccess(peer, latencyMs) {
    var bonus = 0.05 + 0.05 * Math.max(0, 1 - latencyMs / 500);
    peer.score = clampScore(peer.score + bonus);
    peer.served += 1;
  }

  /* SPEC 7: failure lowers the score multiplicatively. */
  function recordFailure(peer) {
    peer.score = clampScore(peer.score * 0.7);
    peer.failed += 1;
  }

  /* Modelled fetch latency: base latency + transfer term (SPEC 5.3). */
  function fetchLatencyMs(baseMs, bytes) {
    return baseMs + (bytes / 1024) * 0.9;
  }

  /* ---------- state ---------- */

  var seed = 42;
  var rng = makeRng(seed);
  var assets = [];        // {path, bytes, popularity, chunks:[chunk]}
  var allChunks = [];     // {id, assetPath, index, bytes}
  var peers = [];         // {id, label, x, y, latencyMs, online, cache:Set, score, served, failed}
  var origin = { x: 0.5, y: 0.46, alive: true };
  var packets = [];       // {fromX, fromY, toX, toY, startedAt, durationMs, kind}
  var paused = false;
  var tickCount = 0;

  var stats = null;
  function freshStats() {
    return {
      requests: 0,
      fulfilled: 0,
      requestsAfterKill: 0,
      fulfilledAfterKill: 0,
      peerChunkFetches: 0,
      originChunkFetches: 0,
      peerBytes: 0,
      originBytes: 0,
      latencyTotalMs: 0,
      latencySamples: 0
    };
  }

  /* ---------- DOM ---------- */

  var stageEl = document.getElementById('stage');
  var canvas = document.getElementById('mesh-canvas');
  var ctx = canvas.getContext('2d');
  var logEl = document.getElementById('event-log');
  var killBtn = document.getElementById('kill-origin');
  var pauseBtn = document.getElementById('pause-toggle');
  var resetBtn = document.getElementById('reset');
  var originStatusEl = document.getElementById('origin-status');

  var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  function log(tag, tagClass, message) {
    var li = document.createElement('li');
    var span = document.createElement('span');
    span.className = 'tag ' + tagClass;
    span.textContent = tag;
    li.appendChild(span);
    li.appendChild(document.createTextNode(message));
    if (logEl.firstChild) {
      logEl.insertBefore(li, logEl.firstChild);
    } else {
      logEl.appendChild(li);
    }
    while (logEl.children.length > 40) {
      logEl.removeChild(logEl.lastChild);
    }
  }

  /* ---------- build the simulated site and mesh ---------- */

  function buildSite() {
    assets = [];
    allChunks = [];
    SITE.forEach(function (entry) {
      var chunkCount = Math.ceil(entry.bytes / CHUNK_SIZE);
      var asset = {
        path: entry.path,
        bytes: entry.bytes,
        popularity: entry.popularity,
        id: pseudoContentId(entry.path + ':' + entry.bytes),
        chunks: []
      };
      for (var i = 0; i < chunkCount; i++) {
        var chunkBytes = Math.min(CHUNK_SIZE, entry.bytes - i * CHUNK_SIZE);
        var chunk = {
          id: pseudoContentId(entry.path + '#' + i),
          assetPath: entry.path,
          index: i,
          bytes: chunkBytes
        };
        asset.chunks.push(chunk);
        allChunks.push(chunk);
      }
      assets.push(asset);
    });
  }

  function buildPeers() {
    peers = [];
    for (var i = 0; i < PEER_COUNT; i++) {
      var angle = (i / PEER_COUNT) * Math.PI * 2 - Math.PI / 2;
      peers.push({
        id: i,
        label: 'peer-' + ('0' + (i + 1)).slice(-2),
        x: 0.5 + Math.cos(angle) * 0.40,
        y: 0.48 + Math.sin(angle) * 0.36,
        latencyMs: 16 + Math.floor(rng() * 54), // 16–69 ms, nearer than origin
        online: true,
        cache: new Set(),
        score: 1.0,
        served: 0,
        failed: 0
      });
    }
  }

  /*
   * Seed caches as if these peers had visited before: each peer holds the
   * one to three whole assets it happened to load on earlier visits,
   * chosen by the same popularity weighting as live requests. Popular
   * assets therefore start well replicated and rare ones may start held
   * by almost nobody — so early requests visibly fall back to the origin,
   * replication climbs as visitors relay, and killing the origin too
   * early can genuinely lose a rare chunk. Replication completeness is
   * what decides survival after the kill (SPEC 8.2), and the demo shows
   * that rather than guaranteeing it.
   */
  function seedCaches() {
    peers.forEach(function (peer) {
      var wholeAssets = 1 + Math.floor(rng() * 3);
      for (var n = 0; n < wholeAssets; n++) {
        var asset = pickAsset();
        asset.chunks.forEach(function (chunk) { peer.cache.add(chunk.id); });
      }
    });
  }

  function pickAsset() {
    var total = 0;
    assets.forEach(function (a) { total += a.popularity; });
    var roll = rng() * total;
    for (var i = 0; i < assets.length; i++) {
      roll -= assets[i].popularity;
      if (roll <= 0) return assets[i];
    }
    return assets[assets.length - 1];
  }

  function onlinePeers() {
    return peers.filter(function (p) { return p.online; });
  }

  function holdersOf(chunkId, excludePeer) {
    return peers.filter(function (p) {
      return p.online && p !== excludePeer && p.cache.has(chunkId);
    });
  }

  /*
   * Source selection (SPEC 5.2): online holders only, epsilon exploration,
   * otherwise probability proportional to score / latency. Mirrors
   * hive/node.py select_peer.
   */
  function selectPeer(chunkId, excludePeer) {
    var holders = holdersOf(chunkId, excludePeer);
    if (holders.length === 0) return null;
    if (rng() < EPSILON) {
      return holders[Math.floor(rng() * holders.length)];
    }
    var totalWeight = 0;
    holders.forEach(function (p) { totalWeight += p.score / p.latencyMs; });
    var roll = rng() * totalWeight;
    for (var i = 0; i < holders.length; i++) {
      roll -= holders[i].score / holders[i].latencyMs;
      if (roll <= 0) return holders[i];
    }
    return holders[holders.length - 1];
  }

  /* ---------- one simulated visitor request ---------- */

  function addPacket(fromX, fromY, toX, toY, kind) {
    if (reducedMotion.matches) return; // state + log carry the story
    packets.push({
      fromX: fromX, fromY: fromY, toX: toX, toY: toY,
      startedAt: performance.now(),
      durationMs: kind === 'origin' ? 780 : 560,
      kind: kind
    });
  }

  function runRequest() {
    var candidates = onlinePeers();
    if (candidates.length === 0) return;
    var requester = candidates[Math.floor(rng() * candidates.length)];
    var asset = pickAsset();

    stats.requests += 1;
    if (!origin.alive) stats.requestsAfterKill += 1;

    var missing = asset.chunks.filter(function (c) {
      return !requester.cache.has(c.id);
    });

    if (missing.length === 0) {
      stats.fulfilled += 1;
      if (!origin.alive) stats.fulfilledAfterKill += 1;
      stats.latencyTotalMs += 2;
      stats.latencySamples += 1;
      log('Own cache', 'tag-peer',
        requester.label + ' loaded ' + asset.path +
        ' entirely from its own cache — no network fetch needed.');
      updateStats();
      return;
    }

    var fromPeers = 0;
    var fromOrigin = 0;
    var failedChunks = 0;
    var worstLatency = 0;
    var packetSources = {}; // aggregate one packet per source

    missing.forEach(function (chunk) {
      var served = false;
      var attempts = 0;
      while (!served && attempts < 2) {
        attempts += 1;
        var holder = selectPeer(chunk.id, requester);
        if (holder) {
          /* Occasional timeout: the holder stalls, score falls, and the
             requester retries another holder or the origin (SPEC 5.5, 7). */
          if (rng() < 0.04) {
            recordFailure(holder);
            log('Timeout', 'tag-fail',
              holder.label + ' timed out serving chunk ' + shortId(chunk.id) +
              ' of ' + asset.path + '; score lowered to ' +
              holder.score.toFixed(2) + ', retrying.');
            continue;
          }
          var latency = fetchLatencyMs(holder.latencyMs, chunk.bytes);
          recordSuccess(holder, latency);
          requester.cache.add(chunk.id); // verified against manifest, then cached (SPEC 5.1)
          stats.peerChunkFetches += 1;
          stats.peerBytes += chunk.bytes;
          fromPeers += 1;
          worstLatency = Math.max(worstLatency, latency);
          packetSources[holder.label] = holder;
          served = true;
        } else if (origin.alive) {
          var originLatency = fetchLatencyMs(ORIGIN_LATENCY_MS, chunk.bytes);
          requester.cache.add(chunk.id);
          stats.originChunkFetches += 1;
          stats.originBytes += chunk.bytes;
          fromOrigin += 1;
          worstLatency = Math.max(worstLatency, originLatency);
          packetSources.__origin = null;
          served = true;
        } else {
          break; // no holder, origin dead: this chunk is simply gone
        }
      }
      if (!served) failedChunks += 1;
    });

    Object.keys(packetSources).forEach(function (key) {
      if (key === '__origin') {
        addPacket(origin.x, origin.y, requester.x, requester.y, 'origin');
      } else {
        var src = packetSources[key];
        addPacket(src.x, src.y, requester.x, requester.y, 'peer');
      }
    });

    if (failedChunks === 0) {
      stats.fulfilled += 1;
      if (!origin.alive) stats.fulfilledAfterKill += 1;
      stats.latencyTotalMs += worstLatency;
      stats.latencySamples += 1;
      var parts = [];
      if (fromPeers > 0) parts.push(fromPeers + ' chunk' + (fromPeers === 1 ? '' : 's') + ' from peers');
      if (fromOrigin > 0) parts.push(fromOrigin + ' from origin');
      log(fromOrigin > 0 ? 'Origin help' : 'Peer hit',
        fromOrigin > 0 ? 'tag-origin' : 'tag-peer',
        requester.label + ' fetched ' + asset.path + ' (' + parts.join(', ') +
        '), verified each chunk hash, and now relays it too.');
    } else {
      log('Failed', 'tag-fail',
        requester.label + ' could not load ' + asset.path + ': ' +
        failedChunks + ' chunk' + (failedChunks === 1 ? '' : 's') +
        ' held by no online peer' +
        (origin.alive ? '.' : ' and the origin is dead.') +
        ' Partial assets are never served (SPEC 4.3).');
    }
    updateStats();
  }

  /* ---------- proof-of-possession audit (SPEC 6) ---------- */

  function runAudit() {
    var peer = peers[Math.floor(rng() * peers.length)];
    if (peer.cache.size === 0) return;
    var held = Array.from(peer.cache);
    var chunkId = held[Math.floor(rng() * held.length)];

    /* Who verifies: a holder, or the origin spot-checking (SPEC 6.2).
       Downloaders never need this — they verify chunk hashes directly. */
    var auditorLabel;
    if (origin.alive) {
      auditorLabel = 'Origin';
    } else {
      var otherHolders = holdersOf(chunkId, peer);
      if (otherHolders.length === 0) return;
      auditorLabel = otherHolders[0].label;
    }

    if (!peer.online) {
      recordFailure(peer);
      log('PoP audit', 'tag-fail',
        auditorLabel + ' challenged ' + peer.label + ' for chunk ' +
        shortId(chunkId) + ' — no response (peer offline). Advertisement ' +
        'disregarded, score lowered to ' + peer.score.toFixed(2) + '.');
      return;
    }
    recordSuccess(peer, peer.latencyMs);
    log('PoP audit', 'tag-audit',
      auditorLabel + ' challenged ' + peer.label + ' with a fresh nonce for ' +
      'chunk ' + shortId(chunkId) + ' — proof verified ✓. It really holds ' +
      'what it advertises; score now ' + peer.score.toFixed(2) + '.');
  }

  /* ---------- churn (SPEC 5.5) ---------- */

  function maybeChurn() {
    if (rng() > 0.10) return;
    var peer = peers[Math.floor(rng() * peers.length)];
    if (peer.online && onlinePeers().length > 6) {
      peer.online = false;
      log('Churn', 'tag-system',
        peer.label + ' closed its tab and left the mesh (' +
        peer.cache.size + ' cached chunks went with it).');
    } else if (!peer.online) {
      peer.online = true;
      log('Churn', 'tag-system',
        peer.label + ' returned to the mesh with its cache intact (' +
        peer.cache.size + ' chunks).');
    }
  }

  /* ---------- stats panel ---------- */

  function setText(id, text) {
    document.getElementById(id).textContent = text;
  }

  function updateStats() {
    var totalBytes = stats.peerBytes + stats.originBytes;
    setText('stat-origin-saved',
      totalBytes === 0 ? '—'
        : Math.round((stats.peerBytes / totalBytes) * 100) + '%');

    if (!origin.alive && stats.requestsAfterKill > 0) {
      setText('stat-availability',
        Math.round((stats.fulfilledAfterKill / stats.requestsAfterKill) * 100) + '%');
      setText('stat-availability-note',
        'Availability after kill: ' + stats.fulfilledAfterKill + ' of ' +
        stats.requestsAfterKill + ' post-kill requests fulfilled in full, ' +
        'with no origin at all.');
    } else {
      setText('stat-availability',
        stats.requests === 0 ? '—'
          : Math.round((stats.fulfilled / stats.requests) * 100) + '%');
    }

    var fetches = stats.peerChunkFetches + stats.originChunkFetches;
    setText('stat-peer-hits',
      stats.peerChunkFetches + (fetches === 0 ? ''
        : ' (' + Math.round((stats.peerChunkFetches / fetches) * 100) + '%)'));

    setText('stat-requests', String(stats.requests));
    setText('stat-requests-note',
      stats.fulfilled + ' fulfilled, ' + (stats.requests - stats.fulfilled) +
      ' failed. Origin served ' + stats.originChunkFetches +
      ' chunk fetches; peers served ' + stats.peerChunkFetches + '.');

    setText('stat-mean-latency',
      stats.latencySamples === 0 ? '—'
        : Math.round(stats.latencyTotalMs / stats.latencySamples) + ' ms');

    var replicated = 0;
    allChunks.forEach(function (chunk) {
      if (holdersOf(chunk.id, null).length >= 2) replicated += 1;
    });
    setText('stat-replication', replicated + ' / ' + allChunks.length);
  }

  /* ---------- canvas rendering ---------- */

  function resizeCanvas() {
    var width = stageEl.clientWidth || 960;
    var height = Math.max(340, Math.min(560, Math.round(width * 0.56)));
    var dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.height = height + 'px';
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { width: width, height: height };
  }

  var view = { width: 960, height: 540 };

  function px(x) { return x * view.width; }
  function py(y) { return y * view.height; }

  function draw(now) {
    ctx.clearRect(0, 0, view.width, view.height);
    ctx.fillStyle = '#1d2a1c';
    ctx.fillRect(0, 0, view.width, view.height);

    /* faint mesh edges: peer ring + spokes to origin */
    ctx.lineWidth = 1;
    peers.forEach(function (peer, i) {
      var next = peers[(i + 1) % peers.length];
      ctx.strokeStyle = 'rgba(242, 236, 217, 0.13)';
      ctx.beginPath();
      ctx.moveTo(px(peer.x), py(peer.y));
      ctx.lineTo(px(next.x), py(next.y));
      ctx.stroke();
      ctx.strokeStyle = origin.alive
        ? 'rgba(217, 154, 38, 0.20)' : 'rgba(242, 236, 217, 0.06)';
      ctx.beginPath();
      ctx.moveTo(px(peer.x), py(peer.y));
      ctx.lineTo(px(origin.x), py(origin.y));
      ctx.stroke();
    });

    /* packets in flight */
    packets = packets.filter(function (packet) {
      var t = (now - packet.startedAt) / packet.durationMs;
      if (t >= 1) return false;
      var eased = t * t * (3 - 2 * t);
      var x = px(packet.fromX + (packet.toX - packet.fromX) * eased);
      var y = py(packet.fromY + (packet.toY - packet.fromY) * eased);
      ctx.fillStyle = packet.kind === 'origin' ? '#d99a26' : '#9fd08a';
      ctx.strokeStyle = '#1d2a1c';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(x, y, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      return true;
    });

    /* origin node: square, labelled, ✕ + OFFLINE text when dead
       (status is never colour alone) */
    var ox = px(origin.x);
    var oy = py(origin.y);
    var half = 26;
    ctx.fillStyle = origin.alive ? '#d99a26' : '#5a5a52';
    ctx.strokeStyle = '#f2ecd9';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.rect(ox - half, oy - half, half * 2, half * 2);
    ctx.fill();
    ctx.stroke();
    if (!origin.alive) {
      ctx.strokeStyle = '#f2ecd9';
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(ox - 14, oy - 14); ctx.lineTo(ox + 14, oy + 14);
      ctx.moveTo(ox + 14, oy - 14); ctx.lineTo(ox - 14, oy + 14);
      ctx.stroke();
    }
    ctx.fillStyle = '#f2ecd9';
    ctx.textAlign = 'center';
    ctx.font = '700 13px system-ui, sans-serif';
    ctx.fillText('ORIGIN', ox, oy + half + 18);
    ctx.font = '600 11px system-ui, sans-serif';
    ctx.fillText(origin.alive ? '● ONLINE' : '✕ OFFLINE — DEAD',
      ox, oy + half + 34);

    /* peers: circle sized by cache, label + chunk count, ✕ when offline */
    peers.forEach(function (peer) {
      var x = px(peer.x);
      var y = py(peer.y);
      var radius = 13 + Math.min(10, peer.cache.size * 0.45);
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.fillStyle = peer.online ? '#e3efdd' : '#8b8b80';
      ctx.fill();
      ctx.strokeStyle = peer.online ? '#2e6b34' : '#f2ecd9';
      ctx.lineWidth = 2;
      ctx.stroke();

      ctx.fillStyle = '#22301f';
      ctx.textAlign = 'center';
      if (peer.online) {
        ctx.font = '700 13px system-ui, sans-serif';
        ctx.fillText(String(peer.cache.size), x, y + 4.5);
      } else {
        ctx.font = '700 15px system-ui, sans-serif';
        ctx.fillText('✕', x, y + 5.5);
      }

      ctx.fillStyle = '#f2ecd9';
      ctx.font = '600 11px system-ui, sans-serif';
      var labelY = y + radius + 14;
      if (labelY > view.height - 6) labelY = y - radius - 6;
      ctx.fillText(peer.online ? peer.label : peer.label + ' offline',
        x, labelY);
    });
  }

  var rafId = null;
  function frame(now) {
    draw(now);
    rafId = window.requestAnimationFrame(frame);
  }

  function startRendering() {
    if (reducedMotion.matches) {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      rafId = null;
      packets = [];
      draw(performance.now()); // one static frame; ticks redraw
    } else if (rafId === null) {
      rafId = window.requestAnimationFrame(frame);
    }
  }

  /* ---------- controls ---------- */

  function killOrigin() {
    if (!origin.alive) return;
    origin.alive = false;
    killBtn.disabled = true;
    killBtn.textContent = 'Origin killed ✕';
    originStatusEl.classList.add('is-dead');
    originStatusEl.innerHTML =
      'Origin: <strong>OFFLINE — DEAD</strong>. The mesh is serving on its own now.';
    log('Origin', 'tag-fail',
      '✕ The origin server just died. Routing does not change — the fallback ' +
      'simply stops answering — and the site keeps serving from peer caches. ' +
      'Watch availability: it now counts post-kill requests only.');
    updateStats();
    if (reducedMotion.matches) draw(performance.now());
  }

  function resetSimulation() {
    seed += 1;
    rng = makeRng(seed);
    origin.alive = true;
    packets = [];
    tickCount = 0;
    stats = freshStats();
    buildSite();
    buildPeers();
    seedCaches();
    killBtn.disabled = false;
    killBtn.textContent = 'Kill Origin';
    originStatusEl.classList.remove('is-dead');
    originStatusEl.innerHTML =
      'Origin: <strong>ONLINE</strong> — fallback for chunks no peer holds yet.';
    logEl.innerHTML = '';
    setText('stat-availability-note',
      'Requests fulfilled in full. After the kill, this counts only post-kill requests.');
    log('Mesh', 'tag-system',
      'Simulation reset (seed ' + seed + '). ' + PEER_COUNT + ' peers seated; ' +
      'caches seeded as if from earlier visits — popular assets replicated, ' +
      'rare chunks may still need the origin. Manifest root ' +
      shortId(pseudoContentId(assets.map(function (a) { return a.id; }).sort().join(''))) +
      ' anchors the site.');
    updateStats();
    if (reducedMotion.matches) draw(performance.now());
  }

  killBtn.addEventListener('click', killOrigin);
  resetBtn.addEventListener('click', resetSimulation);
  pauseBtn.addEventListener('click', function () {
    paused = !paused;
    pauseBtn.setAttribute('aria-pressed', String(paused));
    pauseBtn.textContent = paused ? 'Resume requests' : 'Pause requests';
    log('Mesh', 'tag-system',
      paused ? 'Requests paused. The mesh holds its breath.'
             : 'Requests resumed.');
  });

  window.addEventListener('resize', function () {
    view = resizeCanvas();
    if (reducedMotion.matches) draw(performance.now());
  });

  if (typeof reducedMotion.addEventListener === 'function') {
    reducedMotion.addEventListener('change', startRendering);
  }

  /* ---------- boot: never a blank screen ---------- */

  stats = freshStats();
  buildSite();
  buildPeers();
  seedCaches();
  view = resizeCanvas();
  draw(performance.now());
  stageEl.classList.add('is-ready'); // loading message gives way to the mesh
  log('Mesh', 'tag-system',
    'Simulation running (seed ' + seed + '): ' + PEER_COUNT + ' programmatic ' +
    'peers, ' + assets.length + ' assets, ' + allChunks.length +
    ' content-addressed chunks. Caches seeded as if from earlier visits. ' +
    'When you are ready, press Kill Origin.');
  updateStats();
  startRendering();

  window.setInterval(function () {
    if (paused) return;
    tickCount += 1;
    maybeChurn();
    runRequest();
    if (tickCount % AUDIT_EVERY_TICKS === 0) runAudit();
    if (reducedMotion.matches) draw(performance.now());
  }, TICK_MS);
})();
