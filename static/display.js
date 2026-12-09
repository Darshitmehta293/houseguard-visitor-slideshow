/*
 * TV display script. Deliberately written in plain ES5 (no arrow functions,
 * no let/const, no fetch, no Promise, no template strings) so it runs on old
 * smart-TV browsers. It polls the server instead of using WebSockets because
 * polling works everywhere and recovers by itself after a network drop.
 */
(function () {
  'use strict';

  var body = document.body;
  var floor = body.getAttribute('data-floor');
  var key = body.getAttribute('data-key');

  var POLL_MS = 3000;       // how often to ask the server
  var ROTATE_MS = 7000;     // time per guest when several are waiting
  var RELOAD_MS = 6 * 60 * 60 * 1000;

  var stage = document.getElementById('stage');
  var photoEl = document.getElementById('photo');
  var nameEl = document.getElementById('name');
  var metaEl = document.getElementById('meta');
  var dotEl = document.getElementById('dot');
  var diagEl = document.getElementById('diag');

  var testMode = /[?&]test=1/.test(window.location.search);

  var visits = [];
  var index = 0;
  var currentId = null;
  var offset = 0;           // server clock minus TV clock, in ms
  var failures = 0;
  var lastOk = 0;
  var rotateTimer = null;
  var showSeq = 0;

  function nowMs() { return new Date().getTime(); }
  function serverNow() { return nowMs() + offset; }

  function pad(n) { return n < 10 ? '0' + n : String(n); }
  function clock() {
    var d = new Date();
    return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }

  function updateDiag(msg) {
    if (!testMode) return;
    diagEl.style.display = 'block';
    diagEl.innerHTML = '';
    var lines = [
      'HouseGuard display - floor ' + floor,
      msg,
      'Last poll: ' + clock(),
      'Waiting guests: ' + visits.length,
      'Screen: ' + window.innerWidth + ' x ' + window.innerHeight,
      'Browser: ' + navigator.userAgent
    ];
    for (var i = 0; i < lines.length; i++) {
      var div = document.createElement('div');
      div.appendChild(document.createTextNode(lines[i]));
      diagEl.appendChild(div);
    }
  }

  function stopRotate() {
    if (rotateTimer) { clearInterval(rotateTimer); rotateTimer = null; }
  }

  function startRotate() {
    stopRotate();
    if (visits.length > 1) {
      rotateTimer = setInterval(function () {
        index = (index + 1) % visits.length;
        show(index);
      }, ROTATE_MS);
    }
  }

  function clearScreen() {
    stopRotate();
    currentId = null;
    showSeq++;
    stage.style.display = 'none';
    photoEl.style.backgroundImage = 'none';
  }

  function render(v, i) {
    photoEl.style.backgroundImage = 'url("' + v.photo + '")';
    nameEl.textContent = v.name;
    var meta = 'At the door';
    if (visits.length > 1) meta = (i + 1) + ' of ' + visits.length + '  -  ' + meta;
    metaEl.textContent = meta;
    stage.style.display = 'block';
  }

  function show(i) {
    var v = visits[i];
    if (!v) return;
    currentId = v.id;
    var seq = ++showSeq;
    var img = new Image();
    var done = false;
    function finish() {
      if (done) return;
      done = true;
      if (seq === showSeq) render(v, i);   // ignore if something newer was requested
    }
    img.onload = finish;
    img.onerror = finish;                  // still show the name if the photo fails
    img.src = v.photo;
    setTimeout(finish, 4000);              // never wait forever on a slow image
  }

  function idsOf(list) {
    var map = {};
    for (var i = 0; i < list.length; i++) map[list[i].id] = true;
    return map;
  }

  function setVisits(list) {
    var oldIds = idsOf(visits);
    var newest = -1;
    for (var i = 0; i < list.length; i++) {
      if (!oldIds[list[i].id]) newest = i;   // list is oldest-first, so last new one wins
    }
    visits = list;

    if (visits.length === 0) {
      clearScreen();
      return;
    }
    if (newest !== -1) {
      index = newest;               // a new guest just arrived: show them straight away
      show(index);
      startRotate();
      return;
    }
    // same guests as before: keep the current one on screen if it is still waiting
    var found = -1;
    for (var j = 0; j < visits.length; j++) {
      if (visits[j].id === currentId) { found = j; break; }
    }
    if (found === -1) {
      index = 0;
      show(index);
    } else {
      index = found;
      metaUpdate();
    }
    startRotate();
  }

  function metaUpdate() {
    var meta = 'At the door';
    if (visits.length > 1) meta = (index + 1) + ' of ' + visits.length + '  -  ' + meta;
    metaEl.textContent = meta;
  }

  function pruneExpired() {
    var t = serverNow();
    var keep = [];
    for (var i = 0; i < visits.length; i++) {
      if (visits[i].expires_at * 1000 > t) keep.push(visits[i]);
    }
    if (keep.length !== visits.length) setVisits(keep);
  }

  function onSuccess(data) {
    failures = 0;
    lastOk = nowMs();
    dotEl.style.display = 'none';
    offset = data.now * 1000 - nowMs();
    setVisits(data.visits || []);
    updateDiag('Connected to server');
  }

  function onFailure() {
    failures++;
    if (failures >= 3) dotEl.style.display = 'block';   // tiny dim dot: server unreachable
    updateDiag('Cannot reach server (' + failures + ' failed polls)');
  }

  function poll() {
    var xhr = new XMLHttpRequest();
    var url = '/api/display/' + encodeURIComponent(floor) +
              '?key=' + encodeURIComponent(key) + '&_=' + nowMs();
    xhr.open('GET', url, true);
    try { xhr.timeout = 8000; } catch (e) { /* very old browsers */ }
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      if (xhr.status === 200) {
        var data = null;
        try { data = JSON.parse(xhr.responseText); } catch (e) { data = null; }
        if (data) { onSuccess(data); } else { onFailure(); }
      } else {
        onFailure();
      }
      setTimeout(poll, POLL_MS);
    };
    try {
      xhr.send();
    } catch (e) {
      onFailure();
      setTimeout(poll, POLL_MS);
    }
  }

  // Guests expire on the TV even if the network drops.
  setInterval(pruneExpired, 1000);

  // Reload now and then to clear any leaked memory, but only while online.
  function scheduleReload() {
    setTimeout(function () {
      if (failures === 0 && lastOk > 0) { window.location.reload(); }
      else { scheduleReload(); }
    }, RELOAD_MS);
  }
  scheduleReload();

  updateDiag('Starting...');
  poll();
})();
