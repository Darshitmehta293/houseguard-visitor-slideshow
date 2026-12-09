(function () {
  'use strict';

  var currentTab = 'live';
  var pendingCount = 0;
  var baseTitle = document.title;
  var knownPending = {};
  var firstLoad = true;

  function $(id) { return document.getElementById(id); }

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    var k;
    if (attrs) {
      for (k in attrs) {
        if (!attrs.hasOwnProperty(k)) continue;
        if (k === 'class') n.className = attrs[k];
        else if (k === 'text') n.textContent = attrs[k];
        else if (k === 'onclick') n.onclick = attrs[k];
        else n.setAttribute(k, attrs[k]);
      }
    }
    (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  }

  function api(method, url, body) {
    var opts = { method: method, credentials: 'same-origin', headers: {} };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(url, opts).then(function (r) {
      if (r.status === 401) { window.location.reload(); throw new Error('login'); }
      return r.json().then(function (j) {
        if (!r.ok) { var e = new Error(j.error || 'Request failed'); e.data = j; throw e; }
        return j;
      });
    });
  }

  function ago(ts) {
    var s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (s < 60) return s + 's ago';
    if (s < 3600) return Math.floor(s / 60) + 'm ago';
    if (s < 86400) return Math.floor(s / 3600) + 'h ago';
    return Math.floor(s / 86400) + 'd ago';
  }

  function when(ts) {
    return ts ? new Date(ts * 1000).toLocaleString() : '-';
  }

  function openPhoto(url) {
    if (!url) return;
    var lb = $('lightbox');
    lb.querySelector('img').src = url;
    lb.hidden = false;
  }
  $('lightbox').onclick = function () { this.hidden = true; };

  // ---- tabs ----
  var tabButtons = document.querySelectorAll('#tabs button');
  Array.prototype.forEach.call(tabButtons, function (b) {
    b.onclick = function () { switchTab(b.getAttribute('data-tab')); };
  });

  function switchTab(name) {
    currentTab = name;
    Array.prototype.forEach.call(tabButtons, function (b) {
      b.className = b.getAttribute('data-tab') === name ? 'on' : '';
    });
    ['live', 'history', 'visitors', 'settings'].forEach(function (t) {
      $('tab-' + t).className = 'tab' + (t === name ? ' on' : '');
    });
    refreshCurrent();
  }

  // ---- live ----
  function decide(id, action) {
    var verb = action === 'approve' ? 'Approve' : 'Deny and block this number';
    if (action === 'deny' && !window.confirm(verb + '?')) return;
    api('POST', '/api/admin/visits/' + id + '/decide', { action: action })
      .then(loadLive)
      .catch(function (e) { window.alert(e.message); loadLive(); });
  }

  function liveCard(v) {
    var ph = el('div', { 'class': 'ph' });
    if (v.photo) ph.style.backgroundImage = 'url("' + v.photo + '")';
    ph.onclick = function () { openPhoto(v.photo); };
    var left = Math.max(0, v.expires_at - Math.floor(Date.now() / 1000));
    return el('div', { 'class': 'card' }, [
      ph,
      el('div', { 'class': 'body' }, [
        el('p', { 'class': 'nm', text: v.name }),
        el('p', { 'class': 'meta', text: v.phone + '  -  ' + ago(v.created_at) +
                                         '  -  on TVs for ' + Math.ceil(left / 60) + ' more min' }),
        el('div', { 'class': 'row' }, [
          el('button', { 'class': 'btn ok', text: 'Approve', onclick: function () { decide(v.id, 'approve'); } }),
          el('button', { 'class': 'btn no', text: 'Deny', onclick: function () { decide(v.id, 'deny'); } })
        ])
      ])
    ]);
  }

  function loadLive() {
    return api('GET', '/api/admin/visits?status=pending').then(function (d) {
      var grid = $('live-grid');
      grid.innerHTML = '';
      var fresh = false;
      var seen = {};
      d.visits.forEach(function (v) {
        grid.appendChild(liveCard(v));
        seen[v.id] = true;
        if (!knownPending[v.id]) fresh = true;
      });
      knownPending = seen;
      pendingCount = d.visits.length;
      $('live-empty').hidden = pendingCount > 0;
      var badge = $('badge');
      badge.hidden = pendingCount === 0;
      badge.textContent = pendingCount;
      document.title = pendingCount ? '(' + pendingCount + ') ' + baseTitle : baseTitle;
      if (fresh && !firstLoad) beep();
      firstLoad = false;
    });
  }

  function beep() {
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      var ctx = new Ctx();
      var o = ctx.createOscillator();
      o.frequency.value = 880;
      o.connect(ctx.destination);
      o.start();
      setTimeout(function () { o.stop(); ctx.close(); }, 250);
    } catch (e) { /* browser blocked audio until the page is clicked */ }
  }

  // ---- history ----
  function loadHistory() {
    var status = $('filter').value;
    return api('GET', '/api/admin/visits?status=' + encodeURIComponent(status)).then(function (d) {
      var tb = $('history-table').querySelector('tbody');
      tb.innerHTML = '';
      d.visits.forEach(function (v) {
        var img = el('img', { alt: '' });
        if (v.photo) { img.src = v.photo; img.onclick = function () { openPhoto(v.photo); }; }
        else { img = el('span', { 'class': 'muted', text: 'removed' }); }
        tb.appendChild(el('tr', null, [
          el('td', null, [img]),
          el('td', { text: v.name }),
          el('td', { text: v.phone }),
          el('td', { text: when(v.created_at) }),
          el('td', null, [el('span', { 'class': 'tag ' + v.status, text: v.status })])
        ]));
      });
      if (!d.visits.length) {
        tb.appendChild(el('tr', null, [el('td', { colspan: '5', 'class': 'muted', text: 'Nothing here yet.' })]));
      }
    });
  }
  $('filter').onchange = loadHistory;

  // ---- visitors ----
  function loadVisitors() {
    return api('GET', '/api/admin/visitors').then(function (d) {
      var tb = $('visitors-table').querySelector('tbody');
      tb.innerHTML = '';
      d.visitors.forEach(function (p) {
        var btn = el('button', {
          'class': 'btn small',
          text: p.blocked ? 'Unblock' : 'Block',
          onclick: function () {
            api('POST', '/api/admin/visitors/' + p.id + '/block', { blocked: !p.blocked }).then(loadVisitors);
          }
        });
        tb.appendChild(el('tr', null, [
          el('td', { text: p.name }),
          el('td', { text: p.phone }),
          el('td', { text: String(p.visit_count) }),
          el('td', { text: when(p.last_visit) }),
          el('td', null, [el('span', { 'class': 'tag ' + (p.blocked ? 'blocked' : 'approved'),
                                       text: p.blocked ? 'blocked' : 'ok' })]),
          el('td', null, [btn])
        ]));
      });
      if (!d.visitors.length) {
        tb.appendChild(el('tr', null, [el('td', { colspan: '6', 'class': 'muted', text: 'No visitors yet.' })]));
      }
    });
  }

  // ---- settings ----
  function copyText(text, btn) {
    function done() { var o = btn.textContent; btn.textContent = 'Copied'; setTimeout(function () { btn.textContent = o; }, 1200); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { window.prompt('Copy this link:', text); });
    } else {
      window.prompt('Copy this link:', text);
    }
  }

  // partial = true only refreshes the TV online/offline list, so the QR image
  // and the expiry box the admin may be typing in are not reset every few seconds.
  function loadSettings(partial) {
    return api('GET', '/api/admin/settings').then(function (s) {
      if (partial !== true) {
        $('guest-url').textContent = s.guest_url;
        $('qr').src = '/admin/qr.png?t=' + Date.now();
        $('local-warn').hidden = !s.local_only;
        $('expiry').value = s.expiry_minutes;
        $('retention').textContent = 'Photos and details are kept for ' + s.retention_days +
          ' days, then the photo is deleted automatically.';
      }
      var box = $('displays');
      box.innerHTML = '';
      s.displays.forEach(function (d) {
        var copy = el('button', { 'class': 'btn small', text: 'Copy link' });
        copy.onclick = function () { copyText(d.url, copy); };
        var testLink = el('a', { href: d.url + '&test=1', target: '_blank', rel: 'noopener', text: 'Test' });
        box.appendChild(el('div', { 'class': 'disp' }, [
          el('span', { 'class': 'dotstat' + (d.online ? ' on' : '') }),
          el('strong', { text: 'Floor ' + d.floor }),
          el('span', { 'class': 'muted', text: d.online ? 'online' :
                       (d.last_seen ? 'last seen ' + ago(d.last_seen) : 'never connected') }),
          copy, testLink
        ]));
      });
    });
  }

  $('regen').onclick = function () {
    if (!window.confirm('The old printed QR code will stop working. Continue?')) return;
    api('POST', '/api/admin/qr/regenerate', {}).then(loadSettings);
  };

  $('save-expiry').onclick = function () {
    var msg = $('expiry-msg');
    api('POST', '/api/admin/settings', { expiry_minutes: parseInt($('expiry').value, 10) })
      .then(function () { msg.textContent = 'Saved'; setTimeout(function () { msg.textContent = ''; }, 1500); })
      .catch(function (e) { msg.textContent = e.message; });
  };

  function refreshCurrent() {
    var fn = { live: loadLive, history: loadHistory, visitors: loadVisitors, settings: loadSettings }[currentTab];
    return fn();
  }

  // The live list always refreshes (so the badge stays right); other tabs on demand.
  setInterval(function () {
    loadLive().catch(function () {});
    if (currentTab === 'settings') loadSettings(true).catch(function () {});
  }, 3000);

  loadLive().catch(function () {});
})();
