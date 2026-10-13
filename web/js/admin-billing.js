(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const core = () => window.GravityAdminCore;
  const state = { period: 'monthly', anchor: null, offset: 0, seq: 0, last: null };
  const cash = (paise) => new Intl.NumberFormat('en-IN', {
    style: 'currency', currency: 'INR', maximumFractionDigits: 2
  }).format(Number(paise || 0) / 100);
  const dateLabel = (stamp) => new Date(Number(stamp) * 1000).toLocaleDateString('en-IN', {
    timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: 'numeric'
  });
  const dateTime = (stamp) => new Date(Number(stamp) * 1000).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: 'numeric',
    hour: '2-digit', minute: '2-digit'
  });
  const titlecase = (value) => String(value || 'other').replaceAll('_', ' ')
    .replace(/\b\w/g, (match) => match.toUpperCase());
  function cell(value) {
    const td = document.createElement('td');
    td.textContent = value == null || value === '' ? '—' : String(value);
    return td;
  }
  function buildParams(offset = state.offset) {
    const params = new URLSearchParams({ period: state.period, offset: String(offset) });
    if (state.anchor) params.set('date', state.anchor);
    return params;
  }
  async function renderWorkspace() {
    const seq = ++state.seq;
    const panel = $('billingPanel');
    const rows = $('billingRows');
    if (!panel || !rows) return;
    panel.setAttribute('aria-busy', 'true');
    $('billingStatus').textContent = 'Loading billing records…';
    if (!core()?.hasPermission('payments.read')) {
      $('billingStatus').textContent = 'Billing access requires financial reporting permission.';
      panel.setAttribute('aria-busy', 'false');
      return;
    }
    try {
      const response = await core().api('/api/admin/billing?' + buildParams());
      if (seq !== state.seq) return;
      state.last = response;
      state.anchor = response.startDate;
      const summary = response.summary || {};
      $('billingPeriodTitle').textContent =
        dateLabel(response.startAt) + ' – ' + dateLabel(response.endAt - 1);
      $('billingTimezone').textContent = 'All dates in ' + response.timezone +
        '. Collections use payment dates; outstanding balances are current, not historical.';
      [
        ['billingCollected', summary.collectedPaise],
        ['billingMembership', summary.membershipPaise],
        ['billingPool', summary.poolPaise],
        ['billingKitchen', summary.kitchenPaise],
        ['billingOutstanding', (summary.outstandingMembershipPaise || 0) +
          (summary.outstandingPoolPaise || 0) + (summary.outstandingKitchenPaise || 0)],
        ['billingBilled', summary.membershipBilledPaise],
      ].forEach(([id, amount]) => { $(id).textContent = cash(amount); });
      $('billingTransactions').textContent = String(summary.transactions ?? 0);
      $('billingOperationsMetrics').hidden = !window.NewGymPoolAdmin;
      $('billingMethodList').replaceChildren();
      for (const method of response.methods || []) {
        const line = document.createElement('div');
        line.className = 'billing-method';
        const name = document.createElement('span');
        name.textContent = titlecase(method.method);
        const amount = document.createElement('strong');
        amount.textContent = cash(method.amountPaise);
        line.append(name, amount);
        $('billingMethodList').appendChild(line);
      }
      if (!response.methods?.length) {
        $('billingMethodList').textContent = 'No settled payments in this period.';
      }
      rows.replaceChildren();
      for (const entry of response.transactions || []) {
        const tr = document.createElement('tr');
        tr.append(
          cell(dateTime(entry.paidAt)), cell(titlecase(entry.source)),
          cell(entry.customer), cell(entry.reference), cell(entry.detail),
          cell(titlecase(entry.method)), cell(cash(entry.amountPaise))
        );
        rows.appendChild(tr);
      }
      if (!rows.children.length) {
        const tr = document.createElement('tr');
        const td = cell('No recorded payments for this period.');
        td.colSpan = 7;
        tr.appendChild(td);
        rows.appendChild(tr);
      }
      $('billingPrevPage').disabled = response.offset === 0;
      $('billingNextPage').disabled = !response.hasMore;
      $('billingStatus').textContent = (response.offset + (response.returned ? 1 : 0)) +
        '–' + (response.offset + response.returned) + ' of ' + summary.transactions + ' payments';
      document.querySelectorAll('[data-billing-period]').forEach((button) => {
        const active = button.dataset.billingPeriod === state.period;
        button.setAttribute('aria-selected', String(active));
        button.classList.toggle('active', active);
      });
    } catch (error) {
      if (seq !== state.seq) return;
      rows.replaceChildren();
      $('billingStatus').textContent = 'Cannot load billing report: ' + error.message;
      throw error;
    } finally {
      if (seq === state.seq) panel.setAttribute('aria-busy', 'false');
    }
  }
  async function downloadCSV() {
    const trigger = $('billingDownload');
    trigger.disabled = true;
    try {
      const entries = [];
      let data;
      for (let offset = 0; offset <= 100000; offset += 100) {
        data = await core().api('/api/admin/billing?' + buildParams(offset));
        entries.push(...(data.transactions || []));
        if (!data.hasMore) break;
        if (offset === 100000) throw new Error('Too many transactions to export at once.');
      }
      const csvCell = (value) => {
        let text = String(value ?? '');
        if (/^[=+\-@\t\r]/.test(text)) text = "'" + text;
        return '"' + text.replaceAll('"', '""') + '"';
      };
      const lines = [
        ['Date (IST)', 'Source', 'Customer', 'Bill / Reference', 'Details', 'Method', 'Amount INR'],
        ...entries.map((item) => [
          dateTime(item.paidAt), titlecase(item.source), item.customer, item.reference,
          item.detail, titlecase(item.method), (Number(item.amountPaise) / 100).toFixed(2)
        ])
      ];
      const blob = new Blob(['\uFEFF' + lines.map((line) =>
        line.map(csvCell).join(',')).join('\r\n')], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'billing-' + state.period + '-' + data.startDate + '.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      $('billingStatus').textContent = 'CSV export failed: ' + error.message;
    } finally {
      trigger.disabled = false;
    }
  }
  document.querySelectorAll('[data-billing-period]').forEach((button) => {
    button.addEventListener('click', () => {
      state.period = button.dataset.billingPeriod;
      state.anchor = null;
      state.offset = 0;
      renderWorkspace().catch(() => {});
    });
  });
  $('billingPrevious').addEventListener('click', () => {
    if (!state.last) return;
    state.anchor = state.last.previousAnchor;
    state.offset = 0;
    renderWorkspace().catch(() => {});
  });
  $('billingNext').addEventListener('click', () => {
    if (!state.last) return;
    state.anchor = state.last.nextAnchor;
    state.offset = 0;
    renderWorkspace().catch(() => {});
  });
  $('billingPrevPage').addEventListener('click', () => {
    state.offset = Math.max(0, state.offset - 100);
    renderWorkspace().catch(() => {});
  });
  $('billingNextPage').addEventListener('click', () => {
    if (state.last?.hasMore) state.offset += 100;
    renderWorkspace().catch(() => {});
  });
  $('billingDownload').addEventListener('click', downloadCSV);
  window.GravityBillingAdmin = { renderWorkspace };
})();
