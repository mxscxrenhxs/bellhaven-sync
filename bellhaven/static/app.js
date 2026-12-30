/* A few small helpers. The page also works with this file turned off: every button is a normal form button. */
(function () {
  var root = document.documentElement;
  var HOLD = 750; // milliseconds, same as --hold in app.css

  // Hold to approve. Approving writes to the CRM, so a stray click must not be enough.
  document.querySelectorAll('.yes-btn').forEach(function (button) {
    var form = button.form, panel = document.querySelector('.work'), hint = panel.querySelector('.hint');
    var timer = 0, sent = false;

    function lock() {
      sent = true;
      button.setAttribute('aria-disabled', 'true');
      button.querySelector('.held').textContent = 'Writing';
      button.querySelector('.rest').textContent = ' to the CRM';
      hint.textContent = 'Writing the change, then reading it back to check it.';
    }
    function start() {
      if (timer || sent) return;
      hint.textContent = 'Keep holding. Let go to cancel.';
      panel.classList.add('fresh');   // start the fill from empty, even right after letting go
      void button.offsetWidth;
      panel.classList.remove('fresh');
      panel.classList.add('holding');
      timer = setTimeout(function () { timer = 0; lock(); form.submit(); }, HOLD);
    }
    function stop() {
      if (!timer) return;
      clearTimeout(timer);
      timer = 0;
      panel.classList.remove('holding');
      hint.textContent = 'You let go early, so nothing was written.';
    }
    button.addEventListener('pointerdown', function (e) {
      if (button.hasPointerCapture(e.pointerId)) button.releasePointerCapture(e.pointerId);   // so sliding a finger off cancels
      if (e.button === 0) start();
    });
    ['pointerup', 'pointerleave', 'pointercancel'].forEach(function (name) {
      button.addEventListener(name, stop);
    });
    button.addEventListener('contextmenu', function (e) { if (timer) e.preventDefault(); });
    button.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (!e.repeat) start(); } });
    button.addEventListener('keyup', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); stop(); } });
    button.addEventListener('blur', stop);
    // A quick mouse click is ignored. A click with detail 0 comes from a screen reader or voice control, which can't hold, so it counts.
    button.addEventListener('click', function (e) { if (e.detail > 0 || sent) e.preventDefault(); });
    form.addEventListener('submit', lock);
  });

  // One decision per click, even on a double click.
  document.querySelectorAll('form[action="/reject"]').forEach(function (form) {
    form.addEventListener('submit', function (e) { if (form.sent) e.preventDefault(); form.sent = true; });
  });

  // While a scan runs, show the shape of what is coming.
  var scan = document.querySelector('form[action="/scan"]');
  scan.addEventListener('submit', function (e) {
    if (scan.sent) return e.preventDefault();
    scan.sent = true;
    var button = scan.querySelector('button');
    button.setAttribute('aria-disabled', 'true');
    button.textContent = 'Scanning';
    setTimeout(function () { root.classList.add('scanning'); }, 300);
  });

  // Left and right arrows walk through the findings.
  document.addEventListener('keydown', function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    var link = e.key === 'ArrowLeft' ? document.querySelector('[rel=prev]') : e.key === 'ArrowRight' ? document.querySelector('[rel=next]') : null;
    if (link && !document.querySelector('.holding')) link.click();
  });

  // Coming back with the browser's Back button must not show a half-pressed page.
  window.addEventListener('pageshow', function (e) { if (e.persisted) location.reload(); });
})();
