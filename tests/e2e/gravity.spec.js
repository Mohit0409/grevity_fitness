const { test, expect } = require('@playwright/test');
const AxeBuilder = require('@axe-core/playwright').default;

const widths = [320, 360, 375, 390, 430, 768, 1024, 1440];

function watchRuntime(page) {
  const problems = [];
  page.on('console', (message) => {
    if (message.type() === 'error' || message.type() === 'warning') {
      problems.push(`${message.type()}: ${message.text()}`);
    }
  });
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  return problems;
}

async function expectNoOverflow(page) {
  const metrics = await page.evaluate(() => {
    const viewport = document.documentElement.clientWidth;
    const overflowers = Array.from(document.body.querySelectorAll('*')).map((node) => {
      const rect = node.getBoundingClientRect();
      return { node, rect };
    }).filter(({ node, rect }) => rect.width > 0 && rect.right > viewport + 1 && getComputedStyle(node).display !== 'none')
      .slice(0, 8).map(({ node, rect }) => ({
        tag: node.tagName,
        id: node.id,
        className: String(node.className || ''),
        right: Math.round(rect.right),
        width: Math.round(rect.width),
        text: String(node.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 80),
      }));
    return { viewport, page: document.documentElement.scrollWidth, overflowers };
  });
  expect(metrics.page, JSON.stringify(metrics.overflowers, null, 2)).toBeLessThanOrEqual(metrics.viewport);
}

async function expectNoSeriousA11yFailures(page) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  const violations = result.violations.filter((item) => ['serious', 'critical'].includes(item.impact));
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
}

test('home publishes only verified facts and passes the visual release matrix', async ({ page }, testInfo) => {
  test.setTimeout(90_000);
  const runtimeProblems = watchRuntime(page);
  for (const width of widths) {
    await page.setViewportSize({ width, height: width <= 430 ? 844 : 900 });
    await page.goto('/');
    await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
    await expect(page.locator('.plan-card')).toHaveCount(3);
    await expect(page.locator('.plan-card').nth(0)).toContainText('₹1,200');
    await expect(page.locator('.plan-card').nth(1)).toContainText('₹3,000');
    await expect(page.locator('.plan-card').nth(2)).toContainText('₹10,000');
    await expect(page.locator('body')).not.toContainText('GST invoice available');
    await expectNoOverflow(page);
    const fixed = await page.locator('body *').evaluateAll((nodes) => nodes
      .filter((node) => getComputedStyle(node).position === 'fixed')
      .map((node) => node.id || node.className));
    expect(fixed.filter((name) => !['site-header', 'header'].includes(String(name))
      && !String(name).includes('skip-link'))).toEqual([]);
    if (width <= 768) {
      await expect(page.locator('#menu-open')).toBeVisible();
    } else {
      await expect(page.locator('.desktop-nav')).toBeVisible();
    }
    await page.screenshot({ path: testInfo.outputPath(`home-${width}.png`), fullPage: true });
  }
  expect(runtimeProblems).toEqual([]);
});

test('visit request validates, submits and returns an authoritative reference', async ({ page }, testInfo) => {
  const runtimeProblems = watchRuntime(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.getByRole('button', { name: 'Request a visit' }).first().click();
  await expect(page.locator('#request-dialog')).toBeVisible();
  await expect(page.locator('html')).toHaveClass(/modal-open/);
  await expect(page.locator('#enquiry-type')).toBeFocused();
  await page.locator('#enquiry-name').fill('Gravity QA Visitor');
  await page.locator('#enquiry-phone').fill('98765 43210');
  const preferredDate = await page.locator('#enquiry-date').getAttribute('min');
  await page.locator('#enquiry-date').fill(preferredDate);
  await page.locator('#enquiry-time').selectOption('morning');
  await page.getByRole('button', { name: 'Send request' }).click();
  await expect(page.getByRole('heading', { name: 'Gravity has your request.' })).toBeVisible();
  await expect(page.locator('#enquiry-reference')).toHaveText(/^GF-\d{6}-[A-F0-9]{6}$/);
  await expect(page.locator('#enquiry-whatsapp')).toHaveAttribute('href', /^https:\/\/wa\.me\/917999526112\?text=/);
  await page.screenshot({ path: testInfo.outputPath('request-success-390.png'), fullPage: true });
  expect(runtimeProblems).toEqual([]);
});

test('membership enquiry preserves the selected verified plan', async ({ page }) => {
  await page.goto('/#membership');
  await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
  await page.locator('.plan-card').filter({ hasText: '3 Months' }).getByRole('button').click();
  await expect(page.locator('#enquiry-type')).toHaveValue('membership');
  await expect(page.locator('#enquiry-plan')).toHaveValue(/.+/);
  await expect(page.locator('#enquiry-plan').locator('option:checked')).toContainText('3 Months — ₹3,000 / 3 months');
  await expect(page.locator('#enquiry-plan')).toHaveAttribute('required', '');
});

test('mobile navigation locks scrolling and restores focus', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('/');
  await page.locator('#menu-open').click();
  await expect(page.locator('#mobile-menu')).toBeVisible();
  await expect(page.locator('#menu-open')).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('html')).toHaveClass(/modal-open/);
  await page.locator('#menu-close').click();
  await expect(page.locator('#mobile-menu')).not.toBeVisible();
  await expect(page.locator('#menu-open')).toBeFocused();
  await expect(page.locator('#menu-open')).toHaveAttribute('aria-expanded', 'false');
  await expect(page.locator('html')).not.toHaveClass(/modal-open/);
});

test('signed-in account exposes explicit verified identity linking without eager provider loading', async ({ page }) => {
  const external = [];
  let sessionUser = {
    id: 'customer-email', status: 'active', displayName: 'Gravity Member',
    email: 'member@example.com', emailVerified: true, phone: null, phoneVerified: false,
    photoUrl: null, providers: ['password'], profileComplete: true, profile: {},
  };
  page.on('request', (request) => {
    const host = new URL(request.url()).hostname;
    if (!['127.0.0.1', 'localhost'].includes(host)) external.push(request.url());
  });
  await page.route('**/api/auth/config', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({
      enabled: true,
      firebase: {
        apiKey: 'public-test-key', authDomain: 'gravity-authe.firebaseapp.com',
        projectId: 'gravity-authe', appId: '1:123:web:test',
      },
    }),
  }));
  await page.route('**/api/auth/session', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ authenticated: true, user: sessionUser }),
  }));
  await page.route('**/api/me/membership', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ membership: { current: null, upcoming: null, history: [] } }),
  }));

  await page.goto('/account');
  await expect(page.locator('#account-signed-in')).toBeVisible();
  await expect(page.locator('#security-provider-count')).toHaveText('1 method');
  await expect(page.locator('#security-provider-summary')).toContainText('Email/password');
  await expect(page.locator('#link-google')).toBeHidden();
  await expect(page.locator('#link-phone-toggle')).toBeVisible();

  sessionUser = {
    ...sessionUser, id: 'customer-phone', email: null, emailVerified: false,
    phone: '+919876543210', phoneVerified: true, providers: ['phone'],
  };
  await page.reload();
  await expect(page.locator('#security-provider-summary')).toContainText('Mobile OTP');
  await expect(page.locator('#link-google')).toBeVisible();
  await expect(page.locator('#link-google')).toHaveText('Add verified Google email');
  await expect(page.locator('#link-phone-toggle')).toBeHidden();
  expect(external).toEqual([]);
});

test('account fails closed without loading external authentication providers', async ({ page }) => {
  const external = [];
  page.on('request', (request) => {
    const host = new URL(request.url()).hostname;
    if (!['127.0.0.1', 'localhost'].includes(host)) external.push(request.url());
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/account');
  await expect(page.locator('#account-unavailable')).toBeVisible();
  await expect(page.locator('#account-checking')).toBeHidden();
  await expect(page.locator('#account-signed-out')).toBeHidden();
  await expectNoOverflow(page);
  expect(external).toEqual([]);
});

test('secondary routes, canonical metadata and privacy review marker are complete', async ({ page }) => {
  const cases = [
    ['/coaching', 'Start with your goal.'],
    ['/gallery', 'Current posts, from the source.'],
    ['/privacy', 'Clear handling of your information.'],
  ];
  for (const [route, heading] of cases) {
    await page.goto(route);
    await expect(page.getByRole('heading', { name: heading, exact: false })).toBeVisible();
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', new RegExp(`${route}$`));
    await expectNoOverflow(page);
  }
  await expect(page.locator('body')).toContainText('REQUIRES_OPERATOR_LEGAL_REVIEW');
  await page.goto('/trainers');
  await expect(page.getByRole('heading', { name: 'Start with your goal.', exact: false })).toBeVisible();
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', /\/coaching$/);
  await expectNoOverflow(page);
  const robots = await (await page.request.get('/robots.txt')).text();
  const sitemap = await (await page.request.get('/sitemap.xml')).text();
  expect(robots).toContain('/sitemap.xml');
  for (const route of ['/', '/coaching', '/gallery', '/privacy']) expect(sitemap).toContain(route);
  expect(sitemap).not.toContain('/trainers');
});

test('public pages have no serious or critical automated accessibility violations', async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto('/');
  await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
  await expectNoSeriousA11yFailures(page);
  await page.getByRole('button', { name: 'Request a visit' }).first().click();
  await expectNoSeriousA11yFailures(page);
  await page.locator('#request-close').click();
  for (const route of ['/coaching', '/trainers', '/gallery', '/privacy']) {
    await page.goto(route);
    await expectNoSeriousA11yFailures(page);
  }
});

const publicRoutes = ['/', '/coaching', '/gallery', '/privacy'];
const responsiveRoutes = [...publicRoutes, '/trainers'];

async function expectTouchTargets(page) {
  const failures = await page.locator('a, button, summary, input, select, textarea').evaluateAll((nodes) => nodes.flatMap((node) => {
    if (node.classList.contains('skip-link')) return [];
    const style = getComputedStyle(node);
    const rect = node.getBoundingClientRect();
    if (style.display === 'none' || style.visibility === 'hidden' || rect.width === 0 || rect.height === 0) return [];
    if (rect.width >= 44 && rect.height >= 44) return [];
    return [{
      element: node.tagName.toLowerCase(),
      copy: (node.textContent || node.getAttribute('aria-label') || '').trim().slice(0, 50),
      width: Math.round(rect.width * 10) / 10,
      height: Math.round(rect.height * 10) / 10,
    }];
  }));
  expect(failures, JSON.stringify(failures, null, 2)).toEqual([]);
}

test('all public routes pass the complete responsive width matrix', async ({ page }) => {
  test.setTimeout(90_000);
  const runtimeProblems = watchRuntime(page);
  for (const route of responsiveRoutes) {
    await page.setViewportSize({ width: widths[0], height: 844 });
    await page.goto(route);
    if (route === '/') await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
    for (const width of widths) {
      await page.setViewportSize({ width, height: width <= 430 ? 844 : 900 });
      await expectNoOverflow(page);
      if (width <= 980) {
        await expect(page.locator('#menu-open')).toBeVisible();
        await expect(page.locator('.desktop-nav')).toBeHidden();
      } else {
        await expect(page.locator('#menu-open')).toBeHidden();
        await expect(page.locator('.desktop-nav')).toBeVisible();
      }
      if (width <= 768) await expectTouchTargets(page);
    }
  }
  expect(runtimeProblems).toEqual([]);
});

test('mobile public layouts stay compact without sacrificing tap targets', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('/');
  await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
  const compact = await page.evaluate(() => ({
    heroHeading: parseFloat(getComputedStyle(document.querySelector('.hero h1')).fontSize),
    heroArt: document.querySelector('.hero-art').getBoundingClientRect().height,
    sectionPadding: parseFloat(getComputedStyle(document.querySelector('#training')).paddingTop),
    pathMinHeight: getComputedStyle(document.querySelector('.path-card')).minHeight,
    blur: getComputedStyle(document.querySelector('.site-header')).backdropFilter,
  }));
  expect(compact.heroHeading).toBeLessThanOrEqual(60);
  expect(compact.heroArt).toBeLessThanOrEqual(302);
  expect(compact.sectionPadding).toBe(60);
  expect(compact.pathMinHeight).toBe('0px');
  expect(compact.blur).toBe('none');
  await expectTouchTargets(page);
});
test('public metadata is complete and consistent on every indexable route', async ({ page }) => {
  for (const route of publicRoutes) {
    await page.goto(route);
    await expect(page.locator('meta[name="description"]')).toHaveAttribute('content', /.{20,}/);
    await expect(page.locator('meta[property="og:type"]')).toHaveAttribute('content', 'website');
    await expect(page.locator('meta[property="og:locale"]')).toHaveAttribute('content', 'en_IN');
    await expect(page.locator('meta[property="og:site_name"]')).toHaveAttribute('content', 'Gravity Fitness');
    await expect(page.locator('meta[property="og:title"]')).toHaveAttribute('content', /Gravity Fitness/);
    await expect(page.locator('meta[property="og:description"]')).toHaveAttribute('content', /.{20,}/);
    await expect(page.locator('meta[property="og:url"]')).toHaveAttribute('content', new RegExp(`${route === '/' ? '/$' : `${route}$`}`));
    await expect(page.locator('meta[property="og:image"]')).toHaveAttribute('content', /\/assets\/og-gravity\.png$/);
    await expect(page.locator('meta[property="og:image:alt"]')).toHaveAttribute('content', 'Gravity Fitness Neemuch');
    await expect(page.locator('meta[name="twitter:card"]')).toHaveAttribute('content', 'summary_large_image');
    await expect(page.locator('meta[name="twitter:image"]')).toHaveAttribute('content', /\/assets\/og-gravity\.png$/);
    await expect(page.locator('meta[name="twitter:image:alt"]')).toHaveAttribute('content', 'Gravity Fitness Neemuch');
    await expect(page.locator('meta[name="twitter:title"]')).toHaveAttribute('content', /Gravity Fitness/);
    await expect(page.locator('meta[name="twitter:description"]')).toHaveAttribute('content', /.{20,}/);
    await expect(page.locator('link[rel="stylesheet"]')).toHaveAttribute('href', /gravity2-public-ui3/);
    await expect(page.locator('script[src^="/js/public-page.js"]')).toHaveAttribute('src', /gravity2-public-ui4/);
  }
});

test('mobile navigation labels current page and Escape restores the trigger', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('/coaching');
  await page.locator('#menu-open').click();
  await expect(page.locator('#mobile-menu')).toBeVisible();
  await expect(page.locator('#mobile-menu nav')).toHaveAttribute('aria-label', 'Mobile navigation');
  await expect(page.locator('#mobile-menu a[aria-current="page"]')).toHaveText(/Coaching/);
  await expect(page.locator('#mobile-menu a[aria-current="page"]')).toHaveAccessibleName('Coaching');
  const menuIndexes = page.locator('#mobile-menu nav a > span');
  await expect(menuIndexes).toHaveCount(5);
  for (let index = 0; index < 5; index += 1) await expect(menuIndexes.nth(index)).toHaveAttribute('aria-hidden', 'true');
  const finalMenuAction = page.locator('#mobile-menu > .button');
  await finalMenuAction.focus();
  await page.keyboard.press('Tab');
  const focusIsTrapped = await page.locator('#mobile-menu').evaluate((menu) => menu.contains(document.activeElement));
  expect(focusIsTrapped).toBe(true);
  const menuMetrics = await page.locator('#mobile-menu').evaluate((node) => ({
    clientHeight: node.clientHeight,
    scrollHeight: node.scrollHeight,
  }));
  expect(menuMetrics.scrollHeight).toBeLessThanOrEqual(menuMetrics.clientHeight + 80);
  await page.keyboard.press('Escape');
  await expect(page.locator('#mobile-menu')).not.toBeVisible();
  await expect(page.locator('#menu-open')).toBeFocused();
  await expect(page.locator('#menu-open')).toHaveAttribute('aria-expanded', 'false');
  await expect(page.locator('html')).not.toHaveClass(/modal-open/);
});

test('public startup bundle stays lean and makes no third-party startup requests', async ({ page }) => {
  const external = [];
  page.on('request', (request) => {
    const host = new URL(request.url()).hostname;
    if (!['127.0.0.1', 'localhost'].includes(host)) external.push(request.url());
  });
  await page.goto('/');
  await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
  const startupAssets = await page.locator('link[rel="stylesheet"], script[src]').evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute('href') || node.getAttribute('src')).filter(Boolean));
  expect(startupAssets).toHaveLength(4);
  let rawBytes = (await (await page.request.get('/')).body()).length;
  for (const asset of startupAssets) {
    const response = await page.request.get(asset);
    expect(response.ok(), asset).toBeTruthy();
    rawBytes += (await response.body()).length;
  }
  expect(rawBytes).toBeLessThanOrEqual(64 * 1024);
  expect(external).toEqual([]);
});

test('membership loading geometry matches the rendered card grid', async ({ page }) => {
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
    await page.goto('/#membership');
    const plans = page.locator('#public-membership-plans');
    await expect(plans).toHaveAttribute('aria-busy', 'false');
    const metrics = await plans.evaluate((grid) => {
      const gridStyle = getComputedStyle(grid);
      const probe = document.createElement('div');
      probe.className = 'plan-skeleton';
      probe.style.cssText = 'display:block;position:absolute;visibility:hidden;pointer-events:none';
      document.body.appendChild(probe);
      const skeletonHeight = parseFloat(getComputedStyle(probe).minHeight);
      probe.remove();
      const columnCount = gridStyle.gridTemplateColumns.split(' ').filter(Boolean).length;
      const rowCount = Math.ceil(3 / columnCount);
      const rowGap = parseFloat(gridStyle.rowGap);
      return {
        renderedHeight: grid.getBoundingClientRect().height,
        reservedHeight: (skeletonHeight * rowCount) + (rowGap * (rowCount - 1)),
      };
    });
    expect(Math.abs(metrics.renderedHeight - metrics.reservedHeight)).toBeLessThanOrEqual(2);
  }
});
test('keyboard-only public flow exposes skip, FAQ and enquiry controls', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 900 });
  await page.goto('/');
  await page.keyboard.press('Tab');
  await expect(page.locator('.skip-link')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#main-content$/);
  const firstFaq = page.locator('.faq-list details').first();
  const summary = firstFaq.locator('summary');
  await summary.focus();
  await page.keyboard.press('Enter');
  await expect(firstFaq).toHaveAttribute('open', '');

  const request = page.getByRole('button', { name: 'Request a visit' }).first();
  await request.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#request-dialog')).toBeVisible();
  await expect(page.locator('#enquiry-type')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.locator('#request-dialog')).not.toBeVisible();
  await expect(request).toBeFocused();
});

test('reduced motion removes continuous public animation and smooth scrolling', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  const motion = await page.evaluate(() => {
    const probe = document.createElement('div');
    probe.className = 'plan-skeleton';
    document.body.appendChild(probe);
    const animationName = getComputedStyle(probe, '::after').animationName;
    probe.remove();
    return {
      scrollBehavior: getComputedStyle(document.documentElement).scrollBehavior,
      transitionDuration: getComputedStyle(document.querySelector('.button')).transitionDuration,
      animationName,
    };
  });
  expect(motion.scrollBehavior).toBe('auto');
  expect(motion.animationName).toBe('none');
  expect(parseFloat(motion.transitionDuration)).toBeLessThanOrEqual(0.001);
});

