export function receiptAvailable(membership) {
  return Number(membership?.payment?.paidPaise || 0) > 0;
}

function formatDate(value) {
  const n = Number(value || 0);
  if (!n) return '--';
  const date = new Date(n < 10_000_000_000 ? n * 1000 : n);
  return Number.isNaN(date.getTime()) ? '--' : date.toLocaleDateString('en-IN', {
    day: '2-digit', month: 'short', year: 'numeric',
  });
}

function money(paise) {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency', currency: 'INR', maximumFractionDigits: 2,
  }).format(Math.max(0, Number(paise || 0)) / 100);
}

function drawLine(ctx, y) {
  ctx.strokeStyle = '#d6d6d6';
  ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(44, y); ctx.lineTo(676, y); ctx.stroke();
}

function pair(ctx, label, value, y, bold = false) {
  ctx.fillStyle = '#222'; ctx.font = '26px Arial'; ctx.textAlign = 'left'; ctx.fillText(label, 48, y);
  ctx.textAlign = 'right'; ctx.font = `${bold ? '700 ' : ''}26px Arial`; ctx.fillText(value, 672, y); ctx.textAlign = 'left';
}
function receiptNumber(membership) {
  const raw = String(membership?.id || membership?.membershipNumber || '').replace(/[^a-z0-9]/gi, '').toUpperCase();
  return `GF${raw.slice(-7) || Date.now().toString().slice(-7)}`;
}

async function receiptBlob(user, membership) {
  const summary = membership?.payment || {};
  const canvas = document.createElement('canvas');
  canvas.width = 720; canvas.height = 1110;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height);

  ctx.fillStyle = '#1473d4'; ctx.font = '700 34px Arial';
  ctx.fillText('GRAVITY FITNESS UNISEX GYM', 44, 60);
  ctx.fillStyle = '#222'; ctx.font = '25px Arial';
  ctx.fillText('+91 79995 26112', 44, 102);
  ctx.font = '700 25px Arial';
  ctx.fillText(`Receipt No. ${receiptNumber(membership)}`, 44, 150);
  drawLine(ctx, 184);

  ctx.fillStyle = '#222'; ctx.font = '700 34px Arial';
  ctx.fillText(user?.displayName || 'Member', 48, 240);
  ctx.font = '24px Arial';
  ctx.fillText(`Member id : ${membership?.membershipNumber || '--'}`, 48, 282);
  ctx.fillText(user?.phone || '--', 48, 320);
  drawLine(ctx, 360);

  pair(ctx, 'Purchase date', formatDate(membership?.createdAt), 420);
  pair(ctx, 'Plan name', membership?.planName || '--', 472);
  pair(ctx, 'Start date', formatDate(membership?.startsAt), 524);
  pair(ctx, 'Expire date', formatDate(membership?.endsAt), 576);
  drawLine(ctx, 618);
  pair(ctx, 'Fees', money(summary.totalPaise ?? membership?.pricePaise ?? 0), 676);
  pair(ctx, 'Total paid amount', money(summary.paidPaise ?? 0), 728, true);
  pair(ctx, 'Total unpaid amount', money(summary.pendingPaise ?? 0), 780);
  drawLine(ctx, 822);

  const paid = Number(summary.paidPaise || 0);
  const pending = Number(summary.pendingPaise || 0);
  ctx.fillStyle = pending > 0 ? '#b45309' : '#15803d';
  ctx.font = '700 26px Arial'; ctx.textAlign = 'center';
  ctx.fillText(pending > 0 ? 'PARTIALLY PAID' : 'PAID', 360, 880);
  ctx.fillStyle = '#555'; ctx.font = '22px Arial';
  ctx.fillText(`Recorded payment: ${money(paid)}`, 360, 922);
  ctx.fillStyle = '#d32f2f'; ctx.font = '700 21px Arial';
  ctx.fillText('Fees are fixed, non-refundable, and must be paid on time.', 360, 982);
  ctx.fillStyle = '#222'; ctx.font = '700 22px Arial';
  ctx.fillText('CONTACT - 7999526112', 360, 1028);
  ctx.font = '18px Arial'; ctx.fillStyle = '#666';
  ctx.fillText('Downloaded securely from the Gravity Fitness member account.', 360, 1064);
  ctx.textAlign = 'left';

  return new Promise((resolve, reject) => canvas.toBlob(
    (blob) => blob ? resolve(blob) : reject(new Error('Could not create receipt image.')),
    'image/jpeg', 0.92,
  ));
}

export async function downloadMembershipReceipt(user, membership) {
  if (!receiptAvailable(membership)) throw new Error('No recorded payment is available for this membership.');
  const blob = await receiptBlob(user, membership);
  const safe = String(membership.membershipNumber || 'membership').replace(/[^a-z0-9_-]+/gi, '-');
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = `gravity-receipt-${safe}.jpg`;
  document.body.appendChild(link); link.click(); link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}
export function createReceiptButton(user, membership) {
  if (!receiptAvailable(membership)) return null;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn btn-outline member-receipt-download';
  button.textContent = 'Download receipt';
  button.addEventListener('click', async () => {
    const label = button.textContent;
    button.disabled = true;
    button.textContent = 'Preparing receipt...';
    try {
      await downloadMembershipReceipt(user, membership);
    } catch (error) {
      const status = document.getElementById('signed-in-status');
      if (status) {
        status.textContent = error?.message || 'Receipt could not be downloaded.';
        status.dataset.tone = 'error';
      }
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  });
  return button;
}
