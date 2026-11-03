(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { admin: null, current: null, summary: null, timer: null, listRequestId: 0 };
  const statusLabels = {
    ready: 'Ready', generating: 'Generating', paid: 'Paid, queued', generation_failed: 'Failed, need retry',
    awaiting_payment: 'Awaiting payment', payment_failed: 'Payment failed', cancelled: 'Not started',
  };
  const eventLabels = {
    order_created: 'Order started', provider_order_created: 'Razorpay order created', payment_verified: 'Payment verified',
    payment_seen_again: 'Payment confirmed again', extra_payment_needs_refund: 'Extra payment received: refund it',
    plan_generated: 'Plan generated', generation_failed: 'Generation failed', link_reissued: 'New private link issued',
    refund_none: 'Refund cleared', refund_requested: 'Refund requested', refund_refunded: 'Refunded',
    test_order_created: 'Free test plan created', 'payment.failed': 'Razorpay: payment failed',
  };

  function hasPermission(permission) {
    const permissions = state.admin?.permissions || [];
    return permissions.includes('*') || permissions.includes(permission);
  }

  function csrfToken() {
    const part = document.cookie.split(';').map((item) => item.trim()).find((item) =>
      item.startsWith('gravity_admin_csrf=') || item.startsWith('__Host-gravity_admin_csrf=')
    );
    return part ? decodeURIComponent(part.slice(part.indexOf('=') + 1)) : '';
  }

  async function api(path, options = {}) {
    const request = { credentials: 'same-origin', ...options };
    request.headers = { Accept: 'application/json', ...(options.headers || {}) };
    if (options.body && typeof options.body !== 'string') {
      request.body = JSON.stringify(options.body);
      request.headers['Content-Type'] = 'application/json';
    }
    if (request.method && !['GET', 'HEAD'].includes(request.method)) {
      request.headers['X-CSRF-Token'] = csrfToken();
    }
    const response = await fetch(path, request);
    if (options.raw && response.ok) return response;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) await window.GravityAdminCore?.refreshSession?.();
      const error = new Error(data.message || data.error || `HTTP ${response.status}`);
      error.status = response.status;
      error.payload = data;
      throw error;
    }
    return data;
  }

  function flash(message, kind = 'ok') {
    const node = $('flash');
    node.textContent = message;
    node.className = `flash ${kind}`;
    node.hidden = false;
    window.clearTimeout(node._dietTimer);
    node._dietTimer = window.setTimeout(() => { node.hidden = true; }, 5000);
  }

  function setBusy(button, busy, busyLabel) {
    if (!button) return;
    if (busy) {
      button.dataset.idleLabel = button.textContent;
      button.textContent = busyLabel;
      button.disabled = true;
    } else {
      button.textContent = button.dataset.idleLabel || button.textContent;
      button.disabled = false;
    }
  }

  const rupees = (paise) => `₹${(Number(paise || 0) / 100).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
  const when = (seconds) => (seconds ? new Date(seconds * 1000).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : '—');
  const usd = (micro) => (micro === null || micro === undefined ? '—' : `$${(micro / 1e6).toFixed(micro >= 100000 ? 2 : 4)}`);

  function cell(text, className) {
    const td = document.createElement('td');
    td.textContent = text;
    if (className) td.className = className;
    return td;
  }

  function fact(list, label, value) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value === null || value === undefined || value === '' ? '—' : String(value);
    list.append(dt, dd);
  }

  async function renderSummary() {
    try {
      const { summary } = await api('/api/admin/diet-plans/summary');
      state.summary = summary;
      const parts = [];
      parts.push(summary.enabled ? 'Live: buyers can pay and get plans.' : 'Not live: the website shows "opens soon".');
      if (!summary.featureSwitch) parts.push('Feature switch DIET_PLAN_ENABLED is off.');
      if (!summary.paymentsConfigured) parts.push('Razorpay keys are missing.');
      if (!summary.aiConfigured) parts.push('AI key (ANTHROPIC_API_KEY) is missing.');
      parts.push(`Payments: Razorpay ${summary.paymentMode} mode. AI model: ${summary.aiModel}. Price ${rupees(summary.pricePaise)}.`);
      $('dietAdminStatusText').textContent = parts.join(' ');
      $('dietAdminStatus').classList.toggle('is-live', summary.enabled);
      $('dietSold').textContent = String(summary.sold);
      $('dietNet').textContent = rupees(summary.netPaise);
      $('dietReady').textContent = String(summary.ready);
      $('dietFailed').textContent = String(summary.failed);
      $('dietPending').textContent = String(summary.pending);
      $('dietAwaiting').textContent = String(summary.awaitingPayment);
      $('dietAiCost').textContent = usd(summary.aiCostMicrousd);
      $('dietReviewsCount').textContent = String(summary.openReviews);
      const alerts = $('dietAlerts');
      alerts.hidden = !summary.extraPaymentAlerts;
      alerts.textContent = summary.extraPaymentAlerts
        ? `${summary.extraPaymentAlerts} buyer(s) paid twice for one plan. Open the order history, refund the extra payment in Razorpay, then record it.`
        : '';
    } catch (error) {
      $('dietAdminStatusText').textContent = error.status === 403 ? 'Your role cannot view AI diet plan sales.' : 'AI diet plan summary is temporarily unavailable.';
    }
  }

  async function renderList() {
    const requestId = ++state.listRequestId;
    const panel = $('dietOrdersPanel');
    panel.setAttribute('aria-busy', 'true');
    const params = new URLSearchParams({ limit: '200' });
    if ($('dietSearch').value.trim()) params.set('q', $('dietSearch').value.trim());
    if ($('dietStatusFilter').value) params.set('status', $('dietStatusFilter').value);
    try {
      const { orders } = await api(`/api/admin/diet-plans?${params}`);
      if (requestId !== state.listRequestId) return;
      const body = $('dietOrdersBody');
      body.replaceChildren();
      if (!orders.length) {
        const row = document.createElement('tr');
        const td = cell('No diet plan orders yet.', 'empty');
        td.colSpan = 5;
        row.append(td);
        body.append(row);
      }
      orders.forEach((order) => {
        const row = document.createElement('tr');
        row.tabIndex = 0;
        row.className = 'clickable';
        const plan = cell(`${order.reference}${order.source === 'admin_test' ? ' (test)' : ''}`);
        const buyer = cell(`${order.buyerName} · ${order.buyerPhone}`);
        const status = cell(statusLabels[order.status] || order.status, `status-${order.status}`);
        const paymentText = order.source === 'admin_test'
          ? 'Free test'
          : `${rupees(order.amountPaise)}${order.providerPaymentId ? ' paid' : ''}${order.refundStatus !== 'none' ? ` · ${order.refundStatus}` : ''}`;
        row.append(plan, buyer, status, cell(paymentText), cell(when(order.createdAt)));
        const open = () => openDetail(order.id);
        row.addEventListener('click', open);
        row.addEventListener('keydown', (event) => { if (event.key === 'Enter') open(); });
        body.append(row);
      });
    } catch (error) {
      if (requestId === state.listRequestId) flash(error.status === 403 ? 'Your role cannot view AI diet plans.' : 'Diet plan orders could not be loaded.', 'error');
    } finally {
      if (requestId === state.listRequestId) panel.setAttribute('aria-busy', 'false');
    }
  }

  async function renderReviews() {
    const panel = $('dietReviewsPanel');
    if (!hasPermission('diet.manage')) {
      panel.hidden = true;
      return;
    }
    try {
      const { reviews } = await api('/api/admin/diet-plans/reviews');
      panel.hidden = reviews.length === 0;
      const body = $('dietReviewsBody');
      body.replaceChildren();
      reviews.forEach((review) => {
        const row = document.createElement('tr');
        const select = document.createElement('select');
        select.setAttribute('aria-label', `Status for ${review.reference}`);
        ['open', 'contacted', 'closed'].forEach((value) => {
          const option = document.createElement('option');
          option.value = value;
          option.textContent = value[0].toUpperCase() + value.slice(1);
          option.selected = value === review.status;
          select.append(option);
        });
        select.addEventListener('change', async () => {
          try {
            await api(`/api/admin/diet-plans/reviews/${encodeURIComponent(review.id)}`, { method: 'PATCH', body: { status: select.value } });
            flash('Review request updated.');
            renderSummary();
          } catch (error) {
            flash('Review request could not be updated.', 'error');
          }
        });
        const statusCell = document.createElement('td');
        statusCell.append(select);
        row.append(cell(review.reference), cell(`${review.buyerName} · ${review.buyerPhone}`), cell(review.reasons.join(', ')), statusCell, cell(when(review.createdAt)));
        body.append(row);
      });
    } catch (error) {
      panel.hidden = true;
    }
  }

  function renderDetail(order) {
    state.current = order;
    $('dietDetail').hidden = false;
    $('dietDetailReference').textContent = `${order.reference}${order.source === 'admin_test' ? ' (free test)' : ''}`;
    const facts = $('dietFacts');
    facts.replaceChildren();
    fact(facts, 'Status', statusLabels[order.status] || order.status);
    fact(facts, 'Buyer', order.buyerName);
    fact(facts, 'Mobile', order.buyerPhone);
    fact(facts, 'Matched member', order.customerId ? 'Yes (same mobile)' : 'No');
    fact(facts, 'Goal / diet', `${order.goal} · ${order.dietType}`);
    fact(facts, 'Amount', order.source === 'admin_test' ? 'Free test' : rupees(order.amountPaise));
    fact(facts, 'Razorpay order', order.providerOrderId);
    fact(facts, 'Razorpay payment', order.providerPaymentId);
    fact(facts, 'Payment confirmed with Razorpay', order.providerPaymentId ? (order.paymentConfirmed ? 'Yes' : 'Signature only, awaiting confirmation') : '—');
    fact(facts, 'Paid', when(order.paidAt));
    fact(facts, 'Generated', when(order.generatedAt));
    fact(facts, 'Generation attempts', order.generationAttempts);
    fact(facts, 'Last error', order.lastErrorCode);
    fact(facts, 'AI model / cost', order.aiModel ? `${order.aiModel} · ${usd(order.aiCostMicrousd)}` : '—');
    fact(facts, 'Refund', order.refundStatus === 'none' ? 'None' : `${order.refundStatus}${order.refundReference ? ` (${order.refundReference})` : ''}`);
    const targets = order.targets || {};
    fact(facts, 'Daily targets', targets.calories ? `${targets.calories} kcal · ${targets.proteinG} g protein` : '—');

    $('dietRetry').hidden = !(hasPermission('diet.manage') && ['generation_failed', 'paid'].includes(order.status));
    $('dietPdf').hidden = !(hasPermission('diet.manage') && order.pdfAvailable);
    $('dietReissue').hidden = !(hasPermission('payments.record') && !['cancelled'].includes(order.status));
    $('dietLinkBox').hidden = true;
    const canRefund = hasPermission('payments.record') && order.source === 'paid' && ['paid', 'generating', 'ready', 'generation_failed'].includes(order.status);
    $('dietRefundForm').hidden = !canRefund;
    $('dietRefundStatus').value = order.refundStatus;
    $('dietRefundReference').value = order.refundReference || '';

    const inputs = order.inputs;
    $('dietInputs').hidden = !inputs;
    const list = $('dietInputFacts');
    list.replaceChildren();
    if (inputs) {
      fact(list, 'Age / sex', `${inputs.age} · ${inputs.sex}`);
      fact(list, 'Height / weight', `${inputs.heightCm} cm · ${inputs.weightKg} kg`);
      fact(list, 'Target weight', inputs.targetWeightKg ? `${inputs.targetWeightKg} kg` : '—');
      fact(list, 'Activity / training', `${inputs.activity} · ${inputs.trainingTime}`);
      fact(list, 'Meals / budget / style', `${inputs.mealsPerDay} · ${inputs.budget} · ${inputs.cuisine}`);
      fact(list, 'Allergies', (inputs.allergies || []).join(', ') || 'None');
      fact(list, "Doesn't eat", (inputs.avoidFoods || []).join(', ') || 'None');
    }

    const events = $('dietEvents');
    events.replaceChildren();
    (order.events || []).forEach((event) => {
      const li = document.createElement('li');
      const detail = event.detail?.code ? ` (${event.detail.code})` : event.detail?.paymentId ? ` (${event.detail.paymentId})` : '';
      li.textContent = `${when(event.at)} · ${eventLabels[event.type] || event.type}${detail} · ${event.actor}`;
      events.append(li);
    });
  }

  async function openDetail(id) {
    try {
      const { order } = await api(`/api/admin/diet-plans/${encodeURIComponent(id)}`);
      renderDetail(order);
      $('dietDetail').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) {
      flash(error.status === 403 ? 'Your role cannot open this plan.' : 'Plan details are temporarily unavailable.', 'error');
    }
  }

  async function refreshCurrent() {
    await Promise.all([renderSummary(), renderList()]);
    if (state.current) await openDetail(state.current.id);
  }

  async function retry() {
    const button = $('dietRetry');
    setBusy(button, true, 'Starting…');
    try {
      await api(`/api/admin/diet-plans/${encodeURIComponent(state.current.id)}/retry`, { method: 'POST' });
      flash('Generation restarted. It usually takes one to two minutes.');
      window.setTimeout(refreshCurrent, 4000);
    } catch (error) {
      flash(error.payload?.message || 'Generation could not be restarted.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  async function downloadPdf() {
    const button = $('dietPdf');
    setBusy(button, true, 'Preparing…');
    try {
      const response = await api(`/api/admin/diet-plans/${encodeURIComponent(state.current.id)}/pdf`, { raw: true });
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `Diet-Plan-${state.current.reference}.pdf`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
      flash('PDF could not be downloaded.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  function showLink(token, phone, reference) {
    const base = state.summary?.planPageUrl || '';
    const link = `${base}#plan=${token}`;
    $('dietLinkInput').value = link;
    const digits = String(phone || '').replace(/\D/g, '');
    const text = `Your ${document.title.split('|')[0].trim() || 'gym'} diet plan ${reference}: ${link}`;
    $('dietLinkWhatsapp').href = `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;
    $('dietLinkBox').hidden = false;
  }

  async function reissue() {
    if (!window.confirm('Create a new private link? The buyer\'s current link will stop working.')) return;
    const button = $('dietReissue');
    setBusy(button, true, 'Creating…');
    try {
      const { accessToken } = await api(`/api/admin/diet-plans/${encodeURIComponent(state.current.id)}/reissue-link`, { method: 'POST' });
      showLink(accessToken, state.current.buyerPhone, state.current.reference);
      flash('New private link created. Send it to the buyer.');
    } catch (error) {
      flash('A new link could not be created.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  async function saveRefund(event) {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button[type="submit"]');
    setBusy(button, true, 'Saving…');
    try {
      const { order } = await api(`/api/admin/diet-plans/${encodeURIComponent(state.current.id)}/refund`, {
        method: 'PATCH', body: { refundStatus: $('dietRefundStatus').value, refundReference: $('dietRefundReference').value },
      });
      flash('Refund status saved.');
      await renderSummary();
      await renderList();
      await openDetail(order.id);
    } catch (error) {
      const fields = error.payload?.fields;
      flash(fields ? Object.values(fields)[0] : 'Refund status could not be saved.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  async function reconcile() {
    const button = $('dietReconcile');
    setBusy(button, true, 'Checking…');
    try {
      const { result } = await api('/api/admin/diet-plans/reconcile', { method: 'POST' });
      flash(`Checked ${result.checked} pending order(s) with Razorpay. Recovered ${result.recovered}. Restarted ${result.resumed} stuck plan(s).`);
      await refreshCurrent();
    } catch (error) {
      flash(error.status === 503 ? 'Razorpay could not be reached. Try again shortly.' : 'Pending payments could not be checked.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  async function exportCsv() {
    try {
      const response = await api('/api/admin/diet-plans/export.csv', { raw: true });
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `diet-plan-sales-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
      flash('Export failed.', 'error');
    }
  }

  async function createTest(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const payload = {
      name: data.get('name'), phone: data.get('phone'), age: Number(data.get('age')), sex: data.get('sex'),
      heightCm: Number(data.get('heightCm')), weightKg: Number(data.get('weightKg')), goal: data.get('goal'),
      activity: data.get('activity'), dietType: data.get('dietType'), mealsPerDay: Number(data.get('mealsPerDay')),
      budget: data.get('budget'), cuisine: 'mixed_indian', trainingTime: 'evening', allergies: data.get('allergies') || '',
      avoidFoods: '', consent: true, health: { conditions: [] },
    };
    const button = form.querySelector('button[type="submit"]');
    setBusy(button, true, 'Generating…');
    try {
      const result = await api('/api/admin/diet-plans/test', { method: 'POST', body: payload });
      flash(`Test plan ${result.order.reference} started. Open it from the list in a minute.`);
      await refreshCurrent();
      await openDetail(result.order.id);
      showLink(result.accessToken, payload.phone, result.order.reference);
    } catch (error) {
      const fields = error.payload?.fields;
      flash(fields ? Object.values(fields)[0] : error.status === 503 ? 'AI generation is not configured yet.' : 'Test plan could not be created.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  function scheduleRender() {
    window.clearTimeout(state.timer);
    state.timer = window.setTimeout(() => { state.timer = null; renderList(); }, 250);
  }

  $('dietRefresh').addEventListener('click', refreshCurrent);
  $('dietReconcile').addEventListener('click', reconcile);
  $('dietExport').addEventListener('click', exportCsv);
  $('dietSearch').addEventListener('input', scheduleRender);
  $('dietStatusFilter').addEventListener('change', renderList);
  $('dietCloseDetail').addEventListener('click', () => { $('dietDetail').hidden = true; state.current = null; });
  $('dietRetry').addEventListener('click', retry);
  $('dietPdf').addEventListener('click', downloadPdf);
  $('dietReissue').addEventListener('click', reissue);
  $('dietRefundForm').addEventListener('submit', saveRefund);
  $('dietTestForm').addEventListener('submit', createTest);

  window.GravityDietPlanAdmin = {
    setAdmin(admin) {
      state.admin = admin;
      $('dietPlansNav').hidden = !hasPermission('payments.read');
      $('dietReconcile').hidden = !hasPermission('payments.record');
      $('dietTestPanel').hidden = admin?.role !== 'owner';
    },
    async renderWorkspace() {
      await Promise.all([renderSummary(), renderList(), renderReviews()]);
    },
  };
})();