test('public routes tolerate 200 percent text resizing without horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 900 });
  for (const route of publicRoutes) {
    await page.goto(route);
    await page.evaluate(() => { document.documentElement.style.fontSize = '200%'; });
    await expectNoOverflow(page);
    await expect(page.locator('main')).toBeVisible();
    await expect(page.locator('h1')).toBeVisible();
  }
});


test('public pages keep a valid semantic heading outline and safe external links', async ({ page }) => {
  for (const route of publicRoutes) {
    await page.goto(route);
    await expect(page.locator('main h1')).toHaveCount(1);
    const outline = await page.locator('h1, h2, h3, h4, h5, h6').evaluateAll((nodes) => nodes.map((node) => Number(node.tagName.slice(1))));
    expect(outline[0]).toBe(1);
    for (let index = 1; index < outline.length; index += 1) {
      expect(outline[index] - outline[index - 1], `${route} heading jump at ${index}`).toBeLessThanOrEqual(1);
    }
    const unsafeTargets = await page.locator('a[target="_blank"]').evaluateAll((links) => links.flatMap((link) => {
      const rel = new Set((link.getAttribute('rel') || '').split(/\s+/).filter(Boolean));
      return rel.has('noopener') && rel.has('noreferrer') ? [] : [link.getAttribute('href')];
    }));
    expect(unsafeTargets, `${route} has unsafe new-tab links`).toEqual([]);
  }
});

test('all same-origin public navigation links resolve successfully', async ({ page, request }) => {
  const paths = new Set();
  for (const route of publicRoutes) {
    await page.goto(route);
    const hrefs = await page.locator('a[href]').evaluateAll((links) => links.map((link) => link.getAttribute('href')));
    for (const href of hrefs) {
      if (!href || href.startsWith('#') || /^(?:tel:|mailto:|https?:\/\/)/i.test(href)) continue;
      paths.add(new URL(href, 'http://gravity.local').pathname);
    }
  }
  for (const path of paths) {
    const response = await request.get(path);
    expect(response.status(), `${path} should resolve`).toBeLessThan(400);
  }
});

test('public pages provide a useful no-JavaScript contact fallback', async ({ browser }) => {
  const context = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  try {
    for (const route of publicRoutes) {
      await page.goto(route);
      await expect(page.locator('.noscript-banner')).toBeVisible();
      await expect(page.locator('.noscript-banner a[href^="tel:"]')).toHaveAttribute('href', 'tel:+917999526112');
      await expectNoOverflow(page);
    }
    await page.goto('/');
    await expect(page.locator('#public-membership-plans')).toBeHidden();
    await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
    await expect(page.locator('.membership-noscript')).toBeVisible();
  } finally {
    await context.close();
  }
});

test('membership API failure degrades to a clear contact state', async ({ page }) => {
  await page.route('**/api/membership/plans', (route) => route.fulfill({
    status: 503,
    contentType: 'application/json',
    body: JSON.stringify({ error: 'temporarily_unavailable' }),
  }));
  await page.goto('/#membership');
  await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
  await expect(page.locator('.plan-card')).toHaveCount(1);
  await expect(page.locator('.plan-card')).toContainText('Prices unavailable');
  await expect(page.locator('.plan-card a[href^="tel:"]')).toHaveAttribute('href', 'tel:+917999526112');
});

test('public controls remain distinguishable in forced-colors mode', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ forcedColors: 'active' });
  await page.goto('/');
  await expect(page.locator('#public-membership-plans')).toHaveAttribute('aria-busy', 'false');
  const button = page.locator('.hero-actions .button').first();
  await expect(button).toBeVisible();
  const styles = await button.evaluate((node) => {
    const style = getComputedStyle(node);
    return {
      forcedColorAdjust: style.forcedColorAdjust,
      borderStyle: style.borderStyle,
      borderWidth: parseFloat(style.borderTopWidth),
    };
  });
  expect(styles.forcedColorAdjust).toBe('auto');
  expect(styles.borderStyle).not.toBe('none');
  expect(styles.borderWidth).toBeGreaterThanOrEqual(1);
});


async function mockSignedInNotificationAccount(page, responder) {
  const user = {
    id: 'customer-notification-test', status: 'active', displayName: 'Gravity Member',
    email: 'member@example.com', emailVerified: true, phone: '+919876543210', phoneVerified: true,
    photoUrl: null, providers: ['password', 'phone'], profileComplete: true, profile: {},
  };
  await page.route('**/api/auth/config', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({
      enabled: true,
      firebase: { apiKey: 'public-test-key', authDomain: 'gravity-authe.firebaseapp.com', projectId: 'gravity-authe', appId: '1:123:web:test' },
    }),
  }));
  await page.route('**/api/auth/session', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ authenticated: true, user }),
  }));
  await page.route('**/api/me/membership', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ membership: { current: null, upcoming: null, history: [] } }),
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
  await page.route('**/api/me/notifications', async (route) => {
    const response = typeof responder === 'function' ? responder() : responder;
    await route.fulfill({ contentType: 'application/json', ...response });
  });
}

async function mockNotificationAdmin(page, responder, onScan = null) {
  const admin = { id: 'admin-notification-test', username: 'owner', role: 'owner', permissions: ['notifications.manage'] };
  await page.route('**/api/admin/session', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ configured: true, bootstrapRequired: false, authenticated: true, admin }),
  }));
  await page.route('**/api/admin/dashboard', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ customers: { total: 0, active: 0, disabled: 0 }, admins: { active: 1 }, recentAudit: [] }),
  }));
  await page.route('**/api/admin/members?q=*', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ members: [] }),
  }));
  await page.route('**/api/admin/memberships/expiring?days=7', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ memberships: [] }),
  }));
  await page.route('**/api/admin/notifications?limit=100', async (route) => {
    const response = typeof responder === 'function' ? responder() : responder;
    await route.fulfill({ contentType: 'application/json', ...response });
  });
  await page.route('**/api/admin/notifications/scan', async (route) => {
    if (onScan) onScan(route.request().postDataJSON());
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ scan: { created: 0, deduped: 0, suppressedRenewed: 0 } }) });
  });
}

function notificationFixture() {
  const now = Math.floor(Date.now() / 1000);
  return [
    {
      id: 'reminder-internal-7', eventType: 'membership_expiry', customerId: 'customer-internal-1', membershipId: 'membership-internal-1',
      triggerDays: 7, state: 'pending', customer: { displayName: 'Asha Member' },
      payload: { planName: '3 Months', membershipNumber: 'GF-M-1001', endsAt: now + 7 * 86400 },
      deliveries: [
        { id: 'delivery-internal-1', recipientRole: 'customer', channel: 'email', status: 'sent', lastErrorCode: null },
        { id: 'delivery-internal-2', recipientRole: 'customer', channel: 'sms', status: 'queued' },
        { id: 'delivery-internal-3', recipientRole: 'customer', channel: 'whatsapp', status: 'blocked_external_config' },
        { id: 'delivery-internal-4', recipientRole: 'owner', channel: 'email', status: 'sent' },
        { id: 'delivery-internal-5', recipientRole: 'owner', channel: 'sms', status: 'failed', nextAttemptAt: now + 3600, lastErrorCode: 'sms_delivery_failed' },
        { id: 'delivery-internal-6', recipientRole: 'owner', channel: 'whatsapp', status: 'missing_recipient' },
      ],
    },
    {
      id: 'reminder-internal-3', eventType: 'membership_expiry', customerId: 'customer-internal-4', membershipId: 'membership-internal-4',
      triggerDays: 3, state: 'pending', customer: { displayName: 'Neha Member' },
      payload: { planName: '1 Month', membershipNumber: 'GF-M-1004', endsAt: now + 3 * 86400 },
      deliveries: [
        { recipientRole: 'customer', channel: 'email', status: 'missing_recipient' },
        { recipientRole: 'customer', channel: 'sms', status: 'missing_recipient' },
        { recipientRole: 'customer', channel: 'whatsapp', status: 'missing_recipient' },
        { recipientRole: 'owner', channel: 'email', status: 'missing_recipient' },
        { recipientRole: 'owner', channel: 'sms', status: 'missing_recipient' },
        { recipientRole: 'owner', channel: 'whatsapp', status: 'missing_recipient' },
      ],
    },
    {
      id: 'reminder-internal-1', eventType: 'membership_expiry', customerId: 'customer-internal-5', membershipId: 'membership-internal-5',
      triggerDays: 1, state: 'pending', customer: { displayName: 'Ishan Member' },
      payload: { planName: null, membershipNumber: null, endsAt: 'not-a-date' },
      deliveries: [
        { recipientRole: 'customer', channel: 'email', status: 'queued' },
        { recipientRole: 'customer', channel: 'sms', status: 'queued' },
        { recipientRole: 'customer', channel: 'whatsapp', status: 'queued' },
        { recipientRole: 'owner', channel: 'email', status: 'queued' },
        { recipientRole: 'owner', channel: 'sms', status: 'queued' },
        { recipientRole: 'owner', channel: 'whatsapp', status: 'queued' },
      ],
    },
    {
      id: 'reminder-internal-0', eventType: 'membership_expiry', customerId: 'customer-internal-2', membershipId: 'membership-internal-2',
      triggerDays: 0, state: 'pending', customer: { displayName: 'Ravi Member' },
      payload: { planName: '1 Month', membershipNumber: 'GF-M-1002', endsAt: now - 1800 },
      deliveries: [
        { recipientRole: 'customer', channel: 'email', status: 'failed', nextAttemptAt: null, lastErrorCode: 'smtp_delivery_failed' },
        { recipientRole: 'customer', channel: 'sms', status: 'missing_recipient' },
        { recipientRole: 'customer', channel: 'whatsapp', status: 'queued' },
        { recipientRole: 'owner', channel: 'email', status: 'blocked_external_config' },
        { recipientRole: 'owner', channel: 'sms', status: 'sent' },
      ],
    },
    {
      id: 'reminder-internal-suppressed', eventType: 'membership_expiry', customerId: 'customer-internal-3', membershipId: 'membership-internal-3',
      triggerDays: 3, state: 'suppressed', customer: { displayName: 'Renewed Member' },
      payload: { planName: '1 Year', membershipNumber: 'GF-M-1003', endsAt: now + 3 * 86400 },
      deliveries: [
        { recipientRole: 'customer', channel: 'email', status: 'sent' },
        { recipientRole: 'customer', channel: 'sms', status: 'queued' },
        { recipientRole: 'customer', channel: 'whatsapp', status: 'blocked_external_config' },
        { recipientRole: 'owner', channel: 'email', status: 'queued' },
        { recipientRole: 'owner', channel: 'sms', status: 'queued' },
        { recipientRole: 'owner', channel: 'whatsapp', status: 'queued' },
      ],
    },
  ];
}

test('customer membership expiry reminder history is clear and privacy-safe', async ({ page }, testInfo) => {
  const runtimeProblems = watchRuntime(page);
  const now = Math.floor(Date.now() / 1000);
  const reminders = [7, 3, 1, 0].map((triggerDays, index) => ({
    id: `customer-reminder-${index}`, eventType: 'membership_expiry', triggerDays,
    state: 'pending', payload: { planName: index === 0 ? '3 Months' : '1 Month', membershipNumber: `GF-M-${index}`, endsAt: now + triggerDays * 86400 },
    deliveries: [
      { id: `private-delivery-${index}`, recipientRole: 'customer', channel: 'email', status: index ? 'queued' : 'sent', lastErrorCode: 'private_provider_error' },
      ...(index === 0 ? [{ id: 'owner-hidden-delivery', recipientRole: 'owner', channel: 'email', status: 'failed', lastErrorCode: 'owner_secret_error' }] : []),
    ],
  }));
  reminders.push({
    id: 'customer-reminder-suppressed', eventType: 'membership_expiry', triggerDays: 3, state: 'suppressed',
    payload: { planName: '1 Year', membershipNumber: 'GF-M-RENEW', endsAt: now + 3 * 86400 },
    deliveries: [{ id: 'private-delivery-suppressed', recipientRole: 'customer', channel: 'whatsapp', status: 'blocked_external_config' }],
  });
  await mockSignedInNotificationAccount(page, { status: 200, body: JSON.stringify({ notifications: reminders }) });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/account');
  const card = page.locator('#notification-history-card');
  await expect(card).toBeVisible();
  await expect(card).toContainText('Membership expires in 7 days');
  await expect(card).toContainText('Membership expires in 3 days');
  await expect(card).toContainText('Membership expires tomorrow');
  await expect(card).toContainText('Membership expired today');
  await expect(card).toContainText('Renewal confirmed. This reminder was stopped.');
  await expect(card).toContainText('GF-M-0');
  await expect(card).toContainText('3 Months');
  await expect(card.getByLabel('Reminder status: Sent')).toHaveCount(1);
  await expect(card.getByLabel('Reminder status: Pending')).toHaveCount(3);
  await expect(card.getByLabel('Reminder status: Suppressed after renewal')).toHaveCount(1);
  const factValues = await card.locator('.notification-reminder-facts dd').allTextContents();
  expect(factValues).not.toContain('Not available');
  const privateText = await card.innerText();
  for (const forbidden of ['SMS', 'WhatsApp', 'blocked_external_config', 'private_provider_error', 'owner_secret_error', 'private-delivery', 'owner-hidden-delivery', 'recipientRole', 'attemptCount']) {
    expect(privateText).not.toContain(forbidden);
  }
  await expectNoSeriousA11yFailures(page);
  await page.screenshot({ path: testInfo.outputPath('customer-reminders-390.png'), fullPage: true });
  for (const width of widths) {
    await page.setViewportSize({ width, height: width <= 430 ? 844 : 900 });
    await expectNoOverflow(page);
  }
  expect(runtimeProblems).toEqual([]);
});

test('customer reminder history handles empty and unavailable states', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  let mode = 'empty';
  await mockSignedInNotificationAccount(page, () => mode === 'empty'
    ? { status: 200, body: JSON.stringify({ notifications: [] }) }
    : { status: 503, body: JSON.stringify({ error: 'provider_raw_error_should_not_render' }) });
  await page.goto('/account');
  await expect(page.locator('#notification-history-list')).toHaveText('No membership reminders yet.');
  expect(runtimeProblems).toEqual([]);
  mode = 'error';
  await page.reload();
  await expect(page.locator('#notification-history-list')).toContainText('Reminder history is temporarily unavailable. Try again later.');
  await expect(page.locator('#notification-history-card')).not.toContainText('provider_raw_error_should_not_render');
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)'))).toEqual([]);
});

test('admin expiry notifications separate customer and owner delivery truthfully', async ({ page }, testInfo) => {
  test.setTimeout(90_000);
  const runtimeProblems = watchRuntime(page);
  const notifications = notificationFixture();
  let scanBody = null;
  const response = {
    status: 200,
    body: JSON.stringify({
      notifications,
      providerBlockers: { email: 'READY', sms: 'BLOCKED_ADAPTER_MISSING', whatsapp: 'BLOCKED_EXTERNAL_CONFIG' },
    }),
  };
  await mockNotificationAdmin(page, response, (body) => { scanBody = body; });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin');
  await expect(page.locator('#app')).toBeVisible();
  if (await page.locator('#sidebarOpen').isVisible()) await page.locator('#sidebarOpen').click();
  await page.locator('#notificationsNav').click();
  await page.locator('#automaticMessagingPanel > summary').click();
  await expect(page.locator('#notificationsList')).toHaveAttribute('aria-busy', 'false');
  await expect(page.locator('.notification-admin-card')).toHaveCount(5);

  const asha = page.locator('.notification-admin-card').filter({ hasText: 'Asha Member' });
  const ashaCustomer = asha.locator('.notification-audience').filter({ hasText: 'Customer notifications' });
  const ashaOwner = asha.locator('.notification-audience').filter({ hasText: 'Owner notifications' });
  await expect(ashaCustomer.getByLabel('Email: Sent')).toBeVisible();
  await expect(ashaCustomer.getByLabel('SMS: Queued')).toBeVisible();
  await expect(ashaCustomer.getByLabel('WhatsApp: Configuration required')).toBeVisible();
  await expect(ashaOwner.getByLabel('Email: Sent')).toBeVisible();
  await expect(ashaOwner.getByLabel('SMS: Retrying')).toBeVisible();
  await expect(ashaOwner.getByLabel('WhatsApp: Missing recipient')).toBeVisible();

  const ravi = page.locator('.notification-admin-card').filter({ hasText: 'Ravi Member' });
  await expect(ravi).toContainText('Expired today');
  await expect(ravi.locator('.notification-audience').filter({ hasText: 'Customer notifications' }).getByLabel('Email: Failed')).toBeVisible();
  await expect(ravi.locator('.notification-audience').filter({ hasText: 'Customer notifications' }).getByLabel('SMS: Missing recipient')).toBeVisible();
  await expect(ravi.locator('.notification-audience').filter({ hasText: 'Owner notifications' }).getByLabel('Email: Configuration required')).toBeVisible();
  await expect(ravi.locator('.notification-audience').filter({ hasText: 'Owner notifications' }).getByLabel('WhatsApp: Status unavailable')).toBeVisible();

  const neha = page.locator('.notification-admin-card').filter({ hasText: 'Neha Member' });
  await expect(neha.locator('.notification-audience').filter({ hasText: 'Customer notifications' }).getByLabel('Email: Missing recipient')).toBeVisible();
  await expect(neha.locator('.notification-audience').filter({ hasText: 'Customer notifications' }).getByLabel('SMS: Missing recipient')).toBeVisible();
  await expect(neha.locator('.notification-audience').filter({ hasText: 'Owner notifications' }).getByLabel('Email: Missing recipient')).toBeVisible();
  await expect(neha.locator('.notification-audience').filter({ hasText: 'Owner notifications' }).getByLabel('SMS: Missing recipient')).toBeVisible();

  const ishan = page.locator('.notification-admin-card').filter({ hasText: 'Ishan Member' });
  await expect(ishan).toContainText('Membership number unavailable');
  await expect(ishan).toContainText('Not available');

  const renewed = page.locator('.notification-admin-card').filter({ hasText: 'Renewed Member' });
  await expect(renewed).toContainText('Suppressed after renewal');
  await expect(renewed.locator('.notification-audience').filter({ hasText: 'Customer notifications' }).getByLabel('Email: Sent')).toBeVisible();
  await expect(renewed.locator('.notification-audience').filter({ hasText: 'Customer notifications' }).getByLabel('SMS: Suppressed after renewal')).toBeVisible();
  await expect(renewed.locator('.notification-audience').filter({ hasText: 'Owner notifications' }).getByLabel('WhatsApp: Suppressed after renewal')).toBeVisible();

  await expect(page.getByLabel('Email provider: Ready')).toBeVisible();
  await expect(page.getByLabel('SMS provider: Configuration required')).toBeVisible();
  await expect(page.getByLabel('WhatsApp provider: Configuration required')).toBeVisible();
  const workspaceText = await page.locator('#notificationsView').innerText();
  for (const forbidden of ['delivery-internal', 'customer-internal', 'membership-internal', 'sms_delivery_failed', 'smtp_delivery_failed', 'BLOCKED_ADAPTER_MISSING', 'BLOCKED_EXTERNAL_CONFIG']) {
    expect(workspaceText).not.toContain(forbidden);
  }

  const filter = page.locator('#notificationFilter');
  await filter.selectOption('window7');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('1 of 5 reminders shown');
  await filter.selectOption('window3');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('1 of 5 reminders shown');
  await filter.selectOption('window1');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('1 of 5 reminders shown');
  await filter.selectOption('expired');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('1 of 5 reminders shown');
  await filter.selectOption('failed');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('2 of 5 reminders shown');
  await filter.selectOption('blocked');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('3 of 5 reminders shown');
  await filter.selectOption('missing');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('3 of 5 reminders shown');
  await filter.selectOption('suppressed');
  await expect(page.locator('#notificationFilterSummary')).toHaveText('1 of 5 reminders shown');
  await filter.focus();
  await expect(filter).toBeFocused();
  await page.keyboard.press('Home');
  await page.keyboard.press('End');
  await page.keyboard.press('Tab');
  await expect(filter).toHaveValue('suppressed');

  await page.locator('#notificationDays').selectOption('0');
  await page.locator('#scanNotifications').click();
  await expect.poll(() => scanBody).toEqual({ daysBefore: 0 });
  await filter.selectOption('all');
  await filter.focus();
  const focusStyle = await filter.evaluate((node) => ({ style: getComputedStyle(node).outlineStyle, width: parseFloat(getComputedStyle(node).outlineWidth) }));
  expect(focusStyle.style).not.toBe('none');
  expect(focusStyle.width).toBeGreaterThanOrEqual(2);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const motion = await asha.evaluate((node) => ({ animation: getComputedStyle(node).animationName, transition: getComputedStyle(node).transitionDuration }));
  expect(motion.animation).toBe('none');
  expect(motion.transition).toBe('0s');
  await expectNoSeriousA11yFailures(page);
  await page.screenshot({ path: testInfo.outputPath('admin-reminders-390.png'), fullPage: true });

  await filter.selectOption('all');
  for (const width of widths) {
    await page.setViewportSize({ width, height: width <= 430 ? 844 : 900 });
    await expectNoOverflow(page);
    if (width <= 430) {
      for (const control of ['#notificationDays', '#scanNotifications', '#notificationFilter']) {
        const box = await page.locator(control).boundingBox();
        expect(box.height, `${control} touch target at ${width}`).toBeGreaterThanOrEqual(44);
      }
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => { document.documentElement.style.fontSize = '200%'; });
  await expectNoOverflow(page);
  await expect(page.locator('#notificationsList')).toBeVisible();
  await page.evaluate(() => { document.documentElement.style.fontSize = ''; });
  expect(runtimeProblems).toEqual([]);
});

test('admin notifications handle all providers blocked, empty data and API failure', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  let mode = 'empty';
  await mockNotificationAdmin(page, () => mode === 'empty'
    ? {
      status: 200,
      body: JSON.stringify({
        notifications: [],
        providerBlockers: { email: 'BLOCKED_EXTERNAL_CONFIG', sms: 'BLOCKED_ADAPTER_MISSING', whatsapp: 'BLOCKED_EXTERNAL_CONFIG' },
      }),
    }
    : mode === 'forbidden'
      ? { status: 403, body: JSON.stringify({ error: 'forbidden_internal_detail' }) }
      : { status: 503, body: JSON.stringify({ error: 'raw_backend_error_should_not_render' }) });
  await page.goto('/admin');
  await page.locator('#notificationsNav').click();
  await page.locator('#automaticMessagingPanel > summary').click();
  await expect(page.locator('.notification-provider--blocked')).toHaveCount(3);
  await expect(page.locator('#notificationsList')).toHaveText('No membership expiry reminders yet.');
  await expect(page.locator('#notificationsView')).not.toContainText('BLOCKED_EXTERNAL_CONFIG');
  await expect(page.locator('#notificationsView')).not.toContainText('BLOCKED_ADAPTER_MISSING');
  expect(runtimeProblems).toEqual([]);
  mode = 'error';
  await page.evaluate(() => window.GravityNotificationAdmin.renderWorkspace());
  await expect(page.locator('#notificationsList')).toContainText('Notification data is temporarily unavailable. Try again later.');
  await expect(page.locator('#notificationsView')).not.toContainText('raw_backend_error_should_not_render');
  mode = 'forbidden';
  await page.evaluate(() => window.GravityNotificationAdmin.renderWorkspace());
  await expect(page.locator('#notificationsList')).toContainText('no longer has access to notification operations');
  await expect(page.locator('#notificationBlockers')).toBeEmpty();
  await expect(page.locator('#scanNotifications')).toBeDisabled();
  await expect(page.locator('#notificationsNav')).toBeHidden();
  await expect(page.locator('#notificationsView')).not.toContainText('forbidden_internal_detail');
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)') && !problem.includes('403 (Forbidden)'))).toEqual([]);
});


