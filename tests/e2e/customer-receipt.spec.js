const { test, expect } = require('@playwright/test');

test('signed-in member downloads receipt from real membership payment summary', async ({ page }) => {
  const now = Math.floor(Date.now() / 1000);
  const user = {
    id: 'customer-receipt', status: 'active', displayName: 'Receipt Member',
    email: 'receipt@example.com', emailVerified: true, phone: '+919876543210', phoneVerified: true,
    photoUrl: null, providers: ['password'], profileComplete: true, profile: {},
  };
  const current = {
    id: 'membership-current-1', membershipNumber: 'GF-REC-1001', planName: '3 Months',
    pricePaise: 300000, currency: 'INR', status: 'active', startsAt: now - 86400,
    endsAt: now + 89 * 86400, createdAt: now - 86400, daysRemaining: 89,
    payment: { totalPaise: 300000, paidPaise: 200000, pendingPaise: 100000 },
  };
  const history = [{
    id: 'membership-old-1', membershipNumber: 'GF-REC-0900', planName: '1 Month',
    pricePaise: 120000, currency: 'INR', status: 'expired', startsAt: now - 70 * 86400,
    endsAt: now - 40 * 86400, createdAt: now - 70 * 86400, daysRemaining: 0,
    payment: { totalPaise: 120000, paidPaise: 120000, pendingPaise: 0 },
  }];
  const upcoming = {
    id: 'membership-upcoming-1', membershipNumber: 'GF-REC-1100', planName: '1 Month',
    pricePaise: 120000, currency: 'INR', status: 'scheduled', startsAt: now + 90 * 86400,
    endsAt: now + 120 * 86400, createdAt: now, daysRemaining: 0,
    payment: { totalPaise: 120000, paidPaise: 0, pendingPaise: 120000 },
  };
  await page.route('**/api/auth/config', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ enabled: true, firebase: {} }),
  }));
  await page.route('**/api/auth/session', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ authenticated: true, user }),
  }));
  await page.route('**/api/me/membership', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ membership: { current, upcoming, history } }),
  }));
  await page.route('**/api/payment/config', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ enabled: false, paymentMode: 'disabled' }),
  }));
  await page.route('**/api/membership/plans', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ plans: [] }),
  }));
  await page.route('**/api/me/payments?limit=25', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ payments: [] }),
  }));
  await page.route('**/api/me/invoices?limit=25', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ invoices: [] }),
  }));
  await page.route('**/api/me/coaching', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ coaching: { latestMeasurements: [], goals: [], currentDiet: null } }),
  }));
  await page.route('**/api/me/notifications', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ reminders: [] }),
  }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/account');
  await expect(page.locator('#account-signed-in')).toBeVisible();
  await expect(page.locator('#membership-plan')).toHaveText('3 Months');
  const currentButton = page.locator('#membership-current-receipt').getByRole('button', { name: 'Download receipt' });
  await expect(currentButton).toBeVisible();
  await expect(page.locator('#membership-upcoming-receipt').getByRole('button', { name: 'Download receipt' })).toHaveCount(0);

  const downloadPromise = page.waitForEvent('download');
  await currentButton.click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe('gravity-receipt-GF-REC-1001.jpg');
  const stream = await download.createReadStream();
  let bytes = 0;
  for await (const chunk of stream) bytes += chunk.length;
  expect(bytes).toBeGreaterThan(1000);

  await page.locator('#membership-history-wrap summary').click();
  const historyButton = page.locator('#membership-history').getByRole('button', { name: 'Download receipt' });
  await expect(historyButton).toHaveCount(1);
});
