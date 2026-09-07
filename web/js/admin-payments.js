(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { admin: null, timer: null, requestId: 0, mode: 'balances', paymentPeriod: null };
  const core = () => window.GravityAdminCore;

  function hasPermission(permission) { return core()?.hasPermission(permission) || false; }
  function formatDate(value) { if (!value) return '--'; const date = new Date(Number(value) * 1000); return Number.isNaN(date.getTime()) ? '--' : date.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }); }
  function formatDateTime(value) { if (!value) return '--'; const date = new Date(Number(value) * 1000); return Number.isNaN(date.getTime()) ? '--' : date.toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }); }
  function moneyPaise(value, currency = 'INR') { try { return new Intl.NumberFormat('en-IN', { style: 'currency', currency, maximumFractionDigits: 0 }).format(Number(value || 0) / 100); } catch (_) { return `${currency} ${Number(value || 0) / 100}`; } }
  function methodLabel(value) { const key = String(value || '').toLowerCase(); return ({ cash: 'Cash', upi: 'UPI', card: 'Card', bank_transfer: 'Bank transfer', other: 'Other', razorpay: 'Razorpay' })[key] || (key ? key.replaceAll('_', ' ') : '--'); }
  function emptyRow(message, colspan) { const row = document.createElement('tr'); const cell = document.createElement('td'); cell.colSpan = colspan; cell.className = 'empty'; cell.textContent = message; row.appendChild(cell); return row; }

  function showMode(mode) {
    state.mode = mode;
    $('feesPanel').hidden = mode !== 'balances';
    $('paymentActivityPanel').hidden = mode !== 'activity';
    $('feesMetricLabel').textContent = mode === 'balances' ? 'Total pending' : (state.paymentPeriod?.period === 'today' ? 'Payments Today' : 'Payments This Month');
  }

  async function renderBalances() {
    showMode('balances');
    const requestId = ++state.requestId;
    const body = $('feesBody'); const panel = $('feesPanel'); panel?.setAttribute('aria-busy', 'true'); body.replaceChildren(emptyRow('Loading fee balances...', 8));
    if (!hasPermission('payments.read')) { body.replaceChildren(emptyRow('You do not have permission to view fee balances.', 8)); $('feesPendingTotal').textContent = '--'; panel?.setAttribute('aria-busy', 'false'); return; }
    const query = $('feeSearch').value.trim(); const mode = $('feeBalanceFilter').value;
    const params = new URLSearchParams(); if (query) params.set('q', query); params.set('balance', mode === 'all' ? '' : mode);
    let result;
    try { result = await core().api(`/api/admin/fees?${params.toString()}`); }
    catch (error) { if (requestId !== state.requestId) return; body.replaceChildren(emptyRow('Fee balances are temporarily unavailable. Retry or change the filters.', 8)); $('feesPendingTotal').textContent = '--'; throw error; }
    finally { if (requestId === state.requestId) panel?.setAttribute('aria-busy', 'false'); }
    if (requestId !== state.requestId) return;
    body.replaceChildren();
    $('feesPendingTotal').textContent = moneyPaise(result.pendingFeesTotalPaise);
    const rows = Array.isArray(result.rows) ? result.rows : [];
    for (const item of rows) {
      const membership = item.membership || {}; const payment = membership.payment || {};
      const row = document.createElement('tr');
      const customer = document.createElement('td');
      const openCustomer = document.createElement('button'); openCustomer.type = 'button'; openCustomer.className = 'lead-link'; openCustomer.textContent = item.customerName || 'Customer'; openCustomer.addEventListener('click', () => window.GravityCustomerAdmin?.openCustomerById(item.customerId)); customer.appendChild(openCustomer);
      const number = document.createElement('td'); number.textContent = membership.membershipNumber || '--';
      const plan = document.createElement('td'); plan.textContent = membership.planName || '--';
      const total = document.createElement('td'); total.textContent = moneyPaise(payment.totalPaise, membership.currency);
      const paid = document.createElement('td'); paid.textContent = moneyPaise(payment.paidPaise, membership.currency);
      const pending = document.createElement('td'); pending.textContent = moneyPaise(payment.pendingPaise, membership.currency); if (Number(payment.pendingPaise || 0) > 0) pending.className = 'amount-pending';
      const expiry = document.createElement('td'); expiry.textContent = formatDate(membership.endsAt);
      const action = document.createElement('td');
      if (Number(payment.pendingPaise || 0) > 0 && hasPermission('payments.record')) { const button = document.createElement('button'); button.type = 'button'; button.className = 'table-action'; button.textContent = 'Record Payment'; button.addEventListener('click', () => window.GravityCustomerAdmin?.openPaymentFor(membership, { id: item.customerId, displayName: item.customerName, phone: item.phone })); action.appendChild(button); }
      else { const settled = document.createElement('span'); settled.className = 'data-unavailable'; settled.textContent = Number(payment.pendingPaise || 0) === 0 ? 'Fully paid' : 'Read only'; action.appendChild(settled); }
      row.append(customer, number, plan, total, paid, pending, expiry, action); body.appendChild(row);
    }
    if (!body.children.length) body.appendChild(emptyRow(mode === 'paid' ? 'No fully paid memberships match this search.' : 'No fee records match this filter.', 8));
  }
  async function renderPaymentActivity() {
    showMode('activity');
    const period = state.paymentPeriod;
    const requestId = ++state.requestId;
    const body = $('paymentActivityBody'); const panel = $('paymentActivityPanel'); panel?.setAttribute('aria-busy', 'true');
    body.replaceChildren(emptyRow('Loading payment activity...', 8));
    if (!hasPermission('payments.read')) { body.replaceChildren(emptyRow('You do not have permission to view payments.', 8)); $('feesPendingTotal').textContent = '--'; panel?.setAttribute('aria-busy', 'false'); return; }
    const params = new URLSearchParams({ startAt: String(period?.startAt || ''), endAt: String(period?.endAt || ''), limit: '500' });
    let result;
    try { result = await core().api(`/api/admin/payment-activity?${params.toString()}`); }
    catch (error) { if (requestId !== state.requestId) return; body.replaceChildren(emptyRow('Payment activity is temporarily unavailable.', 8)); $('feesPendingTotal').textContent = '--'; throw error; }
    finally { if (requestId === state.requestId) panel?.setAttribute('aria-busy', 'false'); }
    if (requestId !== state.requestId) return;
    body.replaceChildren();
    const rows = Array.isArray(result.payments) ? result.payments : [];
    const total = rows.reduce((sum, item) => sum + Number(item.amountPaise || 0), 0);
    const label = period?.period === 'today' ? 'Payments Today' : 'Payments This Month';
    $('paymentActivityTitle').textContent = label;
    $('paymentActivitySummary').textContent = `${rows.length} payment${rows.length === 1 ? '' : 's'} · ${moneyPaise(total)}`;
    $('feesPendingTotal').textContent = moneyPaise(total);
    for (const item of rows) {
      const row = document.createElement('tr');
      const customer = document.createElement('td'); const open = document.createElement('button'); open.type = 'button'; open.className = 'lead-link'; open.textContent = item.customerName || 'Customer'; open.addEventListener('click', () => window.GravityCustomerAdmin?.openCustomerById(item.customerId)); customer.appendChild(open);
      const membership = document.createElement('td'); membership.textContent = item.membershipNumber || '--';
      const plan = document.createElement('td'); plan.textContent = item.planName || '--';
      const method = document.createElement('td'); method.textContent = methodLabel(item.method);
      const amount = document.createElement('td'); amount.textContent = moneyPaise(item.amountPaise, item.currency);
      const paidAt = document.createElement('td'); paidAt.textContent = formatDateTime(item.paidAt);
      const source = document.createElement('td'); source.textContent = item.source === 'gateway' ? 'Online' : 'Admin';
      const action = document.createElement('td'); const actionOpen = document.createElement('button'); actionOpen.type = 'button'; actionOpen.className = 'ghost table-action'; actionOpen.textContent = 'Open person'; actionOpen.addEventListener('click', () => window.GravityCustomerAdmin?.openCustomerById(item.customerId)); action.appendChild(actionOpen);
      row.append(customer, membership, plan, method, amount, paidAt, source, action); body.appendChild(row);
    }
    if (!body.children.length) body.appendChild(emptyRow(`No ${label.toLowerCase()} recorded.`, 8));
  }

  async function renderWorkspace() { return state.mode === 'activity' ? renderPaymentActivity() : renderBalances(); }
  function scheduleRender() { window.clearTimeout(state.timer); state.timer = window.setTimeout(() => renderWorkspace().catch(() => core().flash('Fee balances are temporarily unavailable.', 'error')), 220); }
  function renderNow() { window.clearTimeout(state.timer); state.timer = null; return renderWorkspace().catch(() => core().flash('Fee balances are temporarily unavailable.', 'error')); }
  function resetToBalances() { state.mode = 'balances'; state.paymentPeriod = null; showMode('balances'); }

  $('feeSearch').addEventListener('input', scheduleRender);
  $('feeBalanceFilter').addEventListener('change', renderNow);
  $('refreshFees').addEventListener('click', renderNow);
  $('backToFeeBalances').addEventListener('click', () => { resetToBalances(); renderBalances().catch(() => core().flash('Fee balances are temporarily unavailable.', 'error')); });
  $('feesNav')?.addEventListener('click', resetToBalances, { capture: true });
  $('headerRecordPayment')?.addEventListener('click', resetToBalances, { capture: true });

  window.GravityPaymentAdmin = {
    setAdmin(admin) { state.admin = admin; }, renderWorkspace,
    async setBalance(balance) { resetToBalances(); $('feeBalanceFilter').value = ['pending', 'paid', 'all'].includes(balance) ? balance : 'all'; await renderBalances(); },
    async setPaymentPeriod({ period, startAt, endAt } = {}) {
      const start = Number(startAt); const end = Number(endAt);
      if (!['today', 'month'].includes(period) || !Number.isFinite(start) || !Number.isFinite(end) || start <= 0 || end < start) throw new Error('Invalid payment period');
      state.paymentPeriod = { period, startAt: start, endAt: end }; state.mode = 'activity'; await renderPaymentActivity();
    },
  };
})();