async function mockAdminSoftware(page, options = {}) {
  const now = Math.floor(Date.now() / 1000);
  const day = 86400;
  const current = new Date(now * 1000);
  const dayStart = Math.floor(new Date(current.getFullYear(), current.getMonth(), current.getDate()).getTime() / 1000);
  const monthStart = Math.floor(new Date(current.getFullYear(), current.getMonth(), 1).getTime() / 1000);
  const admin = options.admin || { id: 'owner-ui-test', username: 'owner', role: 'owner', permissions: ['*'] };
  const authState = { authenticated: !options.startUnauthenticated };
  const plans = [
    { id: 'plan-basic', code: 'one-month', name: '1 Month', pricePaise: 120000, currency: 'INR', durationMonths: 1, status: 'active', sortOrder: 1 },
    { id: 'plan-pro', code: 'three-months', name: '3 Months', pricePaise: 300000, currency: 'INR', durationMonths: 3, status: 'active', sortOrder: 2 },
    { id: 'plan-elite', code: 'one-year', name: '1 Year', pricePaise: 1000000, currency: 'INR', durationMonths: 12, status: 'active', sortOrder: 3 },
  ];
  const customers = [
    { id: 'cust-asha', displayName: 'Asha Sharma', phone: '+919876543210', phoneVerified: true, email: 'asha@example.com', status: 'active', personType: 'member', joinedAt: now - 200 * day, designation: null, note: null, createdAt: now - 200 * day, lastLoginAt: now - 3600 },
    { id: 'cust-ravi', displayName: 'Ravi Patel', phone: '+919812345678', phoneVerified: true, email: null, status: 'active', personType: 'member', joinedAt: now - 2 * day, designation: null, note: null, createdAt: now - 2 * day, lastLoginAt: null },
    { id: 'cust-disabled', displayName: 'Disabled Member', phone: '+919800001111', phoneVerified: false, email: null, status: 'disabled', personType: 'member', joinedAt: now - 300 * day, designation: null, note: null, createdAt: now - 300 * day, lastLoginAt: null },
    { id: 'staff-asha', displayName: 'Asha Trainer', phone: '+919800002222', phoneVerified: false, email: null, status: 'active', personType: 'staff', joinedAt: now - 400 * day, designation: 'personal_trainer', note: 'Evening shift', createdAt: now - 400 * day, lastLoginAt: null },
  ];
  const memberships = {
    'cust-asha': [
      { id: 'mem-asha-live', membershipNumber: 'GF-2026-ASHA', customerId: 'cust-asha', planId: 'plan-pro', planName: '3 Months', pricePaise: 300000, currency: 'INR', durationMonths: 3, status: 'active', startsAt: now - 60 * day, endsAt: now + 7 * day, daysRemaining: 7, source: 'admin_manual', createdAt: now - 60 * day, payment: { totalPaise: 300000, paidPaise: 50000, pendingPaise: 250000 } },
      { id: 'mem-asha-old', membershipNumber: 'GF-2026-OLD', customerId: 'cust-asha', planId: 'plan-basic', planName: '1 Month', pricePaise: 120000, currency: 'INR', durationMonths: 1, status: 'expired', startsAt: now - 120 * day, endsAt: now - 90 * day, daysRemaining: 0, source: 'admin_manual', createdAt: now - 120 * day, payment: { totalPaise: 120000, paidPaise: 120000, pendingPaise: 0 } },
      { id: 'mem-asha-cancelled', membershipNumber: 'GF-CANCELLED', customerId: 'cust-asha', planId: 'plan-basic', planName: '1 Month', pricePaise: 120000, currency: 'INR', durationMonths: 1, status: 'cancelled', startsAt: now - 180 * day, endsAt: now - 150 * day, daysRemaining: 0, source: 'admin_manual', createdAt: now - 180 * day, payment: { totalPaise: 120000, paidPaise: 0, pendingPaise: 120000 } },
    ],
    'cust-ravi': [
      { id: 'mem-ravi-live', membershipNumber: 'GF-2026-RAVI', customerId: 'cust-ravi', planId: 'plan-basic', planName: '1 Month', pricePaise: 120000, currency: 'INR', durationMonths: 1, status: 'active', startsAt: now - 20 * day, endsAt: now + 3 * day, daysRemaining: 3, source: 'admin_manual', createdAt: now - 20 * day, payment: { totalPaise: 120000, paidPaise: 120000, pendingPaise: 0 } },
      { id: 'mem-ravi-next', membershipNumber: 'GF-RAVI-NEXT', customerId: 'cust-ravi', planId: 'plan-pro', planName: '3 Months', pricePaise: 300000, currency: 'INR', durationMonths: 3, status: 'scheduled', startsAt: now + 3 * day, endsAt: now + 93 * day, daysRemaining: 0, source: 'admin_manual', createdAt: now - day, payment: { totalPaise: 300000, paidPaise: 0, pendingPaise: 300000 } },
    ],
    'cust-disabled': [],
    'staff-asha': [],
  };
  const payments = [
    { id: 'pay-asha-1', membershipId: 'mem-asha-live', membershipNumber: 'GF-2026-ASHA', customerId: 'cust-asha', customerName: 'Asha Sharma', amountPaise: 50000, currency: 'INR', method: 'upi', note: 'Opening payment', paidAt: Math.floor((dayStart + now) / 2), status: 'recorded' },
    { id: 'pay-ravi-1', membershipId: 'mem-ravi-live', membershipNumber: 'GF-2026-RAVI', customerId: 'cust-ravi', customerName: 'Ravi Patel', amountPaise: 120000, currency: 'INR', method: 'cash', note: null, paidAt: now - 2 * day, status: 'recorded' },
  ];
  const notifications = [
    { id: 'n-asha', membershipId: 'mem-asha-live', customerId: 'cust-asha', state: 'pending', triggerDays: 7, createdAt: now - 120 },
  ];
  const auditEvents = options.auditEvents || [
    { id: 3, username: 'owner', action: 'admin_login', targetType: 'admin_session', targetId: 'session-123', result: 'success', metadata: { requestId: 'req-login' }, createdAt: now - 30 },
    { id: 2, username: 'owner', action: 'admin_created', targetType: 'admin_user', targetId: 'staff-2', result: 'success', metadata: { role: 'reception', recoveryCode: 'MUST_NOT_RENDER' }, createdAt: now - 60 },
    { id: 1, username: 'frontdesk', action: 'admin_login_password', targetType: 'admin_user', targetId: 'staff-1', result: 'failed', metadata: { requestId: 'req-fail', csrfToken: 'MUST_NOT_RENDER' }, createdAt: now - 90 },
  ];
  const createBodies = [];
  const editBodies = [];
  const renewBodies = [];
  const paymentBodies = [];
  const paymentAttempts = [];
  const adminCreateBodies = [];
  const photoUploads = [];
  let customerMode = options.customerMode || 'ok';
  let paymentMode = options.paymentMode || 'ok';
  let dashboardMode = options.dashboardMode || 'ok';
  let auditMode = options.auditMode || 'ok';
  const customerDelays = options.customerDelays || {};
  const customerQueries = [];
  const feeDelays = options.feeDelays || {};
  const feeQueries = [];
  const enrollmentStates = new Map();
  const enrollmentStartBodies = [];

  const findCustomer = (id) => customers.find((item) => item.id === id);
  const allMemberships = () => Object.values(memberships).flat();
  const findMembership = (id) => allMemberships().find((item) => item.id === id);
  const currentForList = (customerId) => {
    const rows = memberships[customerId] || [];
    return rows.find((item) => item.status === 'active') || rows.find((item) => item.status === 'scheduled') || rows.find((item) => item.status === 'expired') || rows.find((item) => item.status === 'cancelled') || null;
  };
  const customerListItem = (customer) => ({ ...customer, membership: customer.personType === 'staff' ? null : currentForList(customer.id) });
  const customerDetail = (customerId) => {
    const customer = findCustomer(customerId);
    const rows = memberships[customerId] || [];
    if (customer?.personType === 'staff') return { customer: { ...customer } };
    return {
      customer: { ...customer },
      membership: {
        current: rows.find((item) => item.status === 'active') || null,
        upcoming: rows.find((item) => item.status === 'scheduled') || null,
        history: rows.filter((item) => ['expired', 'cancelled'].includes(item.status)),
        all: rows,
      },
      payments: payments.filter((item) => item.customerId === customerId).sort((a, b) => b.paidAt - a.paidAt),
      notifications: notifications.filter((item) => item.customerId === customerId),
    };
  };
  const feeRows = (query = '', balance = '') => {
    const needle = query.toLowerCase();
    return allMemberships().filter((membership) => membership.status !== 'cancelled').map((membership) => {
      const customer = findCustomer(membership.customerId);
      return { customerId: customer?.id, customerName: customer?.displayName, phone: customer?.phone, membership };
    }).filter((item) => {
      const pending = Number(item.membership.payment?.pendingPaise || 0);
      const matchesSearch = !needle || `${item.customerName || ''} ${item.phone || ''} ${item.membership.membershipNumber || ''}`.toLowerCase().includes(needle);
      return matchesSearch && (!balance || (balance === 'pending' ? pending > 0 : pending === 0));
    }).sort((a, b) => Number(b.membership.payment?.pendingPaise || 0) - Number(a.membership.payment?.pendingPaise || 0));
  };
  const dashboardPayload = () => {
    const pending = feeRows('', 'pending');
    const active = allMemberships().filter((item) => item.status === 'active');
    const expiring = { expired: [], today: [], tomorrow: [], threeDays: [], sevenDays: [] };
    for (const membership of active) {
      if (membership.daysRemaining > 7) continue;
      const customer = findCustomer(membership.customerId);
      const row = { customerId: membership.customerId, customerName: customer?.displayName, phone: customer?.phone, membershipId: membership.id, membershipNumber: membership.membershipNumber, planName: membership.planName, endsAt: membership.endsAt, status: membership.status };
      if (membership.daysRemaining <= 1) expiring.tomorrow.push(row);
      else if (membership.daysRemaining <= 3) expiring.threeDays.push(row);
      else expiring.sevenDays.push(row);
    }
    for (const customer of customers.filter((item) => item.personType === 'member')) {
      const rows = memberships[customer.id] || [];
      if (rows.some((item) => ['active', 'scheduled'].includes(item.status))) continue;
      const membership = rows.filter((item) => item.status === 'expired').sort((a, b) => b.endsAt - a.endsAt)[0];
      if (!membership) continue;
      expiring.expired.push({ customerId: customer.id, customerName: customer.displayName, phone: customer.phone, membershipId: membership.id, membershipNumber: membership.membershipNumber, planName: membership.planName, endsAt: membership.endsAt, status: 'expired' });
    }
    const pendingFees = pending.map((item) => ({ customerId: item.customerId, customerName: item.customerName, membershipId: item.membership.id, membershipNumber: item.membership.membershipNumber, planName: item.membership.planName, endsAt: item.membership.endsAt, ...item.membership.payment }));
    return {
      stats: {
        totalCustomers: customers.filter((item) => item.personType === 'member').length,
        totalStaff: customers.filter((item) => item.personType === 'staff').length,
        activeMembers: active.length,
        expiringSoon: ['today', 'tomorrow', 'threeDays', 'sevenDays'].flatMap((key) => expiring[key]).length,
        expiredMembers: customers.filter((customer) => customer.personType === 'member' && (memberships[customer.id] || []).some((m) => m.status === 'expired') && !(memberships[customer.id] || []).some((m) => ['active', 'scheduled'].includes(m.status))).length,
        pendingFeesTotalPaise: pending.reduce((sum, item) => sum + Number(item.membership.payment?.pendingPaise || 0), 0),
        newCustomersThisMonth: customers.filter((customer) => customer.personType === 'member' && customer.joinedAt >= monthStart).length,
        paymentsReceivedTodayPaise: payments.filter((item) => item.paidAt >= dayStart && item.paidAt <= now).reduce((sum, item) => sum + item.amountPaise, 0),
        paymentsReceivedThisMonthPaise: payments.filter((item) => item.paidAt >= monthStart && item.paidAt <= now).reduce((sum, item) => sum + item.amountPaise, 0),
      },
      periods: { todayStart: dayStart, monthStart, now },
      expiring,
      pendingFees: pendingFees.slice(0, 12),
      recentPayments: [...payments].sort((a, b) => b.paidAt - a.paidAt).slice(0, 8),
      recentCustomers: [...customers].filter((item) => item.personType === 'member').sort((a, b) => b.createdAt - a.createdAt).slice(0, 8).map(customerListItem),
    };
  };
  const json = (route, status, body) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

  await page.route('**/api/admin/session', (route) => json(route, 200, { configured: true, bootstrapRequired: false, authenticated: authState.authenticated, admin: authState.authenticated ? admin : undefined }));
  await page.route('**/api/admin/login', (route) => {
    if (options.passwordOnly) { authState.authenticated = true; return json(route, 200, { authenticated: true, admin, secondFactorRequired: false }); }
    return json(route, 200, { challenge: true, secondFactorRequired: true });
  });
  await page.route('**/api/admin/verify', (route) => { authState.authenticated = true; return json(route, 200, { admin }); });
  await page.route('**/api/admin/logout', (route) => { authState.authenticated = false; return json(route, 200, {}); });
  await page.route(/\/api\/admin\/dashboard(?:\?.*)?$/, (route) => {
    if (dashboardMode === 'error') return json(route, 503, { error: 'temporary_failure' });
    if (dashboardMode === 'forbidden') return json(route, 403, { error: 'forbidden_internal_detail' });
    if (dashboardMode === 'unauthorized') return json(route, 401, { error: 'session_expired_internal_detail' });
    return json(route, 200, dashboardPayload());
  });

  await page.route(/\/api\/admin\/customers(?:\?.*)?$/, async (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON(); createBodies.push(body);
      if (customers.some((item) => item.phone === body.phone)) return json(route, 409, { error: 'admin_software_conflict' });
      if (!body.displayName || String(body.displayName).trim().length < 2 || !String(body.phone || '').startsWith('+')) return json(route, 422, { error: 'admin_software_validation', fields: { phone: 'Use an international mobile number such as +919876543210' } });
      const personType = body.personType || 'member';
      const id = `cust-new-${createBodies.length}`;
      const customer = { id, displayName: body.displayName, phone: body.phone, phoneVerified: false, email: null, status: body.status || 'active', personType, joinedAt: Number(body.joinedAt || body.startsAt || now), designation: body.designation || null, note: body.note || null, createdAt: now, lastLoginAt: null };
      if (personType === 'staff') {
        if (!body.designation || !body.joinedAt) return json(route, 422, { error: 'admin_software_validation', fields: { designation: 'Select a staff designation' } });
        customers.unshift(customer); memberships[id] = [];
        return json(route, 201, { customer, membership: null, payment: null, paymentSummary: null });
      }
      const plan = plans.find((item) => item.id === body.planId); if (!plan) return json(route, 404, { error: 'admin_software_not_found' });
      const paid = Number(body.amountPaidPaise || 0); if (paid > plan.pricePaise) return json(route, 409, { error: 'admin_software_conflict' });
      customers.unshift(customer);
      const startsAt = Number(body.startsAt || now); const membership = { id: `mem-new-${createBodies.length}`, membershipNumber: `GF-NEW-${createBodies.length}`, customerId: id, planId: plan.id, planName: plan.name, pricePaise: plan.pricePaise, currency: plan.currency, durationMonths: plan.durationMonths, status: 'active', startsAt, endsAt: startsAt + plan.durationMonths * 30 * day, daysRemaining: plan.durationMonths * 30, source: 'admin_manual', createdAt: now, payment: { totalPaise: plan.pricePaise, paidPaise: paid, pendingPaise: plan.pricePaise - paid } };
      memberships[id] = [membership]; let payment = null;
      if (paid > 0) { payment = { id: `pay-new-${createBodies.length}`, membershipId: membership.id, membershipNumber: membership.membershipNumber, customerId: id, customerName: customer.displayName, amountPaise: paid, currency: plan.currency, method: body.paymentMethod, note: body.note || null, paidAt: now, status: 'recorded' }; payments.unshift(payment); }
      return json(route, 201, { customer, membership, payment, paymentSummary: membership.payment });
    }
    const params = new URL(route.request().url()).searchParams; const q = (params.get('q') || '').toLowerCase(); customerQueries.push(q); const status = params.get('status') || ''; const personType = params.get('personType') || ''; const membershipStatus = params.get('membershipStatus') || ''; const planId = params.get('planId') || ''; const joinedFrom = Number(params.get('joinedFrom') || 0);
    const delay = Number(customerDelays[q] || 0); if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));
    if (customerMode === 'error') return json(route, 503, { error: 'temporary_failure' });
    let rows = customers.filter((customer) => customer.status !== 'deleted').filter((customer) => {
      const membershipNumbers = (memberships[customer.id] || []).map((item) => item.membershipNumber).join(' ');
      const searchable = `${customer.displayName} ${customer.phone || ''} ${customer.designation || ''} ${membershipNumbers}`.toLowerCase();
      return (!q || searchable.includes(q)) && (!status || customer.status === status) && (!personType || customer.personType === personType) && (!joinedFrom || customer.joinedAt >= joinedFrom);
    }).map(customerListItem);
    if (membershipStatus) rows = rows.filter((item) => (item.membership?.status || 'none') === membershipStatus);
    if (planId) rows = rows.filter((item) => item.membership?.planId === planId);
    const limit = Math.max(1, Math.min(Number(params.get('limit') || 200), 200));
    return json(route, 200, { customers: customerMode === 'empty' ? [] : rows.slice(0, limit) });
  });

  await page.route(/\/api\/admin\/deleted-members(?:\?.*)?$/, (route) => {
    const params = new URL(route.request().url()).searchParams;
    const q = (params.get('q') || '').toLowerCase();
    const rows = customers.filter((customer) => customer.status === 'deleted' && customer.personType === 'member').filter((customer) => {
      const membershipNumbers = (memberships[customer.id] || []).map((item) => item.membershipNumber).join(' ');
      return !q || `${customer.displayName} ${customer.phone || ''} ${membershipNumbers}`.toLowerCase().includes(q);
    }).map((customer) => ({ ...customer, deletedAt: customer.deletedAt || now, membership: currentForList(customer.id) }));
    return json(route, 200, { members: rows.slice(0, 200) });
  });

  await page.route(/\/api\/admin\/customers\/[^/]+\/delete$/, (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').slice(-2)[0]);
    const customer = findCustomer(customerId);
    if (!customer || customer.status === 'deleted') return json(route, 404, { error: 'admin_software_not_found' });
    if (customer.personType !== 'member') return json(route, 422, { error: 'admin_software_validation', fields: { member: 'Only member records can be deleted here' } });
    const body = route.request().postDataJSON();
    if (body.confirmCustomerId !== customerId) return json(route, 422, { error: 'admin_software_validation', fields: { confirmation: 'Delete confirmation does not match this member' } });
    customer.status = 'deleted'; customer.phoneVerified = false; customer.deletedAt = now;
    return json(route, 200, { customer: { ...customer }, f09Delete: { mapped: true, queued: true, deviceUserId: '777', commandId: 'delete-f09-1', state: 'pending' }, historyPreserved: true });
  });

  await page.route(/\/api\/admin\/customers\/[^/]+\/delete-f09$/, (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').slice(-2)[0]);
    const customer = findCustomer(customerId);
    if (!customer || customer.status !== 'deleted' || customer.personType !== 'member') return json(route, 404, { error: 'admin_software_not_found' });
    const body = route.request().postDataJSON();
    if (body.confirmCustomerId !== customerId) return json(route, 422, { error: 'admin_software_validation' });
    return json(route, 200, { f09Delete: { mapped: true, queued: true, deviceUserId: '777', commandId: 'delete-f09-cleanup', state: 'pending' } });
  });

  await page.route(/\/api\/admin\/customers\/[^/]+\/restore$/, (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').slice(-2)[0]);
    const customer = findCustomer(customerId);
    if (!customer || customer.status !== 'deleted' || customer.personType !== 'member') return json(route, 404, { error: 'admin_software_not_found' });
    const body = route.request().postDataJSON();
    if (body.confirmCustomerId !== customerId) return json(route, 422, { error: 'admin_software_validation', fields: { confirmation: 'Restore confirmation does not match this member' } });
    customer.status = 'disabled'; customer.phoneVerified = false; delete customer.deletedAt;
    return json(route, 200, { customer: { ...customer }, accessSync: { checked: 1, changed: 0, commandsQueued: 0 }, restoredStatus: 'disabled' });
  });

  await page.route(/\/api\/admin\/customers\/[^/]+\/renew$/, async (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').slice(-2)[0]);
    const body = route.request().postDataJSON(); renewBodies.push({ customerId, idempotencyKey: route.request().headers()['idempotency-key'], ...body });
    const plan = plans.find((item) => item.id === body.planId); if (!plan) return json(route, 404, { error: 'admin_software_not_found' });
    const paid = Number(body.amountPaidPaise || 0); if (paid > plan.pricePaise) return json(route, 409, { error: 'admin_software_conflict' });
    const current = (memberships[customerId] || []).find((item) => item.status === 'active'); const startsAt = Number(body.startsAt || current?.endsAt || now);
    const membership = { id: `renew-${renewBodies.length}`, membershipNumber: `GF-RENEW-${renewBodies.length}`, customerId, planId: plan.id, planName: plan.name, pricePaise: plan.pricePaise, currency: plan.currency, durationMonths: plan.durationMonths, status: current ? 'scheduled' : 'active', startsAt, endsAt: startsAt + plan.durationMonths * 30 * day, daysRemaining: current ? 0 : plan.durationMonths * 30, source: 'admin_manual', createdAt: now, payment: { totalPaise: plan.pricePaise, paidPaise: paid, pendingPaise: plan.pricePaise - paid } };
    memberships[customerId] = [membership, ...(memberships[customerId] || [])]; let payment = null;
    if (paid > 0) { const customer = findCustomer(customerId); payment = { id: `pay-renew-${renewBodies.length}`, membershipId: membership.id, membershipNumber: membership.membershipNumber, customerId, customerName: customer?.displayName, amountPaise: paid, currency: plan.currency, method: body.paymentMethod, note: body.note || null, paidAt: now, status: 'recorded' }; payments.unshift(payment); }
    return json(route, 201, { membership, payment, paymentSummary: membership.payment });
  });

  await page.route(/\/api\/admin\/customers\/[^/?]+(?:\?.*)?$/, async (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()); const customer = findCustomer(customerId); if (!customer) return json(route, 404, { error: 'admin_software_not_found' });
    if (route.request().method() === 'PATCH') {
      const body = route.request().postDataJSON(); editBodies.push({ customerId, ...body });
      if (body.phone && customers.some((item) => item.id !== customerId && item.phone === body.phone)) return json(route, 409, { error: 'admin_software_conflict' });
      Object.assign(customer, { ...(body.displayName !== undefined ? { displayName: body.displayName } : {}), ...(body.phone !== undefined ? { phone: body.phone, phoneVerified: false } : {}), ...(body.status !== undefined ? { status: body.status } : {}), ...(body.designation !== undefined ? { designation: body.designation } : {}), ...(body.joinedAt !== undefined ? { joinedAt: body.joinedAt } : {}), ...(body.note !== undefined ? { note: body.note } : {}) });
      return json(route, 200, { customer: { ...customer } });
    }
    return json(route, 200, customerDetail(customerId));
  });

  await page.route(/\/api\/admin\/customers\/[^/]+\/photo(?:\?.*)?$/, async (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').slice(-2)[0]);
    if (route.request().method() === 'POST') {
      const raw = route.request().postDataBuffer() || Buffer.alloc(0);
      photoUploads.push({ customerId, bytes: raw.length, contentType: route.request().headers()['content-type'] });
      return json(route, 200, { saved: true });
    }
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlYngAAAABJRU5ErkJggg==', 'base64');
    return route.fulfill({ status: 200, contentType: 'image/png', body: png });
  });

  await page.route(/\/api\/admin\/memberships\/[^/]+\/payments$/, async (route) => {
    const membershipId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').slice(-2)[0]); const membership = findMembership(membershipId); if (!membership) return json(route, 404, { error: 'admin_software_not_found' });
    const body = route.request().postDataJSON();
    const attempt = { membershipId, idempotencyKey: route.request().headers()['idempotency-key'], ...body }; paymentAttempts.push(attempt);
    if (paymentMode === 'error') return json(route, 503, { error: 'temporary_failure' });
    paymentBodies.push(attempt); await new Promise((resolve) => setTimeout(resolve, 120));
    const amount = Number(body.amountPaise || 0); if (amount <= 0) return json(route, 422, { error: 'admin_software_validation', fields: { amountPaidPaise: 'Amount must be greater than zero' } });
    if (amount > Number(membership.payment.pendingPaise || 0)) return json(route, 409, { error: 'admin_software_conflict' });
    membership.payment.paidPaise += amount; membership.payment.pendingPaise -= amount; const customer = findCustomer(membership.customerId);
    const payment = { id: `pay-ledger-${paymentBodies.length}`, membershipId, membershipNumber: membership.membershipNumber, customerId: membership.customerId, customerName: customer?.displayName, amountPaise: amount, currency: membership.currency, method: body.method, note: body.note || null, paidAt: Number(body.paidAt || now), status: 'recorded' }; payments.unshift(payment);
    return json(route, 201, { payment, summary: { ...membership.payment } });
  });

  await page.route(/\/api\/admin\/memberships(?:\?.*)?$/, (route) => {
    const params = new URL(route.request().url()).searchParams; const status = params.get('status') || ''; const planId = params.get('planId') || ''; const q = (params.get('q') || '').toLowerCase();
    const rows = allMemberships().filter((membership) => { const customer = findCustomer(membership.customerId); const searchable = `${customer?.displayName || ''} ${customer?.phone || ''} ${membership.membershipNumber || ''} ${membership.planName || ''}`.toLowerCase(); return (!status || membership.status === status) && (!planId || membership.planId === planId) && (!q || searchable.includes(q)); }).map((membership) => { const customer = findCustomer(membership.customerId); return { customer: { id: customer?.id, displayName: customer?.displayName, phone: customer?.phone }, membership }; });
    return json(route, 200, { memberships: rows });
  });

  await page.route(/\/api\/admin\/payments(?:\?.*)?$/, (route) => {
    const params = new URL(route.request().url()).searchParams; const customerId = params.get('customerId'); const membershipId = params.get('membershipId');
    const rows = payments.filter((item) => (!customerId || item.customerId === customerId) && (!membershipId || item.membershipId === membershipId)); return json(route, 200, { payments: rows });
  });
  await page.route(/\/api\/admin\/payment-activity(?:\?.*)?$/, (route) => {
    const params = new URL(route.request().url()).searchParams; const startAt = Number(params.get('startAt') || 0); const endAt = Number(params.get('endAt') || Number.MAX_SAFE_INTEGER);
    const rows = payments.filter((item) => item.paidAt >= startAt && item.paidAt <= endAt).map((item) => ({ ...item, source: 'manual', planName: findMembership(item.membershipId)?.planName || '--' }));
    return json(route, 200, { payments: rows });
  });
  await page.route(/\/api\/admin\/fees(?:\?.*)?$/, async (route) => {
    const params = new URL(route.request().url()).searchParams; const q = (params.get('q') || '').toLowerCase(); const balance = params.get('balance') || (params.get('pendingOnly') === '1' ? 'pending' : '');
    feeQueries.push({ q, balance });
    const delay = Number(feeDelays[q] || 0); if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));
    const rows = feeRows(q, balance);
    return json(route, 200, { pendingFeesTotalPaise: rows.reduce((sum, item) => sum + Number(item.membership.payment?.pendingPaise || 0), 0), rows });
  });

  await page.route('**/api/admin/membership/plans', (route) => json(route, 200, { plans }));
  await page.route('**/api/admin/membership/plans/*', (route) => json(route, 200, { plan: plans[0] }));
  await page.route('**/api/admin/notifications?limit=100', (route) => json(route, 200, { providerBlockers: { email: 'READY', sms: 'BLOCKED_EXTERNAL_CONFIG', whatsapp: 'BLOCKED_EXTERNAL_CONFIG' }, notifications: [] }));
  await page.route('**/api/admin/notifications/scan', (route) => json(route, 200, { scan: { created: 0, deduped: 0, suppressedRenewed: 0 }, providerBlockers: {} }));
  await page.route(/\/api\/admin\/attendance\/person\/[^/]+$/, (route) => {
    const customerId = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop());
    const customer = findCustomer(customerId);
    return json(route, 200, {
      attendance: {
        person: customer ? { id: customer.id, displayName: customer.displayName, personType: customer.personType, status: customer.status } : null,
        today: null,
        todayLabel: new Date(now * 1000).toISOString().slice(0, 10),
        thisMonth: 0,
        lastMonth: 0,
        last7Days: 0,
        last30Days: 0,
        lastVisit: null,
        recentVisits: [],
        mappings: [],
      },
    });
  });
  await page.route(/\/api\/admin\/attendance\/stats(?:\?.*)?$/, (route) => json(route, 200, { stats: { date: new Date(now * 1000).toISOString().slice(0, 10), presentToday: 0, members: 0, staff: 0, totalVisits: 0, devices: [] } }));
  await page.route(/\/api\/admin\/attendance(?:\?.*)?$/, (route) => json(route, 200, { visits: [], unmatched: [] }));
  await page.route(/\/api\/admin\/biometric\/enrollment\/[^/]+(?:\/(?:start|complete))?$/, (route) => {
    const parts = new URL(route.request().url()).pathname.split('/').filter(Boolean);
    const customerId = decodeURIComponent(parts[4]);
    const action = parts[5] || '';
    let item = enrollmentStates.get(customerId) || { phase: 'not_started', deviceId: 'device-f09', deviceStatus: 'online', deviceUserId: null, enrolledStatus: null, lastVerifiedAt: null, commandState: null, returnCode: null, enrollmentMode: null };
    if (route.request().method() === 'POST' && action === 'start') {
      const raw = route.request().postData();
      const body = raw ? route.request().postDataJSON() : {};
      const mode = body.mode || item.enrollmentMode || 'both';
      enrollmentStartBodies.push({ customerId, ...body });
      item = { ...item, phase: mode === 'face' ? 'enrolling_face' : 'enrolling_fingerprint', enrollmentMode: mode, deviceUserId: item.deviceUserId || String(900 + enrollmentStates.size + 1), enrolledStatus: 'not_registered', commandState: 'acked', returnCode: 0 };
      enrollmentStates.set(customerId, item);
    } else if (route.request().method() === 'POST' && action === 'complete') {
      item = { ...item, phase: 'complete', enrolledStatus: 'registered', commandState: 'acked', returnCode: 0 };
      enrollmentStates.set(customerId, item);
    }
    return json(route, 200, { enrollment: item });
  });
  await page.route('**/api/admin/biometric/devices', (route) => json(route, 200, { devices: [] }));
  await page.route('**/api/admin/biometric/mappings', (route) => json(route, 200, { mappings: [] }));
  await page.route('**/api/admin/admins', (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON(); adminCreateBodies.push(body);
      return json(route, 201, { admin: { id: `staff-${adminCreateBodies.length}`, username: body.username, role: body.role, status: 'active' }, totpSecret: 'TESTTOTPSECRET', otpauthUri: 'otpauth://totp/Gravity%20Fitness:test', recoveryCodes: ['ABCDEF123456'] });
    }
    return json(route, 200, { admins: [admin] });
  });
  await page.route(/\/api\/admin\/audit(?:\?.*)?$/, (route) => auditMode === 'error' ? json(route, 503, { error: 'temporary_failure' }) : json(route, 200, { audit: auditEvents }));

  return { admin, customers, memberships, plans, payments, createBodies, editBodies, renewBodies, paymentBodies, paymentAttempts, adminCreateBodies, photoUploads, customerQueries, feeQueries, auditEvents, enrollmentStartBodies, setCustomerMode(value) { customerMode = value; }, setPaymentMode(value) { paymentMode = value; }, setDashboardMode(value) { dashboardMode = value; }, setAuditMode(value) { auditMode = value; }, setEnrollmentPhase(customerId, phase, deviceUserId = '901', failedStep = null, enrollmentMode = 'both') { enrollmentStates.set(customerId, { phase, failedStep, enrollmentMode, deviceId: 'device-f09', deviceStatus: 'online', deviceUserId, enrolledStatus: ['complete','failed'].includes(phase) && failedStep === 'access' ? 'registered' : (phase === 'complete' ? 'registered' : 'not_registered'), lastVerifiedAt: ['biometric_verified','complete'].includes(phase) || failedStep === 'access' ? now : null, commandState: phase === 'failed' ? 'failed' : 'acked', returnCode: phase === 'failed' ? 1 : 0 }); }, expireSession() { authState.authenticated = false; dashboardMode = 'unauthorized'; } };
}


