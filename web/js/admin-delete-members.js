(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { admin: null, candidates: [], deleted: [], selected: null, requestId: 0, deletedRequestId: 0 };
  const core = () => window.GravityAdminCore;

  function formatDate(epoch) {
    if (!epoch) return '--';
    return new Date(Number(epoch) * 1000).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
  }

  function membershipLabel(member) {
    const membership = member?.membership;
    if (!membership) return 'No membership';
    const plan = membership.planName || membership.membershipNumber || 'Membership';
    return `${plan} - ${membership.status || 'unknown'}`;
  }

  function setBusy(button, busy, label = 'Working...') {
    if (!button) return;
    if (busy) {
      button.dataset.originalLabel = button.textContent;
      button.textContent = label;
      button.disabled = true;
    } else {
      button.textContent = button.dataset.originalLabel || button.textContent;
      button.disabled = false;
    }
  }

  function emptyRow(text, colspan = 6) {
    const row = document.createElement('tr');
    const cell = document.createElement('td');
    cell.colSpan = colspan;
    cell.className = 'software-empty';
    cell.textContent = text;
    row.appendChild(cell);
    return row;
  }

  function renderCandidates() {
    const body = $('deleteMembersBody');
    body.replaceChildren();
    if (!state.candidates.length) {
      body.appendChild(emptyRow('No members match this filter.'));
      $('deleteMembersSummary').textContent = '0 members shown.';
      return;
    }
    state.candidates.forEach((member) => {
      const row = document.createElement('tr');
      const name = document.createElement('td'); name.textContent = member.displayName || '--';
      const phone = document.createElement('td'); phone.textContent = member.phone || '--';
      const membership = document.createElement('td'); membership.textContent = membershipLabel(member);
      const expiry = document.createElement('td'); expiry.textContent = formatDate(member.membership?.endsAt);
      const status = document.createElement('td'); status.textContent = member.status === 'disabled' ? 'Inactive' : 'Active';
      const action = document.createElement('td');
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'danger-action'; button.textContent = 'Delete member';
      button.addEventListener('click', () => openDeleteDialog(member, button));
      action.appendChild(button);
      row.append(name, phone, membership, expiry, status, action);
      body.appendChild(row);
    });
    $('deleteMembersSummary').textContent = `${state.candidates.length} member${state.candidates.length === 1 ? '' : 's'} shown.`;
  }

  function renderDeleted() {
    const body = $('deletedMembersBody');
    body.replaceChildren();
    if (!state.deleted.length) {
      body.appendChild(emptyRow('No deleted members found.', 5));
      $('deletedMembersSummary').textContent = '0 deleted members.';
      return;
    }
    state.deleted.forEach((member) => {
      const row = document.createElement('tr');
      const name = document.createElement('td'); name.textContent = member.displayName || '--';
      const phone = document.createElement('td'); phone.textContent = member.phone || '--';
      const membership = document.createElement('td'); membership.textContent = membershipLabel(member);
      const deletedAt = document.createElement('td'); deletedAt.textContent = formatDate(member.deletedAt);
      const action = document.createElement('td');
      const deleteF09 = document.createElement('button'); deleteF09.type = 'button'; deleteF09.className = 'danger-action'; deleteF09.textContent = 'Delete from F09';
      deleteF09.addEventListener('click', () => cleanupF09(member, deleteF09));
      const restore = document.createElement('button'); restore.type = 'button'; restore.className = 'ghost'; restore.textContent = 'Restore as inactive';
      restore.addEventListener('click', () => restoreMember(member, restore));
      action.append(deleteF09, restore);
      row.append(name, phone, membership, deletedAt, action);
      body.appendChild(row);
    });
    $('deletedMembersSummary').textContent = `${state.deleted.length} deleted member${state.deleted.length === 1 ? '' : 's'}.`;
  }

  async function loadCandidates() {
    const requestId = ++state.requestId;
    const panel = $('deleteMembersPanel');
    panel.setAttribute('aria-busy', 'true');
    const params = new URLSearchParams({ personType: 'member', limit: '200' });
    const query = $('deleteMemberSearch').value.trim();
    const filter = $('deleteMemberFilter').value;
    if (query) params.set('q', query);
    if (filter === 'expired') params.set('membershipStatus', 'expired');
    if (filter === 'none') params.set('membershipStatus', 'none');
    if (filter === 'disabled') params.set('status', 'disabled');
    try {
      const payload = await core().api(`/api/admin/customers?${params.toString()}`);
      if (requestId !== state.requestId) return;
      state.candidates = Array.isArray(payload.customers) ? payload.customers : [];
      renderCandidates();
    } catch (error) {
      if (requestId !== state.requestId) return;
      state.candidates = [];
      $('deleteMembersBody').replaceChildren(emptyRow('Members could not be loaded. Retry this page.'));
      $('deleteMembersSummary').textContent = error?.message || 'Members unavailable.';
    } finally {
      if (requestId === state.requestId) panel.setAttribute('aria-busy', 'false');
    }
  }

  async function loadDeleted() {
    const requestId = ++state.deletedRequestId;
    const params = new URLSearchParams({ limit: '200' });
    const query = $('deletedMemberSearch').value.trim();
    if (query) params.set('q', query);
    try {
      const payload = await core().api(`/api/admin/deleted-members?${params.toString()}`);
      if (requestId !== state.deletedRequestId) return;
      state.deleted = Array.isArray(payload.members) ? payload.members : [];
      renderDeleted();
    } catch (error) {
      if (requestId !== state.deletedRequestId) return;
      state.deleted = [];
      $('deletedMembersBody').replaceChildren(emptyRow('Deleted members could not be loaded.', 5));
      $('deletedMembersSummary').textContent = error?.message || 'Deleted members unavailable.';
    }
  }

  function openDeleteDialog(member, opener) {
    state.selected = { member, opener };
    $('deleteMemberName').textContent = member.displayName || 'this member';
    $('deleteMemberPhone').textContent = member.phone || '--';
    $('deleteMemberMembership').textContent = membershipLabel(member);
    $('deleteMemberExpiry').textContent = formatDate(member.membership?.endsAt);
    $('deleteMemberAcknowledge').checked = false;
    $('deleteMemberError').textContent = '';
    const dialog = $('deleteMemberDialog');
    if (!dialog.open) dialog.showModal();
    $('deleteMemberAcknowledge').focus();
  }

  async function submitDelete(event) {
    event.preventDefault();
    const member = state.selected?.member;
    if (!member) return;
    if (!$('deleteMemberAcknowledge').checked) {
      $('deleteMemberError').textContent = 'Confirm that you understand the member will be removed from normal gym operations.';
      return;
    }
    const button = $('confirmDeleteMember');
    setBusy(button, true, 'Deleting...');
    $('deleteMemberError').textContent = '';
    try {
      const result = await core().api(`/api/admin/customers/${encodeURIComponent(member.id)}/delete`, {
        method: 'POST', body: { confirmCustomerId: member.id },
      });
      $('deleteMemberDialog').close();
      const f09 = result?.f09Delete;
      const f09Text = f09?.mapped ? ` F09 PIN ${f09.deviceUserId} is queued for deletion from the machine.` : ' No active F09 mapping was linked.';
      core().flash(`${member.displayName || 'Member'} deleted from normal operations.${f09Text} Gravity history is preserved.`);
      await Promise.all([loadCandidates(), loadDeleted()]);
    } catch (error) {
      $('deleteMemberError').textContent = error?.message || 'Member could not be deleted.';
    } finally {
      setBusy(button, false);
    }
  }

  async function cleanupF09(member, button) {
    setBusy(button, true, 'Deleting from F09...');
    try {
      const result = await core().api(`/api/admin/customers/${encodeURIComponent(member.id)}/delete-f09`, {
        method: 'POST', body: { confirmCustomerId: member.id },
      });
      const f09 = result?.f09Delete;
      core().flash(f09?.mapped
        ? `F09 PIN ${f09.deviceUserId} is queued for deletion from the machine.`
        : 'No active F09 user remains linked to this deleted member.');
      await loadDeleted();
    } catch (error) {
      core().flash(error?.message || 'F09 user could not be deleted.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  async function restoreMember(member, button) {
    setBusy(button, true, 'Restoring...');
    try {
      await core().api(`/api/admin/customers/${encodeURIComponent(member.id)}/restore`, {
        method: 'POST', body: { confirmCustomerId: member.id },
      });
      core().flash(`${member.displayName || 'Member'} restored as inactive. Review the membership before enabling the account.`);
      await Promise.all([loadCandidates(), loadDeleted()]);
    } catch (error) {
      core().flash(error?.message || 'Deleted member could not be restored.', 'error');
    } finally {
      setBusy(button, false);
    }
  }

  async function renderWorkspace() {
    if (!core()?.hasPermission('members.delete')) return;
    await Promise.all([loadCandidates(), loadDeleted()]);
  }

  let candidateSearchTimer = null;
  let deletedSearchTimer = null;
  $('deleteMemberSearch').addEventListener('input', () => {
    clearTimeout(candidateSearchTimer); candidateSearchTimer = setTimeout(() => loadCandidates(), 220);
  });
  $('deleteMemberFilter').addEventListener('change', loadCandidates);
  $('refreshDeleteMembers').addEventListener('click', () => Promise.all([loadCandidates(), loadDeleted()]));
  $('deletedMemberSearch').addEventListener('input', () => {
    clearTimeout(deletedSearchTimer); deletedSearchTimer = setTimeout(() => loadDeleted(), 220);
  });
  $('deleteMemberForm').addEventListener('submit', submitDelete);
  document.querySelectorAll('[data-close-dialog="deleteMemberDialog"]').forEach((button) => button.addEventListener('click', () => $('deleteMemberDialog').close()));
  $('deleteMemberDialog').addEventListener('close', () => state.selected?.opener?.focus?.());

  window.GravityDeleteMembersAdmin = {
    setAdmin(admin) { state.admin = admin; },
    renderWorkspace,
  };
})();
