(function () {
  'use strict';

  var app = document.getElementById('app');
  var token = app.getAttribute('data-token');
  var state = { phone: '', name: '', blob: null };
  var panels = {
    1: document.getElementById('step1'),
    2: document.getElementById('step2'),
    3: document.getElementById('step3'),
    4: document.getElementById('done')
  };
  var dots = document.getElementById('dots').children;

  function go(n) {
    for (var k in panels) {
      if (panels.hasOwnProperty(k)) panels[k].className = panels[k].className.replace(' active', '');
    }
    panels[n].className += ' active';
    for (var i = 0; i < dots.length; i++) dots[i].className = i < Math.min(n, 3) ? 'on' : '';
    window.scrollTo(0, 0);
  }

  function normalizePhone(raw) {
    var d = String(raw || '').replace(/\D/g, '');
    if (d.length === 12 && d.indexOf('91') === 0) d = d.slice(2);
    else if (d.length === 11 && d.charAt(0) === '0') d = d.slice(1);
    return /^[6-9]\d{9}$/.test(d) ? d : null;
  }

  function cleanName(raw) {
    var n = String(raw || '').replace(/\s+/g, ' ').replace(/^\s+|\s+$/g, '');
    return n.length >= 2 && n.length <= 60 ? n : null;
  }

  // Step 1: phone
  panels[1].addEventListener('submit', function (e) {
    e.preventDefault();
    var p = normalizePhone(document.getElementById('phone').value);
    if (!p) {
      document.getElementById('err1').textContent = 'Please enter a valid 10-digit mobile number.';
      return;
    }
    document.getElementById('err1').textContent = '';
    state.phone = p;
    go(2);
    document.getElementById('name').focus();
  });

  // Step 2: name
  panels[2].addEventListener('submit', function (e) {
    e.preventDefault();
    var n = cleanName(document.getElementById('name').value);
    if (!n) {
      document.getElementById('err2').textContent = 'Please enter your name.';
      return;
    }
    document.getElementById('err2').textContent = '';
    state.name = n;
    go(3);
  });

  var backs = document.querySelectorAll('[data-back]');
  for (var b = 0; b < backs.length; b++) {
    backs[b].addEventListener('click', function () {
      go(parseInt(this.getAttribute('data-back'), 10));
    });
  }

  // Step 3: photo
  var preview = document.getElementById('preview');
  var sendBtn = document.getElementById('send');
  var err3 = document.getElementById('err3');
  var previewUrl = null;

  function compress(file, cb) {
    var url = URL.createObjectURL(file);
    var img = new Image();
    img.onload = function () {
      var max = 1024;
      var w = img.naturalWidth, h = img.naturalHeight;
      var s = Math.min(1, max / Math.max(w, h));
      var c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(w * s));
      c.height = Math.max(1, Math.round(h * s));
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      if (c.toBlob) {
        c.toBlob(function (blob) { cb(blob || file); }, 'image/jpeg', 0.82);
      } else {
        cb(file);
      }
    };
    img.onerror = function () { URL.revokeObjectURL(url); cb(file); };
    img.src = url;
  }

  function onPicked(input) {
    var file = input.files && input.files[0];
    if (!file) return;
    err3.textContent = '';
    sendBtn.disabled = true;
    compress(file, function (blob) {
      state.blob = blob;
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(blob);
      preview.style.backgroundImage = 'url("' + previewUrl + '")';
      preview.className = 'preview has';
      sendBtn.disabled = false;
    });
    input.value = '';
  }
  document.getElementById('cam').addEventListener('change', function () { onPicked(this); });
  document.getElementById('gallery').addEventListener('change', function () { onPicked(this); });

  panels[3].addEventListener('submit', function (e) {
    e.preventDefault();
    if (!state.blob) {
      err3.textContent = 'Please add a photo first.';
      return;
    }
    sendBtn.disabled = true;
    sendBtn.textContent = 'Sending...';
    err3.textContent = '';

    var fd = new FormData();
    fd.append('token', token);
    fd.append('phone', state.phone);
    fd.append('name', state.name);
    fd.append('photo', state.blob, 'photo.jpg');

    fetch('/api/visit', { method: 'POST', body: fd })
      .then(function (r) {
        return r.json().then(function (j) { return { ok: r.ok, body: j }; },
                             function () { return { ok: r.ok, body: {} }; });
      })
      .then(function (res) {
        if (res.ok) {
          document.getElementById('who').textContent = state.name;
          go(4);
        } else {
          err3.textContent = res.body.error || 'Something went wrong. Please try again.';
          sendBtn.disabled = false;
          sendBtn.textContent = 'Submit';
        }
      })
      .catch(function () {
        err3.textContent = 'Network problem. Please check your connection and try again.';
        sendBtn.disabled = false;
        sendBtn.textContent = 'Submit';
      });
  });
})();