test('admin password-only login enters the operational gym dashboard', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page, { startUnauthenticated: true, passwordOnly: true });
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.goto('/admin');
  await expect(page.locator('#login')).toBeVisible();
  await page.locator('#username').fill('owner');
  await page.locator('#password').fill('correct-horse-battery-staple');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.locator('#factorForm')).toBeHidden();
  await expect(page.locator('#app')).toBeVisible();
  await expect(page.locator('#viewTitle')).toHaveText('Home');
  for (const label of ['Total Members', 'Staff', 'Active Members', 'Expiring Today', 'Expiring Soon', 'Expired Members', 'Pending Fees', 'New Members This Month', 'Payments Today', 'Payments This Month']) {
    await expect(page.locator('#stats')).toContainText(label);
  }
  await expect(page.locator('#dashboardExpiringBody')).toContainText('Asha Sharma');
  await expect(page.locator('#dashboardFeesState')).toContainText('Asha Sharma');
  await expect(page.locator('#recentPayments')).toContainText('Ravi Patel');
  await expect(page.locator('#recentCustomers')).toContainText('Ravi Patel');
  await expectNoOverflow(page);
  expect(runtimeProblems).toEqual([]);
});

test('manual follow-ups open a ready WhatsApp message for expiring and expired members', async ({ page, context }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const expired = { ...fixture.memberships['cust-ravi'][0], status: 'expired', endsAt: Math.floor(Date.now() / 1000) - 86400, daysRemaining: 0 };
  fixture.memberships['cust-ravi'] = [expired];
  await context.route('https://wa.me/**', (route) => route.fulfill({ status: 200, contentType: 'text/plain', body: 'ok' }));
  await page.goto('/admin');
  await page.locator('#notificationsNav').click();
  await expect(page.locator('#viewTitle')).toHaveText('Follow-ups');
  await expect(page.locator('#followupsList')).toContainText('Asha Sharma');
  await page.locator('#followupSearch').fill('Asha');
  await expect(page.locator('.followup-card')).toHaveCount(1);
  await expect(page.locator('#followupsList')).toContainText('Asha Sharma');
  await expect(page.locator('#followupsList')).not.toContainText('Ravi Patel');
  await page.locator('#followupSearch').fill('');
  const ravi = page.locator('.followup-card').filter({ hasText: 'Ravi Patel' });
  await expect(ravi).toContainText('Expired');
  const popupPromise = page.waitForEvent('popup');
  await ravi.getByRole('button', { name: 'Send WhatsApp' }).click();
  const popup = await popupPromise;
  await expect.poll(() => popup.url()).toContain('https://wa.me/919812345678?text=');
  const decoded = decodeURIComponent(popup.url());
  expect(decoded).toContain('Your 1 Month membership expired on');
  expect(decoded).toContain('Please reply here if you would like to continue your membership.');
  await popup.close();
  await page.locator('#followupFilter').selectOption('expired');
  await expect(page.locator('.followup-card')).toHaveCount(1);
  await expect(page.locator('#followupSummary')).toContainText('1 to contact');
  await expectNoOverflow(page);
  expect(runtimeProblems).toEqual([]);
});


