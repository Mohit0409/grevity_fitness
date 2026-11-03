(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { admin: null, view: 'dashboard', searchTimer: null };
  const ROLE_GUIDANCE = {
    reception: { label: 'Reception', allows: 'Customers, memberships, Fees & manual payments, enquiries, and attendance view.', limits: 'No coaching, follow-ups, audit, readiness or Team access. No biometric setup.' },
    trainer: { label: 'Trainer', allows: 'Customer read access, Attendance, Coaching & progress.', limits: 'No customer edits, membership changes, fees/payments, follow-ups, audit, readiness or Team access. No biometric setup.' },
    admin: { label: 'Administrator', allows: 'Customers, memberships, fees & payments, follow-ups & enquiries, coaching, audit, readiness and biometric setup.', limits: 'Cannot manage owner-only Team access.' },
    owner: { label: 'Owner', allows: 'All Admin Software areas including Team access.', limits: 'Owner accounts are not created from this screen.' },
  };
  const setup = $('setup');
  const login = $('login');
  const app = $('app');
  const authError = $('authError');
  const flash = $('flash');

  function csrfToken() {
    const parts = document.cookie.split(';').map((part) => part.trim());
    const found = parts.find((part) =>
      part.startsWith('gravity_admin_csrf=') || part.startsWith('__Host-gravity_admin_csrf=')
    );
    return found ? decodeURIComponent(found.slice(found.indexOf('=') + 1)) : '';
  }

  function flashMessage(message, kind = 'ok') {
    flash.textContent = message;
    flash.className = `flash ${kind}`;
    flash.hidden = false;
    window.clearTimeout(flash._timer);
    flash._timer = window.setTimeout(() => { flash.hidden = true; }, 4500);
  }

  async function api(path, options = {}) {
    const request = { credentials: 'same-origin', ...options };
    request.headers = { Accept: 'application/json', ...(options.headers || {}) };
    const rawBody = options.body instanceof Blob || options.body instanceof ArrayBuffer || ArrayBuffer.isView(options.body);
    if (options.body && typeof options.body !== 'string' && !rawBody) {
      request.body = JSON.stringify(options.body);
      request.headers['Content-Type'] = 'application/json';
    }
    if (request.method && !['GET', 'HEAD'].includes(request.method)) {
      const csrf = csrfToken();
      if (csrf) request.headers['X-CSRF-Token'] = csrf;
    }
    const response = await fetch(path, request);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401 && !['/api/admin/session', '/api/admin/login', '/api/admin/verify'].includes(path)) {
        await loadSession();
      }
      const error = new Error(data.error || `HTTP ${response.status}`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function hasPermission(permission) {
    const permissions = state.admin?.permissions || [];
    return permissions.includes('*') || permissions.includes(permission);
  }

  function setAuthScreen(name) {
    setup.hidden = name !== 'setup';
    login.hidden = name !== 'login';
    app.hidden = name !== 'app';
  }

  function formatTime(value) {
    if (!value) return '—';
    const ms = Number(value) < 10_000_000_000 ? Number(value) * 1000 : Number(value);
    const date = new Date(ms);
    return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString();
  }

  function reminderDate(value) {
    const numeric = Number(value || 0);
    if (!numeric) return 'the recorded expiry date';
    const date = new Date(numeric < 10_000_000_000 ? numeric * 1000 : numeric);
    return Number.isNaN(date.getTime()) ? 'the recorded expiry date' : date.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
  }

  function normalizeWhatsAppPhone(value) {
    let digits = String(value || '').replace(/\D/g, '');
    if (digits.length === 10) digits = `91${digits}`;
    return digits.length >= 11 && digits.length <= 15 ? digits : '';
  }

  function openWhatsAppReminder(item = {}) {
    const phone = normalizeWhatsAppPhone(item.phone);
    if (!phone) { flashMessage('Customer mobile number is missing or invalid.', 'error'); return false; }
    const name = String(item.customerName || item.displayName || 'Member').trim() || 'Member';
    const plan = String(item.planName || 'membership').trim() || 'membership';
    const expiry = reminderDate(item.endsAt);
    const expired = String(item.status || '').toLowerCase() === 'expired';
    const message = expired
      ? `Hi ${name}, this is Gravity Fitness. Your ${plan} membership expired on ${expiry}. We would be happy to help you renew it. Please reply here if you would like to continue your membership. Thank you - Gravity Fitness.`
      : `Hi ${name}, this is Gravity Fitness. Your ${plan} membership will expire on ${expiry}. Please reply here if you would like to renew your membership. Thank you - Gravity Fitness.`;
    const link = document.createElement('a');
    link.href = `https://wa.me/${phone}?text=${encodeURIComponent(message)}`;
    link.target = '_blank'; link.rel = 'noopener noreferrer';
    document.body.appendChild(link); link.click(); link.remove();
    return true;
  }

  function roleLabel(role) { return ROLE_GUIDANCE[role]?.label || String(role || 'Unknown'); }

  function updateRolePreview() {
    const role = $('newRole')?.value;
    const guidance = ROLE_GUIDANCE[role] || ROLE_GUIDANCE.reception;
    $('rolePreviewTitle').textContent = guidance.label;
    $('rolePreviewAllows').textContent = guidance.allows;
    $('rolePreviewLimits').textContent = guidance.limits;
  }

  function badge(status) {
    const span = document.createElement('span');
    span.className = `badge ${status === 'active' ? 'active' : 'disabled'}`;
    span.textContent = status || 'unknown';
    return span;
  }

  function emptyCell(message, colspan = 4) {
    const row = document.createElement('tr');
    const cell = document.createElement('td');
    cell.colSpan = colspan;
    cell.className = 'empty';
    cell.textContent = message;
    row.appendChild(cell);
    return row;
  }

  async function renderDashboard() {
    const data = await api('/api/admin/dashboard');
    const stats = $('stats');
    stats.replaceChildren();
    const cards = [
      ['Total members', data.customers?.total ?? 0],
      ['Active members', data.customers?.active ?? 0],
      ['Disabled members', data.customers?.disabled ?? 0],
      ['Admin accounts', Object.values(data.admins || {}).reduce((a, b) => a + Number(b || 0), 0)],
    ];
    for (const [label, value] of cards) {
      const card = document.createElement('article');
      card.className = 'stat';
      const small = document.createElement('small');
      small.textContent = label;
      const strong = document.createElement('strong');
      strong.textContent = String(value);
      card.append(small, strong);
      stats.appendChild(card);
    }
    const recent = $('recentAudit');
    recent.replaceChildren();
    for (const item of data.recentAudit || []) {
      const row = document.createElement('div');
      row.className = 'audit-item';
      const label = document.createElement('span');
      label.textContent = item.action || 'activity';
      const time = document.createElement('small');
      time.textContent = `${item.result || ''} · ${formatTime(item.createdAt)}`;
      row.append(label, time);
      recent.appendChild(row);
    }
    if (!recent.children.length) {
      const empty = document.createElement('div');
      empty.className = 'empty';
      empty.textContent = 'No recent activity yet.';
      recent.appendChild(empty);
    }
  }

  async function renderMembers(query = '') {
    const data = await api(`/api/admin/members?q=${encodeURIComponent(query)}`);
    const body = $('membersBody');
    body.replaceChildren();
    for (const member of data.members || []) {
      const row = document.createElement('tr');
      const name = document.createElement('td');
      name.textContent = member.displayName || member.id;
      const contact = document.createElement('td');
      contact.textContent = member.email || member.phone || '—';
      const status = document.createElement('td');
      status.appendChild(badge(member.status));
      const actions = document.createElement('td');
      actions.className = 'row-actions';
      if (hasPermission('members.manage')) {
        const button = document.createElement('button');
        const next = member.status === 'active' ? 'disabled' : 'active';
        button.textContent = next === 'active' ? 'Enable' : 'Disable';
        button.className = next === 'active' ? '' : 'ghost';
        button.addEventListener('click', async () => {
          try {
            await api(`/api/admin/members/${encodeURIComponent(member.id)}`, {
              method: 'PATCH', body: { status: next },
            });
            flashMessage(`Member ${next}.`);
            await renderMembers($('memberSearch').value);
          } catch (error) { flashMessage(error.message, 'error'); }
        });
        actions.appendChild(button);
      } else actions.textContent = 'Read only';
      if (window.GravityMembershipAdmin && hasPermission('members.read')) {
        const membershipButton = document.createElement('button');
        membershipButton.textContent = 'Membership';
        membershipButton.className = 'ghost';
        membershipButton.addEventListener('click', () => window.GravityMembershipAdmin.openMember(member));
        actions.appendChild(membershipButton);
      }
      row.append(name, contact, status, actions);
      body.appendChild(row);
    }
    if (!body.children.length) body.appendChild(emptyCell('No members found.'));
  }

  async function renderAdmins() {
    const data = await api('/api/admin/admins');
    const body = $('adminsBody');
    body.replaceChildren();
    for (const admin of data.admins || []) {
      const row = document.createElement('tr');
      const user = document.createElement('td'); user.textContent = admin.username;
      const role = document.createElement('td'); role.textContent = roleLabel(admin.role);
      const status = document.createElement('td'); status.appendChild(badge(admin.status));
      const action = document.createElement('td'); action.className = 'row-actions';
      if (admin.id === state.admin?.id) action.textContent = 'Current session';
      else {
        const button = document.createElement('button');
        const next = admin.status === 'active' ? 'disabled' : 'active';
        button.textContent = next === 'active' ? 'Enable' : 'Disable';
        button.className = next === 'active' ? '' : 'ghost';
        button.addEventListener('click', async () => {
          try {
            await api(`/api/admin/admins/${encodeURIComponent(admin.id)}`, {
              method: 'PATCH', body: { status: next },
            });
            flashMessage(`Administrator ${next}.`);
            await renderAdmins();
          } catch (error) { flashMessage(error.message, 'error'); }
        });
        action.appendChild(button);
      }
      row.append(user, role, status, action);
      body.appendChild(row);
    }
    if (!body.children.length) body.appendChild(emptyCell('No administrators found.'));
  }

  async function showView(view) {
    const allowed = new Set(['dashboard', 'attendance', 'enquiries', 'dietplans', 'members', 'memberships', 'fees', 'billing', 'coaching', 'biometric', 'notifications', 'readiness', 'admins', 'deleteMembers', 'audit']);
    state.view = allowed.has(view) ? view : 'dashboard';
    const titles = { dashboard: 'Home', attendance: 'Attendance', enquiries: 'Enquiries', dietplans: 'AI Diet Plans', members: 'People', memberships: 'Memberships', fees: 'Fees', billing: 'Billing', coaching: 'Coaching', biometric: 'Biometric Devices', notifications: 'Follow-ups', readiness: 'Readiness', admins: 'Team access', deleteMembers: 'Delete Member', audit: 'Audit trail' };
    document.querySelectorAll('.view').forEach((node) => { node.hidden = node.id !== `${state.view}View`; });
    document.querySelectorAll('nav [data-view]').forEach((node) => node.classList.toggle('active', node.dataset.view === state.view));
    $('viewTitle').textContent = titles[state.view];
    const canAddCustomer = hasPermission('members.manage');
    $('headerAddCustomer').hidden = !canAddCustomer || (state.view !== 'dashboard' && state.view !== 'members');
    $('headerRecordPayment').hidden = !hasPermission('payments.read') || !['dashboard', 'members', 'fees'].includes(state.view);
    closeSidebar();
    if (state.view === 'dashboard' && window.GravityAdminDashboard) await window.GravityAdminDashboard.renderWorkspace();
    if (state.view === 'attendance' && window.GravityBiometricAdmin) await window.GravityBiometricAdmin.renderAttendanceWorkspace();
    if (state.view === 'enquiries' && window.GravityEnquiryAdmin) await window.GravityEnquiryAdmin.renderWorkspace();
    if (state.view === 'dietplans' && window.GravityDietPlanAdmin) await window.GravityDietPlanAdmin.renderWorkspace();
    if (state.view === 'members' && window.GravityCustomerAdmin) await window.GravityCustomerAdmin.renderWorkspace();
    if (state.view === 'memberships' && window.GravityMembershipAdmin) await window.GravityMembershipAdmin.renderWorkspace();
    if (state.view === 'fees' && window.GravityPaymentAdmin) await window.GravityPaymentAdmin.renderWorkspace();
    if (state.view === 'billing' && window.GravityBillingAdmin) await window.GravityBillingAdmin.renderWorkspace();
    if (state.view === 'coaching' && window.GravityCoachingAdmin) await window.GravityCoachingAdmin.renderWorkspace();
    if (state.view === 'biometric' && window.GravityBiometricAdmin) await window.GravityBiometricAdmin.renderDeviceWorkspace();
    if (state.view === 'notifications' && window.GravityFollowupAdmin) await window.GravityFollowupAdmin.renderWorkspace();
    if (state.view === 'notifications' && $('automaticMessagingPanel')?.open && window.GravityNotificationAdmin) await window.GravityNotificationAdmin.renderWorkspace();
    if (state.view === 'readiness' && window.GravityReadinessAdmin) await window.GravityReadinessAdmin.renderWorkspace();
    if (state.view === 'admins') await renderAdmins();
    if (state.view === 'deleteMembers' && window.GravityDeleteMembersAdmin) await window.GravityDeleteMembersAdmin.renderWorkspace();
    if (state.view === 'audit' && window.GravityAuditAdmin) await window.GravityAuditAdmin.renderWorkspace();
  }

  async function enterApp(admin) {
    state.admin = admin;
    $('adminIdentity').textContent = `${admin.username} · ${admin.role}`;
    $('adminsNav').hidden = admin.role !== 'owner';
    $('deleteMembersNav').hidden = !hasPermission('members.delete');
    $('newAdmin').hidden = admin.role !== 'owner';
    $('auditNav').hidden = !hasPermission('audit.read');
    $('attendanceNav').hidden = !hasPermission('attendance.view');
    $('enquiriesNav').hidden = !hasPermission('enquiries.read');
    $('membersNav').hidden = !hasPermission('members.read');
    $('membershipsNav').hidden = !hasPermission('members.read');
    $('feesNav').hidden = !hasPermission('payments.read');
    $('billingNav').hidden = !hasPermission('payments.read');
    $('dietPlansNav').hidden = !hasPermission('payments.read');
    $('notificationsNav').hidden = !hasPermission('notifications.manage');
    $('coachingNav').hidden = !(hasPermission('diet.manage') || hasPermission('progress.manage'));
    $('biometricNav').hidden = !hasPermission('attendance.view');
    $('readinessNav').hidden = !hasPermission('system.readiness');
    $('advancedNav').hidden = Array.from($('advancedNav').querySelectorAll('button[data-view]')).every((button) => button.hidden);
    $('addCustomer').hidden = !hasPermission('members.manage');
    $('headerAddCustomer').hidden = !hasPermission('members.manage');
    $('headerRecordPayment').hidden = !hasPermission('payments.read');
    window.GravityAdminDashboard?.setAdmin(admin);
    window.GravityCustomerAdmin?.setAdmin(admin);
    window.GravityEnquiryAdmin?.setAdmin(admin);
    window.GravityDietPlanAdmin?.setAdmin(admin);
    window.GravityMembershipAdmin?.setAdmin(admin);
    window.GravityPaymentAdmin?.setAdmin(admin);
    window.GravityCoachingAdmin?.setAdmin(admin);
    window.GravityFollowupAdmin?.setAdmin(admin);
    window.GravityNotificationAdmin?.setAdmin(admin);
    window.GravityReadinessAdmin?.setAdmin(admin);
    window.GravityBiometricAdmin?.setAdmin(admin);
    window.GravityDeleteMembersAdmin?.setAdmin(admin);
    setAuthScreen('app');
    await showView('dashboard');
  }

  async function loadSession() {
    try {
      const data = await api('/api/admin/session');
      if (!data.configured || data.bootstrapRequired) { setAuthScreen('setup'); return; }
      if (data.authenticated && data.admin) { await enterApp(data.admin); return; }
      setAuthScreen('login');
    } catch (_) {
      setAuthScreen('login');
      authError.textContent = 'Admin service is temporarily unavailable.';
    }
  }

  function openSidebar() {
    document.body.classList.add('admin-nav-open');
    $('sidebarOpen').setAttribute('aria-expanded', 'true');
    const first = document.querySelector('.primary-nav [data-view]');
    if (window.matchMedia('(max-width: 900px)').matches) first?.focus();
  }

  function closeSidebar() {
    document.body.classList.remove('admin-nav-open');
    $('sidebarOpen').setAttribute('aria-expanded', 'false');
  }

  window.GravityAdminCore = {
    api, flash: flashMessage, hasPermission, formatTime, badge, openWhatsAppReminder,
    openView(view) { return showView(view); },
    currentAdmin() { return state.admin; },
    refreshSession() { return loadSession(); },
  };

  $('sidebarOpen').addEventListener('click', openSidebar);
  $('sidebarClose').addEventListener('click', closeSidebar);
  $('sidebarBackdrop').addEventListener('click', closeSidebar);
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && document.body.classList.contains('admin-nav-open')) {
      closeSidebar();
      $('sidebarOpen').focus();
    }
  });
  document.querySelectorAll('[data-go-view]').forEach((button) => button.addEventListener('click', () => {
    showView(button.dataset.goView).catch((error) => flashMessage(error.message, 'error'));
  }));
  ['headerAddCustomer', 'addCustomer'].forEach((id) => $(id)?.addEventListener('click', () => window.GravityCustomerAdmin?.openAddCustomer()));
  $('automaticMessagingPanel')?.addEventListener('toggle', () => {
    if ($('automaticMessagingPanel').open && state.view === 'notifications') {
      window.GravityNotificationAdmin?.renderWorkspace?.().catch((error) => flashMessage(error.message, 'error'));
    }
  });

  $('loginForm').addEventListener('submit', async (event) => {
    event.preventDefault(); authError.textContent = '';
    try {
      const data = await api('/api/admin/login', {
        method: 'POST', body: { username: $('username').value, password: $('password').value },
      });
      $('password').value = '';
      if (data.authenticated) {
        $('factorForm').hidden = true;
        await enterApp(data.admin);
        return;
      }
      $('loginForm').hidden = true;
      $('factorForm').hidden = false;
      $('factor').focus();
    } catch (_) { authError.textContent = 'Invalid administrator credentials or too many attempts.'; }
  });

  $('factorForm').addEventListener('submit', async (event) => {
    event.preventDefault(); authError.textContent = '';
    try {
      const data = await api('/api/admin/verify', { method: 'POST', body: { code: $('factor').value } });
      $('factor').value = '';
      await enterApp(data.admin);
    } catch (_) { authError.textContent = 'Invalid or expired verification code.'; }
  });

  $('backLogin').addEventListener('click', () => {
    $('factorForm').hidden = true; $('loginForm').hidden = false;
    authError.textContent = ''; $('username').focus();
  });

  $('logout').addEventListener('click', async () => {
    try { await api('/api/admin/logout', { method: 'POST' }); } catch (_) {}
    state.admin = null;
    $('factorForm').hidden = true; $('loginForm').hidden = false;
    setAuthScreen('login');
  });

  document.querySelectorAll('nav [data-view]').forEach((button) => {
    button.addEventListener('click', async () => {
      try { await showView(button.dataset.view); }
      catch (error) {
        if (error.status === 401) await loadSession();
        else flashMessage(error.message, 'error');
      }
    });
  });

  $('memberSearch').addEventListener('input', () => {
    window.clearTimeout(state.searchTimer);
    state.searchTimer = window.setTimeout(() => window.GravityCustomerAdmin?.renderWorkspace().catch(() => flashMessage('People directory is temporarily unavailable.', 'error')), 220);
  });

  $('newAdmin').addEventListener('click', () => {
    $('adminCreate').hidden = !$('adminCreate').hidden;
    $('adminSecret').hidden = true;
    $('adminSecret').textContent = '';
    if (!$('adminCreate').hidden) { $('newRole').value = 'reception'; updateRolePreview(); $('newUsername').focus(); }
  });
  $('newRole').addEventListener('change', updateRolePreview);

  $('adminForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const data = await api('/api/admin/admins', {
        method: 'POST',
        body: {
          username: $('newUsername').value,
          password: $('newPassword').value,
          role: $('newRole').value,
        },
      });
      $('newUsername').value = ''; $('newPassword').value = '';
      const secret = [
        `TOTP secret: ${data.totpSecret}`,
        `TOTP URI: ${data.otpauthUri}`,
        'Recovery codes:', ...(data.recoveryCodes || []),
      ].join('\n');
      $('adminSecret').textContent = secret;
      $('adminSecret').hidden = false;
      flashMessage('Administrator created. Save the enrollment data now.');
      await renderAdmins();
    } catch (error) { flashMessage(error.message, 'error'); }
  });

  loadSession();
})();
