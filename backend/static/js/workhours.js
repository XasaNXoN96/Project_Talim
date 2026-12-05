/* «Keldi-ketdi»: the camera and the position are used ONLY when a button is pressed (never in the background).
   The picture is taken from a live preview, shrunk and sent with the press; nothing is stored in the browser. No inline script (strict CSP). */
(function () {
  'use strict';
  var root = document.getElementById('wh');
  if (!root) return;
  var form = root.querySelector('form[data-wh-form]');
  var panel = document.getElementById('wh-camera');
  var video = document.getElementById('wh-video');
  var msg = document.getElementById('wh-msg');
  var needPhoto = root.dataset.photo === '1', needGeo = root.dataset.geo === '1';
  var stream = null, action = null, pos = null;
  var T = root.dataset;
  var say = function (text, bad) { msg.textContent = text; msg.hidden = !text; msg.className = 'alert ' + (bad ? 'err' : 'ok'); };
  var stop = function () { if (stream) { stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; } panel.hidden = true; setButtons(true); };
  var setButtons = function (on) { form.querySelectorAll('button[data-act]').forEach(function (b) { b.disabled = !on || b.dataset.off === '1'; }); };
  var csrf = function () { var i = form.querySelector('input[name=csrfmiddlewaretoken]'); return i ? i.value : ''; };

  var send = function (blob) {
    var fd = new FormData();
    fd.append('action', action);
    if (blob) fd.append('photo', blob, 'p.jpg');
    if (pos) { fd.append('lat', pos.latitude); fd.append('lng', pos.longitude); fd.append('acc', pos.accuracy || 0); }
    fd.append('csrfmiddlewaretoken', csrf());
    say(T.sending, false);
    fetch(form.action || window.location.href, { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' }, credentials: 'same-origin' })
      .then(function (r) { return r.json().catch(function () { return { ok: false, error: T.failed }; }); })
      .then(function (d) { if (d.ok) { window.location.reload(); } else { say(d.error || T.failed, true); stop(); } })
      .catch(function () { say(T.failed, true); stop(); });
  };

  var capture = function () {
    var w = video.videoWidth || 640, h = video.videoHeight || 480, k = Math.min(1, 640 / Math.max(w, h));
    var c = document.createElement('canvas'); c.width = Math.round(w * k); c.height = Math.round(h * k);
    c.getContext('2d').drawImage(video, 0, 0, c.width, c.height);
    var shot = document.getElementById('wh-shot'); shot.disabled = true;
    c.toBlob(function (blob) { stop(); if (!blob) { say(T.failed, true); return; } send(blob); }, 'image/jpeg', 0.82);
  };

  var readPosition = function (done) {
    if (!needGeo) { done(); return; }
    if (!('geolocation' in navigator)) { say(T.nogeo, true); stop(); return; }
    say(T.locating, false);
    navigator.geolocation.getCurrentPosition(function (p) { pos = p.coords; say('', false); done(); },
      function () { say(T.nogeo, true); stop(); }, { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
  };

  form.querySelectorAll('button[data-act]').forEach(function (b) {
    b.addEventListener('click', function (e) {
      e.preventDefault();
      action = b.dataset.act; pos = null; setButtons(false);
      readPosition(function () {
        if (!needPhoto) { send(null); return; }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { say(T.nocam, true); stop(); return; }
        navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 640 } }, audio: false }).then(function (s) {
          stream = s; video.srcObject = s; panel.hidden = false; document.getElementById('wh-shot').disabled = false;
          video.play().catch(function () {});
        }).catch(function () { say(T.nocam, true); stop(); });
      });
    });
  });
  document.getElementById('wh-shot').addEventListener('click', capture);
  document.getElementById('wh-cancel').addEventListener('click', function () { say('', false); stop(); });
})();