test('people workspace supports member search filters detail history and status changes', async ({ page }) => {
  test.setTimeout(60_000);
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await page.locator('#memberSearch').fill('Asha');
  await expect(page.locator('#membersBody tr')).toHaveCount(1);
  await expect(page.locator('#membersBody')).toContainText('3 Months');
  await page.locator('#memberSearch').fill('');
  await page.locator('#customerMembershipFilter').selectOption('none');
  await expect(page.locator('#membersBody')).toContainText('Disabled Member');
  await page.locator('#customerMembershipFilter').selectOption('');
  await page.locator('#customerPlanFilter').selectOption('plan-pro');
  await expect(page.locator('#membersBody')).toContainText('Asha Sharma');
  await page.locator('#customerPlanFilter').selectOption('');
  await page.locator('#customerStatusFilter').selectOption('active');
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).first().click();
  const drawer = page.locator('#customerDrawer');
  await expect(drawer).toBeVisible();
  await expect(page.locator('#customerDrawerName')).toHaveText('Asha Sharma');
  await expect(drawer).toContainText('GF-2026-ASHA');
  await expect(drawer).toContainText('Payment history');
  await expect(drawer).toContainText('Opening payment');
  await expect(drawer).toContainText('7-day expiry reminder');
  await drawer.getByRole('button', { name: 'Edit Member' }).click();
  await page.locator('#editCustomerName').fill('Asha Sharma Updated');
  await page.locator('#submitEditCustomer').click();
  await expect(page.locator('#editCustomerDialog')).not.toBeVisible();
  await expect(page.locator('#customerDrawerName')).toHaveText('Asha Sharma Updated');
  const editsAfterName = fixture.editBodies.length;
  await page.setViewportSize({ width: 390, height: 844 });
  await drawer.getByRole('button', { name: 'Disable account' }).click();
  const accessDialog = page.locator('#customerAccessDialog');
  await expect(accessDialog).toBeVisible();
  await expect(accessDialog).toContainText('Disable Asha Sharma Updated?');
  await expect(accessDialog).toContainText('revokes active customer sessions');
  await expectNoOverflow(page);
  await accessDialog.getByRole('button', { name: 'Keep active' }).click();
  await expect(accessDialog).not.toBeVisible();
  await expect(drawer.getByRole('button', { name: 'Disable account' })).toBeFocused();
  expect(fixture.editBodies.length).toBe(editsAfterName);
  await drawer.getByRole('button', { name: 'Disable account' }).click();
  await accessDialog.getByRole('button', { name: 'Disable member' }).click();
  await expect(accessDialog).not.toBeVisible();
  await expect(page.locator('#customerDrawerMeta')).toContainText('inactive');
  await expect(drawer.getByRole('button', { name: 'Enable account' })).toBeFocused();
  await drawer.getByRole('button', { name: 'Enable account' }).click();
  await expect(drawer).toContainText('active');
  await drawer.getByRole('button', { name: 'Edit Member' }).click();
  const editDialog = page.locator('#editCustomerDialog');
  const editsBeforeMobile = fixture.editBodies.length;
  await page.locator('#editCustomerStatus').selectOption('disabled');
  await expect(page.locator('#editCustomerAccessWarning')).toBeVisible();
  await expect(page.locator('#editCustomerAccessImpact')).toContainText('blocks customer login');
  await page.locator('#editCustomerStatus').selectOption('active');
  await expect(page.locator('#editCustomerAccessWarning')).toBeHidden();
  await page.locator('#editCustomerMobile').fill('+919900001234');
  await expect(page.locator('#editCustomerAccessWarning')).toBeVisible();
  await expect(page.locator('#editCustomerAccessImpact')).toContainText('new mobile must be verified again');
  await page.locator('#submitEditCustomer').click();
  await expect(editDialog).toBeVisible();
  expect(fixture.editBodies.length).toBe(editsBeforeMobile);
  await page.locator('#editCustomerAccessAcknowledge').check();
  await page.locator('#submitEditCustomer').click();
  await expect(editDialog).not.toBeVisible();
  await expect(page.locator('#customerDrawerMeta')).toContainText('+919900001234');
  expect(fixture.editBodies.length).toBeGreaterThanOrEqual(4);
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems).toEqual([]);
});

test('owner Delete Member tool archives a member and can safely restore them inactive', async ({ page }) => {
  test.setTimeout(60_000);
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const now = Math.floor(Date.now() / 1000); const day = 86400;
  fixture.memberships['cust-ravi'] = [{
    ...fixture.memberships['cust-ravi'][0], status: 'expired', endsAt: now - day, daysRemaining: 0,
  }];

  await page.setViewportSize({ width: 1366, height: 900 });
  await page.goto('/admin');
  await page.locator('#advancedNav > summary').click();
  await expect(page.locator('#deleteMembersNav')).toBeVisible();
  await page.locator('#deleteMembersNav').click();
  await expect(page.locator('#viewTitle')).toHaveText('Delete Member');
  await expect(page.locator('#deleteMembersView')).toContainText('Safe deletion preserves history');
  await expect(page.locator('#deleteMemberFilter')).toHaveValue('expired');
  await expect(page.locator('#deleteMembersBody')).toContainText('Ravi Patel');
  await expect(page.locator('#deleteMembersBody')).not.toContainText('Asha Sharma');

  const raviRow = page.locator('#deleteMembersBody tr').filter({ hasText: 'Ravi Patel' });
  await raviRow.getByRole('button', { name: 'Delete member' }).click();
  const dialog = page.locator('#deleteMemberDialog');
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('Ravi Patel');
  await expect(dialog).toContainText('+919812345678');
  await expect(dialog).toContainText('1 Month');
  await page.locator('#deleteMemberAcknowledge').check();
  await page.locator('#confirmDeleteMember').click();
  await expect(dialog).toBeHidden();
  await expect(page.locator('#flash')).toContainText('F09 PIN 777 is queued for deletion from the machine');
  await expect(page.locator('#deleteMembersBody')).not.toContainText('Ravi Patel');
  expect(fixture.customers.find((item) => item.id === 'cust-ravi').status).toBe('deleted');
  expect(fixture.memberships['cust-ravi']).toHaveLength(1);

  await page.locator('#deletedMembersArchive > summary').click();
  await expect(page.locator('#deletedMembersBody')).toContainText('Ravi Patel');
  await expect(page.locator('#deletedMembersBody')).toContainText('1 Month');

  await page.evaluate(() => window.GravityAdminCore.openView('members'));
  await page.locator('#memberSearch').fill('Ravi');
  await expect(page.locator('#membersBody')).not.toContainText('Ravi Patel');

  await page.evaluate(() => window.GravityAdminCore.openView('deleteMembers'));
  if (!(await page.locator('#deletedMembersArchive').evaluate((node) => node.open))) {
    await page.locator('#deletedMembersArchive > summary').click();
  }
  const deletedRow = page.locator('#deletedMembersBody tr').filter({ hasText: 'Ravi Patel' });
  await deletedRow.getByRole('button', { name: 'Delete from F09' }).click();
  await expect(page.locator('#flash')).toContainText('F09 PIN 777 is queued for deletion from the machine');
  await deletedRow.getByRole('button', { name: 'Restore as inactive' }).click();
  await expect(page.locator('#flash')).toContainText('restored as inactive');
  await expect(page.locator('#deletedMembersBody')).not.toContainText('Ravi Patel');
  expect(fixture.customers.find((item) => item.id === 'cust-ravi').status).toBe('disabled');

  await page.evaluate(() => window.GravityAdminCore.openView('members'));
  await page.locator('#customerStatusFilter').selectOption('disabled');
  await page.locator('#memberSearch').fill('Ravi');
  await expect(page.locator('#membersBody')).toContainText('Ravi Patel');
  await expect(page.locator('#membersBody')).toContainText('inactive');
  await page.setViewportSize({ width: 390, height: 844 });
  await expectNoOverflow(page);
  expect(runtimeProblems).toEqual([]);
});

test('dashboard and People search find a member beyond the first 200 rows', async ({ page }) => {
  test.setTimeout(60_000);
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const now = Math.floor(Date.now() / 1000); const day = 86400;
  for (let index = 0; index < 220; index += 1) {
    const id = `scale-member-${String(index).padStart(3, '0')}`;
    fixture.customers.push({ id, displayName: `Scale Member ${String(index).padStart(3, '0')}`, phone: `+9196${String(index).padStart(8, '0')}`, phoneVerified: false, email: null, status: 'active', personType: 'member', joinedAt: now - day, designation: null, note: null, createdAt: now - day, lastLoginAt: null });
    fixture.memberships[id] = [];
  }
  const targetId = 'cust-over-200';
  fixture.customers.push({ id: targetId, displayName: 'Over Limit Target', phone: '+919799999998', phoneVerified: true, email: null, status: 'active', personType: 'member', joinedAt: now - day, designation: null, note: null, createdAt: now - day, lastLoginAt: null });

  fixture.memberships[targetId] = [{ id: 'mem-over-200', membershipNumber: 'GF-OVER-200', customerId: targetId, planId: 'plan-pro', planName: '3 Months', pricePaise: 300000, currency: 'INR', durationMonths: 3, status: 'active', startsAt: now - day, endsAt: now + 89 * day, daysRemaining: 89, source: 'admin_manual', createdAt: now - day, payment: { totalPaise: 300000, paidPaise: 0, pendingPaise: 300000 } }];

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await expect(page.locator('#peopleSearchStatus')).toContainText('first 200 members');
  await expect(page.locator('#membersBody')).not.toContainText('Over Limit Target');

  await page.locator('[data-view="dashboard"]').first().click();
  await page.locator('#dashboardMemberSearch').fill('GF-OVER-200');
  await expect(page.locator('.member-search-result')).toHaveCount(1);
  await expect(page.locator('.member-search-result')).toContainText('Over Limit Target');
  await expect(page.locator('#dashboardMemberSearchStatus')).toContainText('1 matching member found');
  await page.locator('.member-search-result').click();
  await expect(page.locator('#customerDrawer')).toBeVisible();
  await expect(page.locator('#customerDrawerName')).toHaveText('Over Limit Target');
  await expect(page.locator('#customerDrawerBody')).toContainText('GF-OVER-200');
  await page.locator('#customerDrawer').getByRole('button', { name: 'Close person profile' }).click();

  await page.locator('#membersNav').click();
  await page.locator('#memberSearch').fill('GF-OVER-200');
  await expect(page.locator('#membersBody tr')).toHaveCount(1);
  await expect(page.locator('#membersBody')).toContainText('Over Limit Target');
  await expect(page.locator('#peopleSearchStatus')).toContainText('1 matching member shown');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator('#customersMobileList')).toContainText('Over Limit Target');
  await expectNoOverflow(page);
  expect(runtimeProblems).toEqual([]);
});

test('add member supports compressed photo receipt sharing and rejects duplicate mobile', async ({ page, context }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await context.route('https://wa.me/**', (route) => route.fulfill({ status: 200, contentType: 'text/plain', body: 'ok' }));
  await page.addInitScript(() => {
    window.__receiptNativeShareCalls = 0;
    window.__receiptNativeSharePayload = null;
    Object.defineProperty(navigator, 'share', { value: async (payload) => {
      window.__receiptNativeShareCalls += 1;
      window.__receiptNativeSharePayload = {
        title: payload.title,
        text: payload.text,
        files: (payload.files || []).map((file) => ({ name: file.name, type: file.type, size: file.size })),
      };
    }, configurable: true });
    Object.defineProperty(navigator, 'canShare', { value: (payload) => Array.isArray(payload?.files) && payload.files.length === 1, configurable: true });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin');
  const trigger = page.locator('#headerAddCustomer');
  await trigger.click();
  const dialog = page.locator('#addCustomerDialog');
  await expect(dialog).toBeVisible();
  await expect(page.locator('#newCustomerName')).toBeFocused();
  await page.locator('#newCustomerName').fill('New Member');
  await page.locator('#newCustomerMobile').fill('9876500000');
  await page.locator('#newCustomerReceived').fill('300');
  await page.locator('#newCustomerPaymentMethod').selectOption('upi');
  await page.locator('#newCustomerNote').fill('Reception onboarding');
  await expect(page.locator('#takeNewCustomerPhoto')).toBeVisible();
  await expect(page.locator('#chooseNewCustomerPhoto')).toBeVisible();
  await expect(page.locator('#newCustomerPhotoCamera')).toHaveAttribute('capture', 'environment');
  await expect(page.locator('#newCustomerPhoto')).not.toHaveAttribute('capture');
  const photoBuffer = await page.screenshot({ type: 'png' });
  await page.locator('#newCustomerPhoto').setInputFiles({ name: 'member.png', mimeType: 'image/png', buffer: photoBuffer });
  await page.locator('#newCustomerStart').fill('2026-01-31');
  await expect(page.locator('#newCustomerExpiry')).toHaveText('28 Feb 2026');
  const historicalStart = new Date(Date.now() - 20 * 86400 * 1000).toISOString().slice(0, 10);
  await page.locator('#newCustomerStart').fill(historicalStart);
  await expect(page.locator('#newCustomerFee')).toHaveValue(/1,?200/);
  await expect(page.locator('#newCustomerPending')).toContainText(/900/);
  await expect(dialog).toContainText('Final membership dates and balances are calculated by the server.');
  for (let index = 0; index < 12; index += 1) {
    await page.keyboard.press('Tab');
    expect(await dialog.evaluate((node) => node.contains(document.activeElement))).toBe(true);
  }
  await page.locator('#submitNewCustomer').click();
  await expect(dialog).not.toBeVisible();
  await expect(page.locator('#customerDrawer')).toBeVisible();
  await expect(page.locator('#customerDrawerName')).toHaveText('New Member');
  await expect(page.locator('#customerDrawerBody')).toContainText(/900/);
  await expect.poll(() => fixture.photoUploads.length).toBe(1);
  expect(fixture.photoUploads[0].customerId).toBe('cust-new-1');
  expect(fixture.photoUploads[0].bytes).toBeGreaterThan(100);
  expect(fixture.photoUploads[0].contentType).toContain('image/jpeg');
  await expect(page.locator('#customerDrawer .customer-profile-photo')).toBeVisible();
  const receiptButton = page.locator('#customerDrawer').getByRole('button', { name: 'WhatsApp Receipt' });
  await expect(receiptButton).toBeVisible();
  await expect(receiptButton).toHaveAttribute('title', /receipt image as an attachment/);
  await receiptButton.click();
  await expect.poll(() => page.evaluate(() => window.__receiptNativeShareCalls)).toBe(1);
  const sharedReceipt = await page.evaluate(() => window.__receiptNativeSharePayload);
  expect(sharedReceipt.title).toBe('Gravity Fitness receipt');
  expect(sharedReceipt.text).toContain('Gravity Fitness receipt for New Member');
  expect(sharedReceipt.text).not.toContain('downloaded');
  expect(sharedReceipt.files).toHaveLength(1);
  expect(sharedReceipt.files[0].name).toBe('gravity-receipt-GF-NEW-1.jpg');
  expect(sharedReceipt.files[0].type).toBe('image/jpeg');
  expect(sharedReceipt.files[0].size).toBeGreaterThan(100);
  await expect(page.locator('#flash')).toContainText('Receipt image shared for New Member');

  await page.evaluate(() => Object.defineProperty(navigator, 'canShare', { value: () => false, configurable: true }));
  const downloadPromise = page.waitForEvent('download');
  const popupPromise = page.waitForEvent('popup');
  await receiptButton.click();
  const [download, popup] = await Promise.all([downloadPromise, popupPromise]);
  expect(download.suggestedFilename()).toMatch(/^gravity-receipt-GF-NEW-1\.jpg$/);
  await expect.poll(() => popup.url()).toContain('https://wa.me/919876500000?text=');
  expect(await page.evaluate(() => window.__receiptNativeShareCalls)).toBe(1);
  await expect(page.locator('#flash')).toContainText('cannot attach the receipt automatically');
  await popup.close();
  expect(fixture.createBodies[0].phone).toBe('+919876500000');
  expect(fixture.createBodies[0].amountPaidPaise).toBe(30000);
  expect(fixture.createBodies[0].startsAt).toBeLessThan(Math.floor(Date.now() / 1000) - 86400);
  await page.locator('#customerDrawer [aria-label="Close person profile"]').click();
  await trigger.click();
  await page.locator('#newCustomerName').fill('Duplicate Asha');
  await page.locator('#newCustomerMobile').fill('9876543210');
  await page.locator('#submitNewCustomer').click();
  await expect(page.locator('#addCustomerError')).toHaveText('A person with this mobile number already exists.');
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();
  expect(runtimeProblems.filter((problem) => !problem.includes('409 (Conflict)'))).toEqual([]);
});

test('same-day add member starts membership at local midnight', async ({ page }) => {
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#headerAddCustomer').click();
  await page.locator('#newCustomerName').fill('Same Day Member');
  await page.locator('#newCustomerMobile').fill('9876500011');
  const expectedMidnight = await page.evaluate(() => {
    const now = new Date();
    return Math.floor(new Date(now.getFullYear(), now.getMonth(), now.getDate(), 0, 0, 0, 0).getTime() / 1000);
  });
  await expect(page.locator('#newCustomerBiometricMode')).toHaveValue('fingerprint');
  await page.locator('#newCustomerFingerNo').selectOption('7');
  await page.locator('#submitNewCustomer').click();
  await expect.poll(() => fixture.createBodies.length).toBe(1);
  expect(fixture.createBodies[0].startsAt).toBe(expectedMidnight);
  await expect.poll(() => fixture.enrollmentStartBodies.length).toBe(1);
  expect(fixture.enrollmentStartBodies[0]).toMatchObject({ mode: 'fingerprint', fingerNo: 7 });
});

test('member F09 setup supports fingerprint-only and safe finish-with-fingerprint recovery', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  const row = page.locator('#membersBody tr').filter({ hasText: 'Asha Sharma' });
  await row.getByRole('button', { name: 'Open' }).click();
  const drawer = page.locator('#customerDrawer');
  await expect(drawer).toContainText('Fingerprint-only is recommended');
  await drawer.getByRole('button', { name: 'Start fingerprint F09 setup' }).click();
  await expect.poll(() => fixture.enrollmentStartBodies.length).toBe(1);
  expect(fixture.enrollmentStartBodies[0]).toMatchObject({ customerId: 'cust-asha', mode: 'fingerprint' });
  fixture.setEnrollmentPhase('cust-asha', 'enrolling_fingerprint', '901', null, 'fingerprint');
  await drawer.getByRole('button', { name: 'Refresh status' }).click();
  await expect(drawer).toContainText('follow the fingerprint enrollment prompt');
  fixture.setEnrollmentPhase('cust-asha', 'enabling_access', '901', null, 'fingerprint');
  await drawer.getByRole('button', { name: 'Refresh status' }).click();
  await expect(drawer).toContainText('Fingerprint is saved. Enabling entrance access');
  fixture.setEnrollmentPhase('cust-asha', 'complete', '901', null, 'fingerprint');
  await drawer.getByRole('button', { name: 'Refresh status' }).click();
  await expect(drawer).toContainText('Fingerprint only and door access are ready');

  fixture.setEnrollmentPhase('cust-asha', 'starting_face', '901', null, 'both');
  await page.evaluate(() => window.GravityCustomerAdmin.refreshSelected());
  await expect(drawer).toContainText('Fingerprint enrollment complete for PIN 901. Preparing face enrollment');
  const finishFingerprint = drawer.getByRole('button', { name: 'Finish with fingerprint only' });
  await expect(finishFingerprint).toBeVisible();
  await finishFingerprint.click();
  await expect.poll(() => fixture.enrollmentStartBodies.length).toBe(2);
  expect(fixture.enrollmentStartBodies[1]).toMatchObject({ customerId: 'cust-asha', mode: 'fingerprint' });
  expect(runtimeProblems).toEqual([]);
});

test('staff profile offers F09 fingerprint and face setup', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await page.locator('#personTypeFilter').selectOption('staff');
  const row = page.locator('#membersBody tr').filter({ hasText: 'Asha Trainer' });
  await row.getByRole('button', { name: 'Open' }).click();
  const drawer = page.locator('#customerDrawer');
  await expect(drawer).toContainText('Staff record');
  await expect(drawer).toContainText('F09 setup');
  await expect(drawer).toContainText('Staff door access stays on while the staff record is active');
  await drawer.getByRole('button', { name: 'Start fingerprint F09 setup' }).click();
  await expect.poll(() => fixture.enrollmentStartBodies.length).toBe(1);
  expect(fixture.enrollmentStartBodies[0]).toMatchObject({ customerId: 'staff-asha', mode: 'fingerprint' });
  fixture.setEnrollmentPhase('staff-asha', 'starting_face', '905', null, 'both');
  await drawer.getByRole('button', { name: 'Refresh status' }).click();
  await expect(drawer).toContainText('Fingerprint enrollment complete for PIN 905. Preparing face enrollment');
  expect(runtimeProblems).toEqual([]);
});

