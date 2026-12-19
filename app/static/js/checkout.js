(function () {
  const btn = document.getElementById('payBtn');
  if (!btn) return;
  const d = btn.dataset;
  const csrf = document.querySelector('meta[name=csrf-token]').content;
  const msg = document.getElementById('payMsg');
  const say = (t, cls) => { msg.className = 'mt-3 alert alert-' + (cls || 'info'); msg.textContent = t; msg.classList.remove('d-none'); };
  const post = (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: JSON.stringify(body) }).then(r => r.json());

  btn.addEventListener('click', () => {
    if (!window.Razorpay) return say('Payment SDK failed to load. Check your connection and retry.', 'danger');
    const rzp = new Razorpay({
      key: d.key, order_id: d.order, amount: d.amount, currency: 'INR', name: 'GODS PLAN ESPORTS', description: d.desc,
      prefill: { name: d.name, email: d.email, contact: d.phone }, theme: { color: '#ff2d4a' },
      modal: { ondismiss: () => say('Payment window closed. Your slot stays reserved until the timer ends.', 'warning') },
      handler: resp => {
        btn.disabled = true; say('Verifying your payment securely...', 'info');
        post(d.verifyUrl, resp).then(r => {
          if (r.ok) { say(r.message || 'Payment verified. Slot confirmed!', 'success'); setTimeout(() => location.href = r.redirect, 900); }
          else { say(r.error || 'Verification failed', 'danger'); btn.disabled = false; }
        }).catch(() => { say('Network error while verifying. If money was deducted, your slot will confirm automatically.', 'warning'); });
      }
    });
    rzp.on('payment.failed', r => { post(d.failedUrl, { order_id: d.order, description: (r.error && r.error.description) || '' }); say((r.error && r.error.description) || 'Payment failed. You can retry.', 'danger'); });
    rzp.open();
  });

  const until = new Date(d.until).getTime(); const t = document.getElementById('reserveTimer');
  const iv = setInterval(() => {
    const s = Math.max(0, Math.floor((until - Date.now()) / 1000));
    if (t) t.textContent = String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
    if (s === 0) { clearInterval(iv); btn.disabled = true; say('Reservation expired. Please register again.', 'danger'); }
  }, 1000);
})();