test('add member exposes fingerprint, face and both F09 choices', async ({ page }) => {
  await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#headerAddCustomer').click();
  const select = page.locator('#newCustomerBiometricMode');
  await expect(select).toHaveValue('fingerprint');
  await expect(select.locator('option')).toHaveCount(3);
  await expect(select.locator('option').nth(0)).toHaveText('Fingerprint only (recommended)');
  await expect(select.locator('option').nth(1)).toHaveText('Face only');
  await expect(select.locator('option').nth(2)).toHaveText('Fingerprint + face');
  const finger = page.locator('#newCustomerFingerNo');
  await expect(finger).toHaveValue('6');
  await expect(finger.locator('option')).toHaveCount(10);
  await expect(page.locator('#newCustomerFingerField')).toBeVisible();
  const cameraChooserPromise = page.waitForEvent('filechooser');
  await page.locator('#takeNewCustomerPhoto').click();
  const cameraChooser = await cameraChooserPromise;
  expect(await cameraChooser.element().getAttribute('id')).toBe('newCustomerPhotoCamera');
  const galleryChooserPromise = page.waitForEvent('filechooser');
  await page.locator('#chooseNewCustomerPhoto').click();
  const galleryChooser = await galleryChooserPromise;
  expect(await galleryChooser.element().getAttribute('id')).toBe('newCustomerPhoto');
  await select.selectOption('face');
  await expect(page.locator('#newCustomerFingerField')).toBeHidden();
  await select.selectOption('both');
  await expect(page.locator('#newCustomerFingerField')).toBeVisible();
});

test('staff records stay separate from memberships, fees, follow-ups and portal access', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await expect(page.locator('#membersBody')).not.toContainText('Asha Trainer');
  await page.locator('#personTypeFilter').selectOption('staff');
  await expect(page.locator('#membersBody')).toContainText('Asha Trainer');
  await expect(page.locator('#membersBody')).toContainText('Personal trainer');
  await expect(page.locator('[data-member-filter]').first()).toBeHidden();
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).click();
  const drawer = page.locator('#customerDrawer');
  await expect(drawer).toContainText('Staff record');
  await expect(drawer).toContainText('Portal access');
  await expect(drawer).toContainText('Not granted by this record');
  await expect(drawer.getByRole('button', { name: 'Record Payment' })).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: 'Renew Membership' })).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: 'Send WhatsApp' })).toHaveCount(0);
  await drawer.getByRole('button', { name: 'Edit Staff' }).click();
  await expect(page.locator('#editStaffFields')).toBeVisible();
  await page.locator('#editStaffDesignation').selectOption('manager');
  await page.locator('#editCustomerNote').fill('Promoted to manager');
  await page.locator('#submitEditCustomer').click();
  await expect(drawer).toContainText('Manager');
  await drawer.getByLabel('Close person profile').click();

  await page.locator('#headerAddCustomer').click();
  await page.locator('#newPersonType').selectOption('staff');
  await expect(page.locator('[data-person-fields="member"]')).toBeHidden();
  await expect(page.locator('[data-person-fields="staff"]')).toBeVisible();
  await expect(page.locator('#addPersonHint')).toContainText('does not grant portal login access');
  await page.locator('#newCustomerName').fill('New Receptionist');
  await page.locator('#newCustomerMobile').fill('9876500011');
  await page.locator('#newStaffDesignation').selectOption('receptionist');
  await page.locator('#newCustomerNote').fill('Morning shift');
  await page.locator('#submitNewCustomer').click();
  await expect(drawer).toContainText('New Receptionist');
  const body = fixture.createBodies.at(-1);
  expect(body.personType).toBe('staff');
  expect(body.designation).toBe('receptionist');
  expect(body).not.toHaveProperty('planId');
  expect(body).not.toHaveProperty('amountPaidPaise');
  await expect(page.locator('#adminsView')).toContainText('Portal login accounts are separate from operational staff records');
  expect(runtimeProblems).toEqual([]);
});

test('home stat cards open only records matching the selected metric', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#stats').getByRole('button', { name: /^Staff:/ }).click();
  await expect(page.locator('#personTypeFilter')).toHaveValue('staff');
  await expect(page.locator('#membersBody')).toContainText('Asha Trainer');
  await expect(page.locator('#membersBody')).not.toContainText('Asha Sharma');

  await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
  await page.locator('#stats').getByRole('button', { name: /^Active Members:/ }).click();
  await expect(page.locator('#personTypeFilter')).toHaveValue('member');
  await expect(page.locator('#customerStatusFilter')).toHaveValue('active');
  await expect(page.locator('#customerMembershipFilter')).toHaveValue('active');
  await expect(page.locator('#membersBody')).not.toContainText('Disabled Member');

  await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
  await page.locator('#stats').getByRole('button', { name: /^New Members This Month:/ }).click();
  await expect(page.locator('#peopleSearchStatus')).toContainText('joined this month');
  await expect(page.locator('#membersBody')).toContainText('Ravi Patel');
  await expect(page.locator('#membersBody')).not.toContainText('Asha Sharma');
  await page.locator('#membershipsNav').click();
  await page.locator('#membersNav').click();
  await expect(page.locator('#peopleSearchStatus')).not.toContainText('joined this month');
  await expect(page.locator('#membersBody')).toContainText('Asha Sharma');

  await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
  await page.locator('#stats').getByRole('button', { name: /^Expiring Soon:/ }).click();
  await expect(page.locator('#followupFilter')).toHaveValue('next7');
  await expect(page.locator('.followup-card')).toHaveCount(2);

  await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
  await page.locator('#stats').getByRole('button', { name: /^Pending Fees:/ }).click();
  await expect(page.locator('#feeBalanceFilter')).toHaveValue('pending');
  await expect(page.locator('#feesPanel')).toBeVisible();
  await expect(page.locator('#paymentActivityPanel')).toBeHidden();

  await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
  await page.locator('#stats').getByRole('button', { name: /^Payments Today:/ }).click();
  await expect(page.locator('#paymentActivityPanel')).toBeVisible();
  await expect(page.locator('#paymentActivityTitle')).toHaveText('Payments Today');
  await expect(page.locator('#paymentActivityBody')).toContainText('Asha Sharma');
  await expect(page.locator('#paymentActivityBody')).not.toContainText('Ravi Patel');

  await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
  await page.locator('#stats').getByRole('button', { name: /^Payments This Month:/ }).click();
  await expect(page.locator('#paymentActivityTitle')).toHaveText('Payments This Month');
  await expect(page.locator('#paymentActivityBody')).toContainText('Asha Sharma');
  await expect(page.locator('#paymentActivityBody')).toContainText('Ravi Patel');
  expect(runtimeProblems).toEqual([]);
});

test('renewal is server-backed with opening payment and preserved history', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).first().click();
  const drawer = page.locator('#customerDrawer');
  await drawer.getByRole('button', { name: 'Renew Membership' }).click();
  await page.locator('#renewPlan').selectOption('plan-basic');
  await page.locator('#renewReceived').fill('250');
  await page.locator('#renewPaymentMethod').selectOption('cash');
  await page.locator('#renewNote').fill('Renewal deposit');
  await expect(page.locator('#renewPendingPreview')).toContainText(/950/);
  await page.locator('#submitRenewMembership').click();
  await expect(page.locator('#renewMembershipDialog')).not.toBeVisible();
  await expect.poll(() => fixture.renewBodies.length).toBe(1);
  expect(fixture.renewBodies[0].amountPaidPaise).toBe(25000);
  expect(fixture.renewBodies[0].idempotencyKey).toMatch(/^admin-renew-/);
  await expect(drawer).toContainText('GF-RENEW-1');
  await expect(drawer).toContainText('GF-2026-ASHA');
  await expect(drawer).toContainText('Renewal deposit');
  expect(runtimeProblems).toEqual([]);
});

test('manual payments support partial multiple full payment and double-submit protection', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).first().click();
  const drawer = page.locator('#customerDrawer');
  await drawer.getByRole('button', { name: 'Record Payment' }).click();
  await expect(page.locator('#paymentPending')).toContainText(/2,500/);
  await page.locator('#paymentAmount').fill('400');
  await page.locator('#paymentMethod').selectOption('upi');
  const submit = page.locator('#submitPayment');
  await submit.click();
  await expect(submit).toBeDisabled();
  await expect.poll(() => fixture.paymentBodies.length).toBe(1);
  await expect(page.locator('#recordPaymentDialog')).not.toBeVisible();
  await expect(drawer).toContainText(/2,100/);
  await drawer.getByRole('button', { name: 'Record Payment' }).click();
  await expect(page.locator('#paymentPending')).toContainText(/2,100/);
  await page.locator('#paymentAmount').fill('2100');
  await page.locator('#submitPayment').click();
  await expect.poll(() => fixture.paymentBodies.length).toBe(2);
  await expect(page.locator('#recordPaymentDialog')).not.toBeVisible();
  await expect(drawer.getByRole('button', { name: 'Record Payment' })).toBeDisabled();
  await expect(drawer).toContainText('Payment history');
  await expect(drawer).toContainText('UPI');
  expect(runtimeProblems).toEqual([]);
});

test('payment validation handles overpayment and network failure without mutating balance', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).first().click();
  const drawer = page.locator('#customerDrawer');
  await drawer.getByRole('button', { name: 'Record Payment' }).click();
  await page.locator('#paymentAmount').fill('3000');
  expect(await page.locator('#paymentAmount').evaluate((node) => node.checkValidity())).toBe(false);
  await page.locator('#paymentAmount').fill('100');
  fixture.setPaymentMode('error');
  await page.locator('#submitPayment').click();
  await expect(page.locator('#paymentError')).toHaveText('The operation could not be completed. Please retry.');
  await expect(page.locator('#recordPaymentDialog')).toBeVisible();
  fixture.setPaymentMode('ok');
  await page.locator('#paymentAmount').fill('100');
  await page.locator('#submitPayment').click();
  await expect(page.locator('#recordPaymentDialog')).not.toBeVisible();
  await expect(drawer).toContainText(/2,400/);
  expect(fixture.paymentAttempts).toHaveLength(2);
  expect(fixture.paymentAttempts[0].idempotencyKey).toMatch(/^admin-payment-/);
  expect(fixture.paymentAttempts[1].idempotencyKey).toBe(fixture.paymentAttempts[0].idempotencyKey);
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)'))).toEqual([]);
});

test('fees workspace searches filters and records from the server ledger', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#feesNav').click();
  await expect(page.locator('#viewTitle')).toHaveText('Fees');
  await expect(page.locator('#feesPendingTotal')).toContainText(/5,500/);
  await expect(page.locator('#feesBody')).toContainText('Asha Sharma');
  await expect(page.locator('#feesBody')).toContainText('GF-RAVI-NEXT');
  await expect(page.locator('#feesBody')).not.toContainText('GF-2026-RAVI');
  await page.locator('#feeBalanceFilter').selectOption('all');
  await expect(page.locator('#feesBody')).toContainText('GF-2026-RAVI');
  await page.locator('#feeBalanceFilter').selectOption('paid');
  await expect(page.locator('#feesBody')).toContainText('GF-2026-RAVI');
  await expect(page.locator('#feesBody')).not.toContainText('GF-RAVI-NEXT');
  await page.locator('#feeBalanceFilter').selectOption('all');
  await page.locator('#feeSearch').fill('Asha');
  await expect(page.locator('#feesBody')).toContainText('Asha Sharma');
  await expect(page.locator('#feesBody')).not.toContainText('Ravi Patel');
  await page.locator('#feeSearch').fill('');
  await page.locator('#feeBalanceFilter').selectOption('pending');
  await page.locator('#feesBody tr').filter({ hasText: 'Asha Sharma' }).getByRole('button', { name: 'Record Payment' }).click();
  await expect(page.locator('#recordPaymentDialog')).toBeVisible();
  await expect(page.locator('#paymentCustomer')).toHaveText('Asha Sharma');
  expect(runtimeProblems).toEqual([]);
});


test('fees workspace ignores stale search responses when filters change', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page, { feeDelays: { asha: 450 } });
  await page.goto('/admin');
  await page.locator('#feesNav').click();
  await page.locator('#feeBalanceFilter').selectOption('all');
  await page.locator('#feeSearch').fill('Asha');
  await expect.poll(() => fixture.feeQueries.filter((item) => item.q === 'asha').length).toBeGreaterThan(0);
  await page.locator('#feeSearch').fill('');
  await page.locator('#feeBalanceFilter').selectOption('pending');
  await expect(page.locator('#feesBody')).toContainText('GF-RAVI-NEXT');
  await expect(page.locator('#feesBody')).not.toContainText('GF-2026-RAVI');
  await expect(page.locator('#feesBody tr').filter({ hasText: 'Asha Sharma' }).getByRole('button', { name: 'Record Payment' })).toHaveCount(1);
  await page.waitForTimeout(550);
  await expect(page.locator('#feesBody')).toContainText('GF-RAVI-NEXT');
  await expect(page.locator('#feesBody tr').filter({ hasText: 'Asha Sharma' }).getByRole('button', { name: 'Record Payment' })).toHaveCount(1);
  await expect(page.locator('#feesPanel')).toHaveAttribute('aria-busy', 'false');
  expect(runtimeProblems).toEqual([]);
});

test('memberships workspace filters active scheduled expiring expired cancelled and plan', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#membershipsNav').click();
  await expect(page.locator('#membershipsBody')).toContainText('GF-2026-ASHA');
  await page.locator('#membershipSearch').fill('Ravi');
  await expect(page.locator('#membershipsBody')).toContainText('Ravi Patel');
  await expect(page.locator('#membershipsBody')).not.toContainText('Asha Sharma');
  await page.locator('#membershipSearch').fill('');
  await page.locator('#membershipStatusFilter').selectOption('active');
  await expect(page.locator('#membershipsBody')).toContainText('GF-2026-RAVI');
  await page.locator('#membershipStatusFilter').selectOption('expired');
  await expect(page.locator('#membershipsBody')).toContainText('GF-2026-OLD');
  await page.locator('#membershipStatusFilter').selectOption('cancelled');
  await expect(page.locator('#membershipsBody')).toContainText('GF-CANCELLED');
  await page.locator('#membershipStatusFilter').selectOption('scheduled');
  await expect(page.locator('#membershipsBody')).toContainText('GF-RAVI-NEXT');
  await page.locator('#membershipStatusFilter').selectOption('expiring');
  await page.locator('#expiryDays').selectOption('3');
  await expect(page.locator('#membershipsBody')).toContainText('Ravi Patel');
  await expect(page.locator('#membershipsBody')).not.toContainText('Asha Sharma');
  await page.locator('#membershipStatusFilter').selectOption('');
  await page.locator('#membershipPlanFilter').selectOption('plan-pro');
  await expect(page.locator('#membershipsBody')).toContainText('3 Months');
  await expect(page.locator('.secondary-panel')).toContainText('Plan catalog');
  expect(runtimeProblems).toEqual([]);
});

test('membership filters ignore stale delayed responses', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const allMemberships = Object.values(fixture.memberships).flat();
  await page.route(/\/api\/admin\/memberships(?:\?.*)?$/, async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const status = params.get('status') || '';
    if (status === 'active') await new Promise((resolve) => setTimeout(resolve, 450));
    const rows = allMemberships.filter((membership) => !status || membership.status === status).map((membership) => {
      const customer = fixture.customers.find((item) => item.id === membership.customerId);
      return { customer: { id: customer?.id, displayName: customer?.displayName, phone: customer?.phone }, membership };
    });
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memberships: rows }) });
  });
  await page.goto('/admin');
  await page.locator('#membershipsNav').click();
  await page.locator('#membershipStatusFilter').selectOption('active');
  await expect(page.locator('#membershipsPanel')).toHaveAttribute('aria-busy', 'true');
  await page.locator('#membershipStatusFilter').selectOption('scheduled');
  await expect(page.locator('#membershipsBody')).toContainText('GF-RAVI-NEXT');
  await page.waitForTimeout(550);
  await expect(page.locator('#membershipsBody')).toContainText('GF-RAVI-NEXT');
  await expect(page.locator('#membershipsBody')).not.toContainText('GF-2026-ASHA');
  await expect(page.locator('#membershipsPanel')).toHaveAttribute('aria-busy', 'false');
  expect(runtimeProblems).toEqual([]);
});

test('admin software stays usable across desktop tablet mobile zoom keyboard and reduced motion', async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  const adminWidths = [320, 360, 375, 390, 430, 768, 1024, 1366, 1440, 1920];
  for (const width of adminWidths) {
    await page.setViewportSize({ width, height: width <= 430 ? 844 : 900 });
    await page.goto('/admin');
    await expect(page.locator('#app')).toBeVisible();
    await expectNoOverflow(page);
    if (width <= 900) {
      await expect(page.locator('#sidebarOpen')).toBeVisible();
      await page.locator('#sidebarOpen').click();
      await expect(page.locator('#appSidebar')).toBeInViewport();
      await page.keyboard.press('Escape');
      await expect(page.locator('#sidebarOpen')).toBeFocused();
    } else {
      await expect(page.locator('#appSidebar')).toBeVisible();
      await expect(page.locator('#sidebarOpen')).not.toBeVisible();
    }
    if ([390, 1366].includes(width)) await page.screenshot({ path: testInfo.outputPath(`admin-software-v1-${width}.png`), fullPage: true });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin');
  await page.evaluate(() => { document.documentElement.style.fontSize = '200%'; });
  await expectNoOverflow(page);
  await page.evaluate(() => { document.documentElement.style.fontSize = ''; });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await page.locator('#appSidebar').evaluate((node) => getComputedStyle(node).transitionDuration)).toBe('0s');
  await page.locator('#headerAddCustomer').focus();
  await page.keyboard.press('Enter');
  const dialog = page.locator('#addCustomerDialog');
  await expect(dialog).toBeVisible();
  for (let index = 0; index < 12; index += 1) {
    await page.keyboard.press('Tab');
    expect(await dialog.evaluate((node) => node.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(page.locator('#headerAddCustomer')).toBeFocused();
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems).toEqual([]);
});

test('mobile More tools navigation scrolls independently and keeps sign out clear', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  await page.setViewportSize({ width: 320, height: 500 });
  await page.goto('/admin');
  await page.locator('#sidebarOpen').click();
  await page.locator('#advancedNav summary').click();
  await expect(page.locator('#advancedNav summary')).toContainText('More tools');
  await expect(page.locator('#advancedNav summary')).toContainText('Settings & reports');
  const layout = await page.evaluate(() => {
    const nav = document.querySelector('.primary-nav').getBoundingClientRect();
    const footer = document.querySelector('.asidefoot').getBoundingClientRect();
    return { navBottom: nav.bottom, footerTop: footer.top, overflowY: getComputedStyle(document.querySelector('.primary-nav')).overflowY };
  });
  expect(layout.overflowY).toBe('auto');
  expect(layout.navBottom).toBeLessThanOrEqual(layout.footerTop);
  await page.locator('#auditNav').scrollIntoViewIfNeeded();
  await expect(page.locator('#auditNav')).toBeInViewport();
  await expect(page.locator('#logout')).toBeVisible();
  await expectNoOverflow(page);
  expect(runtimeProblems).toEqual([]);
});

test('admin people empty and API failure states are explicit and console-safe', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page, { customerMode: 'empty' });
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await expect(page.locator('#membersBody')).toContainText('No people match these filters.');
  fixture.setCustomerMode('error');
  await page.locator('#memberSearch').fill('failure');
  await expect(page.locator('#flash')).toBeVisible();
  await expect(page.locator('#flash')).toContainText('People directory is temporarily unavailable.');
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)'))).toEqual([]);
});


test('trainer sees coaching and read-only member operations without financial or notification UI', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const admin = {
    id: 'trainer-ui-test', username: 'trainer', role: 'trainer',
    permissions: ['dashboard.view', 'members.read', 'diet.manage', 'progress.manage'],
  };
  await mockAdminSoftware(page, { admin });
  await page.goto('/admin');
  await expect(page.locator('#membersNav')).toBeVisible();
  await expect(page.locator('#membershipsNav')).toBeVisible();
  await expect(page.locator('#coachingNav')).toHaveJSProperty('hidden', false);
  await page.locator('#advancedNav summary').click();
  await expect(page.locator('#coachingNav')).toBeVisible();
  await expect(page.locator('#feesNav')).toBeHidden();
  await expect(page.locator('#notificationsNav')).toBeHidden();
  await expect(page.locator('#readinessNav')).toBeHidden();
  await expect(page.locator('#headerAddCustomer')).toBeHidden();
  await expect(page.locator('#stats')).not.toContainText('Pending Fees');
  await expect(page.locator('#stats')).not.toContainText('Payments Today');
  await expect(page.locator('#dashboardFeesPanel')).toBeHidden();
  await expect(page.locator('#dashboardPaymentsPanel')).toBeHidden();
  await page.locator('#membersNav').click();
  await expect(page.locator('#membersBody')).not.toContainText('₹');
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).first().click();
  const drawer = page.locator('#customerDrawer');
  await expect(drawer).not.toContainText('Payment summary');
  await expect(drawer).not.toContainText('Payment history');
  await expect(drawer).not.toContainText('Notification history');
  await expect(drawer.getByRole('button', { name: 'Record Payment' })).toHaveCount(0);
  expect(runtimeProblems).toEqual([]);
});

test('reception gets customer membership fee and enquiry operations but not advanced owner controls', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const admin = {
    id: 'reception-ui-test', username: 'reception', role: 'reception',
    permissions: ['dashboard.view', 'members.read', 'members.manage', 'memberships.manage', 'payments.read', 'payments.record', 'enquiries.read', 'enquiries.manage'],
  };
  await mockAdminSoftware(page, { admin });
  await page.goto('/admin');
  await expect(page.locator('#membersNav')).toBeVisible();
  await expect(page.locator('#membershipsNav')).toBeVisible();
  await expect(page.locator('#feesNav')).toBeVisible();
  await expect(page.locator('#enquiriesNav')).toHaveJSProperty('hidden', false);
  await page.locator('#advancedNav summary').click();
  await expect(page.locator('#enquiriesNav')).toBeVisible();
  await expect(page.locator('#notificationsNav')).toBeHidden();
  await expect(page.locator('#coachingNav')).toBeHidden();
  await expect(page.locator('#readinessNav')).toBeHidden();
  await expect(page.locator('#adminsNav')).toBeHidden();
  await expect(page.locator('#headerAddCustomer')).toBeVisible();
  await page.locator('#membersNav').click();
  await expect(page.locator('#membersBody')).toContainText('3 Months');
  await page.locator('#membersBody').getByRole('button', { name: 'Open' }).first().click();
  const drawer = page.locator('#customerDrawer');
  await expect(drawer).toContainText('Payment summary');
  await expect(drawer).toContainText('Payment history');
  await expect(drawer.getByRole('button', { name: 'Record Payment' })).toBeVisible();
  expect(runtimeProblems).toEqual([]);
});

test('admin role sees notification coaching readiness and audit surfaces without owner-only team access', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const admin = {
    id: 'admin-ui-test', username: 'admin', role: 'admin',
    permissions: [
      'dashboard.view', 'members.read', 'members.manage', 'memberships.manage', 'membership_plans.manage',
      'payments.read', 'payments.record', 'notifications.manage', 'diet.manage', 'progress.manage',
      'content.manage', 'audit.read', 'system.readiness', 'enquiries.read', 'enquiries.manage',
    ],
  };
  await mockAdminSoftware(page, { admin });
  await page.goto('/admin');
  await expect(page.locator('#notificationsNav')).toBeVisible();
  await page.locator('#advancedNav summary').click();
  await expect(page.locator('#coachingNav')).toBeVisible();
  await expect(page.locator('#readinessNav')).toBeVisible();
  await expect(page.locator('#auditNav')).toBeVisible();
  await expect(page.locator('#adminsNav')).toBeHidden();
  await expect(page.locator('#advancedNav')).toBeVisible();
  await expect(page.locator('#dashboardFeesPanel')).toBeVisible();
  await expect(page.locator('#dashboardPaymentsPanel')).toBeVisible();
  expect(runtimeProblems).toEqual([]);
});

test('enquiries ignore stale searches and clear privileged data on 403', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  let mode = 'ok';
  let slowStarted = false;
  const enquiries = [
    { id: 'enq-asha', reference: 'GF-LEAD-1001', name: 'Asha Lead', phone: '+919876500001', email: null, type: 'trial_visit', status: 'new', createdAt: 1787990000 },
    { id: 'enq-newer', reference: 'GF-LEAD-1002', name: 'Newer Lead', phone: '+919876500002', email: null, type: 'membership', status: 'contacted', createdAt: 1787990100 },
    { id: 'enq-slow', reference: 'GF-LEAD-1003', name: 'Slow Lead', phone: '+919876500003', email: null, type: 'general', status: 'new', createdAt: 1787990200 },
  ];
  await page.route('**/api/admin/enquiries*', async (route) => {
    if (mode === 'forbidden') return route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ error: 'private_forbidden_detail' }) });
    const q = (new URL(route.request().url()).searchParams.get('q') || '').toLowerCase();
    if (q === 'slow') { slowStarted = true; await new Promise((resolve) => setTimeout(resolve, 450)); }
    const rows = enquiries.filter((item) => !q || `${item.reference} ${item.name} ${item.phone}`.toLowerCase().includes(q));
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ enquiries: rows }) });
  });
  await page.goto('/admin');
  await page.locator('#advancedNav summary').click();
  await page.locator('#enquiriesNav').click();
  await expect(page.locator('#enquiriesBody')).toContainText('Asha Lead');
  await page.locator('#enquirySearch').fill('slow');
  await expect.poll(() => slowStarted).toBe(true);
  await page.locator('#enquirySearch').fill('newer');
  await expect(page.locator('#enquiriesBody')).toContainText('Newer Lead');
  await page.waitForTimeout(550);
  await expect(page.locator('#enquiriesBody')).toContainText('Newer Lead');
  await expect(page.locator('#enquiriesBody')).not.toContainText('Slow Lead');
  mode = 'forbidden';
  await page.locator('#refreshEnquiries').click();
  await expect(page.locator('#enquiriesBody')).toContainText('Enquiry access denied.');
  await expect(page.locator('#enquiriesView')).not.toContainText('Newer Lead');
  await expect(page.locator('#enquirySearch')).toBeDisabled();
  await expect(page.locator('#refreshEnquiries')).toBeDisabled();
  await expect(page.locator('#enquiriesView')).not.toContainText('private_forbidden_detail');
  await page.setViewportSize({ width: 390, height: 844 });
  await expectNoOverflow(page);
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems.filter((problem) => !problem.includes('403 (Forbidden)'))).toEqual([]);
});

test('readiness exposes loading recovery and permission-safe failure states', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  await mockAdminSoftware(page);
  let mode = 'ok';
  const report = {
    productionReady: false,
    blockers: ['Provider configuration pending'],
    runtime: { productionMode: true, httpsBaseUrl: true, strongSecret: true },
    firebase: { clientConfigured: true, backendConfigured: true },
    razorpay: { checkoutConfigured: true, webhookConfigured: true },
    business: { identityConfigured: true, gstinConfigured: false, gstinFormatValid: false, taxInvoiceEnabled: false, taxInvoiceIdentityConfigured: false },
    notifications: { email: { status: 'ready' }, sms: { status: 'blocked_external_config' }, whatsapp: { status: 'blocked_external_config' } },
    analytics: { googleConfigured: false, metaConfigured: false, networkLoadingEnabled: false },
  };
  await page.route('**/api/admin/readiness', (route) => {
    if (mode === 'error') return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: 'private_readiness_failure' }) });
    if (mode === 'forbidden') return route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ error: 'private_readiness_forbidden' }) });
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ readiness: report }) });
  });
  await page.goto('/admin');
  await page.locator('#advancedNav summary').click();
  await page.locator('#readinessNav').click();
  await expect(page.locator('#readinessSummary')).toContainText('Production ready');
  await expect(page.locator('#readinessBody')).toContainText('Production mode');
  mode = 'error';
  await page.locator('#refreshReadiness').click();
  await expect(page.locator('#readinessBlockers')).toContainText('temporarily unavailable');
  await expect(page.locator('#readinessBody')).toContainText('temporarily unavailable');
  await expect(page.locator('#readinessView')).not.toContainText('private_readiness_failure');
  mode = 'ok';
  await page.locator('#refreshReadiness').click();
  await expect(page.locator('#readinessBody')).toContainText('Production mode');
  mode = 'forbidden';
  await page.locator('#refreshReadiness').click();
  await expect(page.locator('#readinessBlockers')).toContainText('no longer has access');
  await expect(page.locator('#readinessBody')).toContainText('Readiness access denied.');
  await expect(page.locator('#refreshReadiness')).toBeDisabled();
  await expect(page.locator('#readinessNav')).toBeHidden();
  await expect(page.locator('#readinessView')).not.toContainText('private_readiness_forbidden');
  await page.setViewportSize({ width: 390, height: 844 });
  await expectNoOverflow(page);
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)') && !problem.includes('403 (Forbidden)'))).toEqual([]);
});

test('customer loading state ignores stale search responses and keeps the newest query', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page, { customerDelays: { slow: 1200 } });
  await page.goto('/admin');
  await page.locator('#membersNav').click();
  await page.locator('#memberSearch').fill('slow');
  await expect.poll(() => fixture.customerQueries.includes('slow')).toBe(true);
  await expect(page.locator('#customersPanel')).toHaveAttribute('aria-busy', 'true');
  await page.locator('#memberSearch').fill('Asha');
  await expect.poll(() => fixture.customerQueries.includes('asha')).toBe(true);
  await expect(page.locator('#membersBody')).toContainText('Asha Sharma');
  await expect(page.locator('#membersBody tr')).toHaveCount(1);
  await page.waitForTimeout(500);
  await expect(page.locator('#membersBody')).toContainText('Asha Sharma');
  await expect(page.locator('#membersBody tr')).toHaveCount(1);
  await expect(page.locator('#customersPanel')).toHaveAttribute('aria-busy', 'false');
  expect(runtimeProblems).toEqual([]);
});

test('dashboard failure renders an inline retry state and recovers without navigation', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await expect(page.locator('#dashboardFeesState')).toContainText('Asha Sharma');
  await expect(page.locator('#recentPayments')).toContainText('Ravi Patel');
  fixture.setDashboardMode('error');
  await page.evaluate(() => window.GravityAdminDashboard.renderWorkspace());
  await expect(page.locator('#stats')).toContainText('Dashboard unavailable');
  await expect(page.locator('#dashboardExpiringBody')).toContainText('temporarily unavailable');
  await expect(page.locator('#dashboardFeesState')).toBeEmpty();
  await expect(page.locator('#recentPayments')).toBeEmpty();
  const retry = page.getByRole('button', { name: 'Retry dashboard' });
  await expect(retry).toBeVisible();
  fixture.setDashboardMode('ok');
  await retry.click();
  await expect(page.locator('#stats')).toContainText('Total Members');
  fixture.setDashboardMode('forbidden');
  await page.evaluate(() => window.GravityAdminDashboard.renderWorkspace());
  await expect(page.locator('#stats')).toContainText('Dashboard access denied');
  await expect(page.locator('#dashboardFeesState')).toBeEmpty();
  await expect(page.locator('#recentPayments')).toBeEmpty();
  await expect(page.getByRole('button', { name: 'Retry dashboard' })).toHaveCount(0);
  await expect(page.locator('#dashboardView')).not.toContainText('forbidden_internal_detail');
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)') && !problem.includes('403 (Forbidden)'))).toEqual([]);
});
test('expired admin session returns safely to login', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await expect(page.locator('#app')).toBeVisible();
  fixture.expireSession();
  await page.evaluate(() => window.GravityAdminDashboard.renderWorkspace());
  await expect(page.locator('#login')).toBeVisible();
  await expect(page.locator('#app')).toBeHidden();
  await expect(page.locator('#loginForm')).toBeVisible();
  await expect(page.locator('#authError')).not.toContainText('session_expired_internal_detail');
  expect(runtimeProblems.filter((problem) => !problem.includes('401 (Unauthorized)'))).toEqual([]);
});

test('owner Team access explains least-privilege staff roles before creation', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  await page.goto('/admin');
  await page.locator('#advancedNav summary').click();
  await page.locator('#adminsNav').click();
  await expect(page.locator('#adminsView')).toBeVisible();
  await expect(page.locator('#adminsView')).toContainText('Portal login accounts are separate from operational staff records');
  await expect(page.locator('#adminsBody')).toContainText('Owner');
  await page.locator('#newAdmin').click();
  await expect(page.locator('#newRole')).toHaveValue('reception');
  await expect(page.locator('#newRole option[value="owner"]')).toHaveCount(0);
  await expect(page.locator('#rolePreviewTitle')).toHaveText('Reception');
  await expect(page.locator('#rolePreviewAllows')).toContainText('Fees & manual payments');
  await expect(page.locator('#rolePreviewLimits')).toContainText('No coaching, follow-ups, audit, readiness or Team access');
  await page.locator('#newRole').selectOption('trainer');
  await expect(page.locator('#rolePreviewTitle')).toHaveText('Trainer');
  await expect(page.locator('#rolePreviewAllows')).toContainText('Coaching & progress');
  await expect(page.locator('#rolePreviewLimits')).toContainText('No customer edits, membership changes, fees/payments');
  await page.locator('#newRole').selectOption('admin');
  await expect(page.locator('#rolePreviewTitle')).toHaveText('Administrator');
  await expect(page.locator('#rolePreviewAllows')).toContainText('follow-ups & enquiries');
  await expect(page.locator('#rolePreviewLimits')).toContainText('Cannot manage owner-only Team access');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator('#rolePreview')).toBeVisible();
  await expectNoOverflow(page);
  await page.locator('#newRole').selectOption('reception');
  await page.locator('#newUsername').fill('frontdesk2');
  await page.locator('#newPassword').fill('Gravity!Desk456');
  await page.locator('#adminForm').getByRole('button', { name: 'Create account' }).click();
  await expect(page.locator('#adminSecret')).toContainText('TOTP secret: TESTTOTPSECRET');
  expect(fixture.adminCreateBodies.at(-1)).toMatchObject({ username: 'frontdesk2', role: 'reception' });
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems).toEqual([]);
});


test('audit trail filters readable events hides sensitive metadata and retries failures', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page, { auditMode: 'error' });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin');
  await page.locator('#sidebarOpen').click();
  await page.locator('#advancedNav summary').click();
  await page.locator('#auditNav').click();
  await expect(page.locator('#auditPanel')).toHaveAttribute('aria-busy', 'false');
  await expect(page.locator('#auditBody')).toContainText('Audit trail is temporarily unavailable.');
  await expect(page.locator('#auditSummary')).toHaveText('Audit events could not be loaded.');

  fixture.setAuditMode('ok');
  await page.getByRole('button', { name: 'Retry audit trail' }).click();
  await expect(page.locator('#auditBody tr')).toHaveCount(3);
  await expect(page.locator('#auditSummary')).toContainText('3 of 3 events shown');
  await expect(page.locator('#auditBody')).toContainText('Admin sign-in');
  await expect(page.locator('#auditBody')).toContainText('Password check');

  await page.locator('#auditSearch').fill('frontdesk');
  await expect(page.locator('#auditBody tr')).toHaveCount(1);
  await expect(page.locator('#auditSummary')).toContainText('1 of 3 events shown');
  await expect(page.locator('#auditBody')).toContainText('Failed');
  await page.locator('#auditSearch').fill('');
  await page.locator('#auditResultFilter').selectOption('failed');
  await expect(page.locator('#auditBody tr')).toHaveCount(1);
  await page.locator('#auditResultFilter').selectOption('');
  await page.locator('#auditActionFilter').selectOption('admin_login_password');
  await expect(page.locator('#auditBody tr')).toHaveCount(1);

  await page.getByRole('button', { name: 'View details' }).click();
  await expect(page.locator('#auditDetailDialog')).toBeVisible();
  await expect(page.locator('#auditDetailDialog')).toContainText('Password check');
  await expect(page.locator('#auditDetailDialog')).toContainText('req-fail');
  await expect(page.locator('#auditDetailDialog')).not.toContainText('MUST_NOT_RENDER');
  await expectNoOverflow(page);
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems.filter((problem) => !problem.includes('503 (Service Unavailable)'))).toEqual([]);
});


test('admin long content stays contained at 320px and low-height dialogs stay usable', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const longName = `Customer-${'X'.repeat(120)}`;
  const longPlan = `Plan-${'Y'.repeat(120)}`;
  fixture.customers[0].displayName = longName;
  fixture.admin.username = `owner-${'Z'.repeat(90)}`;
  fixture.memberships['cust-asha'][0].planName = longPlan;
  fixture.memberships['cust-asha'][0].payment.totalPaise = 999999999999;
  fixture.memberships['cust-asha'][0].payment.pendingPaise = 999999999999;
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/admin');
  await expect(page.locator('#stats')).toContainText('Pending Fees');
  await expectNoOverflow(page);
  await page.locator('#sidebarOpen').click();
  await page.locator('#membersNav').click();
  await expect(page.locator('#customersMobileList')).toContainText(longName);
  await expect(page.locator('#customersMobileList')).toContainText(longPlan);
  await expectNoOverflow(page);
  await page.evaluate(() => window.GravityAdminCore.openView('memberships'));
  await expect(page.locator('#membershipsBody')).toContainText(longPlan);
  const membershipTableRegion = page.locator('#membershipsView .tablewrap').first();
  await membershipTableRegion.focus();
  await expect(membershipTableRegion).toBeFocused();
  await expectNoOverflow(page);
  await page.evaluate(() => window.GravityAdminCore.openView('fees'));
  await expect(page.locator('#feesBody')).toContainText(longName);
  const feesTableRegion = page.locator('#feesView .tablewrap').first();
  await feesTableRegion.focus();
  await expect(feesTableRegion).toBeFocused();
  await expectNoOverflow(page);
  await page.evaluate(() => window.GravityAdminCore.openView('members'));
  await page.locator('#headerAddCustomer').click();
  const dialog = page.locator('#addCustomerDialog');
  await expect(dialog).toBeVisible();
  const bounds = await dialog.boundingBox();
  expect(bounds.y).toBeGreaterThanOrEqual(0);
  expect(bounds.y + bounds.height).toBeLessThanOrEqual(568);
  await expect(dialog.getByRole('button', { name: 'Save & Set Up F09', exact: true })).toBeVisible();
  await expectNoOverflow(page);
  expect(runtimeProblems).toEqual([]);
});
test('admin deterministic 0 1 50 200 row datasets stay bounded without duplicate DOM growth', async ({ page }) => {
  test.setTimeout(120_000);
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  let notificationRows = []; let enquiryRows = []; let staffRows = []; let coachingRows = [];
  const json = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
  await page.route('**/api/admin/notifications?limit=100', (route) => json(route, { providerBlockers: {}, notifications: notificationRows }));
  await page.route('**/api/admin/enquiries*', (route) => json(route, { enquiries: enquiryRows }));
  await page.route('**/api/admin/admins', (route) => json(route, { admins: staffRows }));
  await page.route('**/api/admin/customers?personType=member&membershipStatus=active&limit=100*', (route) => json(route, { customers: coachingRows }));
  await page.route(/\/api\/admin\/coaching\/members\/[^/]+$/, (route) => json(route, { coaching: { latestMeasurements: {}, goals: [], currentDiet: null } }));
  await page.route('**/api/admin/coaching/diets', (route) => json(route, { templates: [] }));
  await page.route('**/api/admin/readiness', (route) => json(route, { readiness: {
    productionReady: false, blockers: [`Provider pending ${'R'.repeat(120)}`],
    runtime: { productionMode: true, httpsBaseUrl: true, strongSecret: true },
    firebase: { clientConfigured: true, backendConfigured: true }, razorpay: { checkoutConfigured: true, webhookConfigured: true },
    business: { identityConfigured: true, gstinConfigured: false, gstinFormatValid: false, taxInvoiceEnabled: false, taxInvoiceIdentityConfigured: false },
    notifications: { email: { status: 'ready' }, sms: { status: 'blocked' }, whatsapp: { status: 'blocked' } },
    analytics: { googleConfigured: false, metaConfigured: false, networkLoadingEnabled: false },
  } }));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin');
  await expect.poll(() => page.evaluate(() => window.GravityAdminCore?.currentAdmin()?.id || '')).toBe('owner-ui-test');
  for (const size of [0, 1, 50, 200]) {
    fixture.customers.splice(0); fixture.payments.splice(0); fixture.auditEvents.splice(0);
    for (const key of Object.keys(fixture.memberships)) delete fixture.memberships[key];
    notificationRows = []; enquiryRows = []; staffRows = []; coachingRows = [];
    for (let index = 0; index < size; index += 1) {
      const id = `stress-customer-${index}`; const membershipId = `stress-membership-${index}`;
      const displayName = `Stress Customer ${String(index).padStart(3, '0')}`;
      fixture.customers.push({ id, displayName, phone: `+9197${String(index).padStart(8, '0')}`, phoneVerified: true, email: null, status: 'active', personType: 'member', joinedAt: 1787990000 - index, designation: null, note: null, createdAt: 1787990000 - index, lastLoginAt: null });
      fixture.memberships[id] = [{ id: membershipId, membershipNumber: `GF-STRESS-${index}`, customerId: id, planId: 'plan-pro', planName: '3 Months', pricePaise: 999999900, currency: 'INR', durationMonths: 3, status: 'active', startsAt: 1787000000, endsAt: 1789000000, daysRemaining: index % 8, source: 'admin_manual', createdAt: 1787000000, payment: { totalPaise: 999999900, paidPaise: 10000, pendingPaise: 999989900 } }];
      fixture.payments.push({ id: `stress-payment-${index}`, membershipId, membershipNumber: `GF-STRESS-${index}`, customerId: id, customerName: displayName, amountPaise: 10000, currency: 'INR', method: 'upi', note: null, paidAt: 1787990000 - index, status: 'recorded' });
      fixture.auditEvents.push({ id: index + 1, username: `staff-${index}`, action: 'admin_login', targetType: 'admin_session', targetId: `session-${index}`, result: 'success', metadata: { requestId: `req-${index}` }, createdAt: 1787990000 - index });
      notificationRows.push({ id: `stress-notification-${index}`, eventType: 'membership_expiry', customerId: id, membershipId, triggerDays: 7, state: 'pending', customer: { displayName }, payload: { planName: '3 Months', membershipNumber: `GF-STRESS-${index}`, endsAt: 1789000000 }, deliveries: [] });
      enquiryRows.push({ id: `stress-enquiry-${index}`, reference: `GF-LEAD-${index}`, name: displayName, phone: `+9197${String(index).padStart(8, '0')}`, email: null, type: 'membership', status: 'new', createdAt: 1787990000 - index });
      staffRows.push({ id: `stress-staff-${index}`, username: `staff-${index}`, role: ['reception', 'trainer', 'admin'][index % 3], status: 'active' });
      coachingRows.push({ id, displayName, phone: `+9197${String(index).padStart(8, '0')}` });
    }
    await page.evaluate(() => window.GravityAdminCore.openView('dashboard'));
    await expect(page.locator('#stats')).toContainText(`Total Members${size}`);
    await expect(page.locator('#dashboardFeesState .activity-row')).toHaveCount(Math.min(size, 6));
    await expect(page.locator('#recentCustomers .activity-row')).toHaveCount(Math.min(size, 8));
    await page.evaluate(() => window.GravityAdminCore.openView('members'));
    await expect(page.locator('#membersBody tr')).toHaveCount(size || 1);
    await expect(page.locator('#customersMobileList .mobile-record')).toHaveCount(size);
    await page.evaluate(() => window.GravityCustomerAdmin.renderWorkspace());
    await expect(page.locator('#membersBody tr')).toHaveCount(size || 1);
    await expect(page.locator('#customersMobileList .mobile-record')).toHaveCount(size);
    await page.evaluate(() => window.GravityAdminCore.openView('memberships'));
    await expect(page.locator('#membershipsBody tr')).toHaveCount(size || 1);
    await page.evaluate(() => window.GravityAdminCore.openView('fees'));
    await expect(page.locator('#feesBody tr')).toHaveCount(size || 1);
    await page.evaluate(() => window.GravityAdminCore.openView('notifications'));
    await page.evaluate(async () => {
      document.querySelector('#automaticMessagingPanel').open = true;
      await window.GravityNotificationAdmin.renderWorkspace();
    });
    await expect(page.locator('.notification-admin-card')).toHaveCount(size);
    await page.evaluate(() => window.GravityAdminCore.openView('enquiries'));
    await expect(page.locator('#enquiriesBody tr')).toHaveCount(size || 1);
    await page.evaluate(() => window.GravityAdminCore.openView('admins'));
    await expect(page.locator('#adminsBody tr')).toHaveCount(size || 1);
    await page.evaluate(() => window.GravityAdminCore.openView('coaching'));
    await expect(page.locator('#coachingMember option')).toHaveCount(size);
    await page.evaluate(() => window.GravityAdminCore.openView('audit'));
    await page.evaluate(() => window.GravityAuditAdmin.refresh());
    await expect(page.locator('#auditBody tr')).toHaveCount(size || 1);
    await page.evaluate(() => window.GravityAdminCore.openView('readiness'));
    await expect(page.locator('#readinessBody tr')).not.toHaveCount(0);
    await expectNoOverflow(page);
  }
  expect(runtimeProblems).toEqual([]);
});


test('admin advanced workspaces contain long content on low-height mobile and 200 percent text', async ({ page }) => {
  test.setTimeout(90_000);
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const longWord = `LONG-${'Q'.repeat(180)}`;
  fixture.customers[0].displayName = longWord;
  fixture.memberships['cust-asha'][0].planName = longWord;
  fixture.memberships['cust-asha'][0].payment.totalPaise = 999999999999;
  fixture.memberships['cust-asha'][0].payment.pendingPaise = 999999999999;
  fixture.auditEvents.splice(0, fixture.auditEvents.length, { id: 1, username: longWord, action: 'admin_login', targetType: 'admin_session', targetId: longWord, result: 'success', metadata: { requestId: longWord, context: { nestedValue: longWord } }, createdAt: 1787990000 });
  const longEnquiry = { id: 'long-enquiry', reference: 'GF-LONG-1', name: longWord, phone: '+919876543210', email: null, type: 'general', status: 'new', createdAt: 1787990000, planName: longWord, preferredDate: '2026-09-01', preferredTime: 'morning', retentionExpiresAt: 1790000000, message: longWord, notes: [{ note: longWord, username: longWord, createdAt: 1787990000 }] };
  const json = (route, body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  await page.route('**/api/admin/notifications?limit=100', (route) => json(route, { providerBlockers: { email: longWord, sms: longWord, whatsapp: longWord }, notifications: [{ id: 'long-notification', eventType: 'membership_expiry', customerId: 'c1', membershipId: 'm1', triggerDays: 7, state: 'pending', customer: { displayName: longWord }, payload: { planName: longWord, membershipNumber: longWord, endsAt: 1789000000 }, deliveries: [] }] }));
  await page.route('**/api/admin/enquiries*', (route) => json(route, { enquiries: [longEnquiry] }));
  await page.route('**/api/admin/enquiries/long-enquiry', (route) => json(route, { enquiry: longEnquiry }));
  await page.route('**/api/admin/admins', (route) => json(route, { admins: [{ id: 'long-staff', username: longWord, role: 'admin', status: 'active' }] }));
  await page.route('**/api/admin/customers?personType=member&membershipStatus=active&limit=100*', (route) => json(route, { customers: [{ id: 'long-member', displayName: longWord, phone: '+919876543210', personType: 'member', status: 'active' }] }));
  await page.route(/\/api\/admin\/coaching\/members\/[^/]+$/, (route) => json(route, { coaching: { latestMeasurements: { long: { metricKey: longWord, value: 123, unit: longWord } }, goals: [{ metricKey: longWord, targetValue: 456, unit: longWord, status: 'active' }], currentDiet: { plan: { title: longWord, version: 99 } } } }));
  await page.route('**/api/admin/coaching/diets', (route) => json(route, { templates: [] }));
  await page.route('**/api/admin/readiness', (route) => json(route, { readiness: {
    productionReady: false, blockers: [longWord], runtime: { productionMode: true, httpsBaseUrl: true, strongSecret: true },
    firebase: { clientConfigured: true, backendConfigured: true }, razorpay: { checkoutConfigured: true, webhookConfigured: true },
    business: { identityConfigured: true, gstinConfigured: false, gstinFormatValid: false, taxInvoiceEnabled: false, taxInvoiceIdentityConfigured: false },
    notifications: { email: { status: 'ready' }, sms: { status: 'blocked' }, whatsapp: { status: 'blocked' } },
    analytics: { googleConfigured: false, metaConfigured: false, networkLoadingEnabled: false },
  } }));
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/admin');
  await expect.poll(() => page.evaluate(() => window.GravityAdminCore?.currentAdmin()?.id || '')).toBe('owner-ui-test');
  for (const view of ['notifications', 'admins', 'coaching', 'audit', 'readiness']) {
    await page.evaluate((target) => window.GravityAdminCore.openView(target), view);
    if (view === 'audit') await page.evaluate(() => window.GravityAuditAdmin.refresh());
    await expectNoOverflow(page);
  }
  await page.evaluate(() => window.GravityAdminCore.openView('enquiries'));
  await page.locator('#enquiriesBody .lead-link').click();
  await expect(page.locator('#enquiryDetail')).toBeVisible();
  await expect(page.locator('#enquiryMessage')).toContainText(longWord.slice(0, 20));
  await expectNoOverflow(page);
  await page.evaluate(() => window.GravityAdminCore.openView('audit'));
  await page.getByRole('button', { name: 'View details' }).click();
  const auditDialog = page.locator('#auditDetailDialog');
  await expect(auditDialog).toBeVisible();
  await expectNoOverflow(page);
  const auditBounds = await auditDialog.boundingBox();
  expect(auditBounds.y).toBeGreaterThanOrEqual(0);
  expect(auditBounds.y + auditBounds.height).toBeLessThanOrEqual(568);
  await auditDialog.getByRole('button', { name: 'Close', exact: true }).click();
  await page.setViewportSize({ width: 390, height: 667 });
  await page.evaluate(() => { document.documentElement.style.fontSize = '200%'; });
  for (const view of ['dashboard', 'members', 'memberships', 'fees', 'notifications', 'enquiries', 'readiness', 'admins', 'coaching', 'audit']) {
    await page.evaluate((target) => window.GravityAdminCore.openView(target), view);
    if (view === 'audit') await page.evaluate(() => window.GravityAuditAdmin.refresh());
    await expectNoOverflow(page);
  }
  await page.evaluate(() => { document.documentElement.style.fontSize = ''; });
  await expectNoSeriousA11yFailures(page);
  expect(runtimeProblems).toEqual([]);
});


test('admin coaching creates versions and assigns them after async form submission', async ({ page }) => {
  const runtimeProblems = watchRuntime(page);
  const fixture = await mockAdminSoftware(page);
  const json = (route, body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
  let templates = []; let versions = []; let assigned = null;
  await page.route('**/api/admin/customers?personType=member&membershipStatus=active&limit=100*', (route) => { const q = (new URL(route.request().url()).searchParams.get('q') || '').toLowerCase(); const rows = fixture.customers.filter((item) => item.status === 'active' && item.personType === 'member' && (!q || `${item.displayName} ${item.phone || ''}`.toLowerCase().includes(q))).map((item) => ({ id: item.id, displayName: item.displayName, phone: item.phone, personType: 'member', status: 'active' })); return json(route, { customers: rows }); });
  await page.route('**/api/admin/coaching/diets', (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      templates = [{ id: 'diet-template-1', code: body.code, name: body.name, description: body.description, status: 'inactive', latestVersion: 0 }];
      return json(route, { template: templates[0] }, 201);
    }
    return json(route, { templates });
  });
  await page.route(/\/api\/admin\/coaching\/diets\/[^/]+\/versions$/, (route) => {
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON();
      versions = [{ id: 'diet-version-1', version: 1, title: body.title, content: body.content }];
      templates[0].latestVersion = 1;
      return json(route, { version: versions[0] }, 201);
    }
    return json(route, { versions });
  });
  await page.route(/\/api\/admin\/coaching\/diets\/[^/]+$/, (route) => {
    if (route.request().method() === 'PATCH') {
      templates[0].status = 'active';
      return json(route, { template: templates[0] });
    }
    return json(route, { template: templates[0] });
  });
  await page.route(/\/api\/admin\/coaching\/members\/[^/]+\/diet$/, (route) => {
    assigned = versions[0] || null;
    return json(route, { assignment: { versionId: assigned?.id } }, 201);
  });
  await page.route(/\/api\/admin\/coaching\/members\/[^/]+$/, (route) =>
    json(route, { coaching: { latestMeasurements: {}, goals: [], currentDiet: assigned ? { plan: { title: assigned.title, version: assigned.version } } : null } })
  );

  await page.goto('/admin');
  await expect.poll(() => page.evaluate(() => window.GravityAdminCore?.currentAdmin()?.id || '')).toBe('owner-ui-test');
  await page.evaluate(() => window.GravityAdminCore.openView('coaching'));
  await page.locator('#coachingMemberSearch').fill('Ravi');
  await expect(page.locator('#coachingMember')).toHaveValue('cust-ravi');
  await expect(page.locator('#coachingMember option')).toHaveCount(1);
  await page.locator('#coachingMemberSearch').fill('');
  await page.locator('#dietCode').fill('balanced-operator');
  await page.locator('#dietName').fill('Balanced Operator');
  await page.locator('#dietDescription').fill('General fitness plan');
  await page.locator('#dietTemplateForm').getByRole('button', { name: 'Create template' }).click();
  await expect(page.locator('#flash')).toContainText('inactive draft');
  await expect(page.locator('#dietCode')).toHaveValue('');
  await expect(page.locator('#dietName')).toHaveValue('');
  await page.locator('#dietVersionTitle').fill('Balanced v1');
  await page.locator('#dietBreakfast').fill('Poha, curd');
  await page.locator('#dietLunch').fill('Dal, rice');
  await page.locator('#dietDinner').fill('Roti, paneer');
  await page.locator('#dietNotes').fill('Hydration and consistency');
  await page.locator('#dietVersionForm').getByRole('button', { name: 'Create immutable version' }).click();
  await expect(page.locator('#flash')).toContainText('Immutable nutrition-plan version created.');
  await expect(page.locator('#dietVersionTitle')).toHaveValue('');
  await expect(page.locator('#dietTemplateStatus')).toContainText('latest version 1');
  await page.locator('#activateDietTemplate').click();
  await expect(page.locator('#dietTemplateStatus')).toContainText('ACTIVE');
  await page.locator('#assignDietVersion').click();
  await expect(page.locator('#coachingMemberSummary')).toContainText('Balanced v1 v1');
  expect(templates[0].status).toBe('active');
  expect(versions).toHaveLength(1);
  expect(assigned?.id).toBe('diet-version-1');
  expect(runtimeProblems).toEqual([]);
});
