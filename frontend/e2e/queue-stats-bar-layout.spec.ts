import { readdirSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { stubWebSocket } from './mockWebSocket';

const printers = [
  { id: 1, name: 'P1S - 2', serial_number: 'S1', ip_address: '10.0.0.1', access_code: 'x', model: 'P1S', is_active: true },
];

async function mockApi(page: Page, { held = false, readOnly = false } = {}) {
  await page.route('**/api/v1/**', async (route) => {
    const { pathname } = new URL(route.request().url());
    let json: unknown = [];
    if (readOnly && pathname.endsWith('/auth/me')) {
      return route.fulfill({ json: { id: 2, username: 'viewer', role: 'user', is_active: true, is_admin: false, groups: [], permissions: ['queue:read'] } });
    }
    if (pathname.endsWith('/auth/status')) json = { auth_enabled: readOnly, requires_setup: false };
    else if (pathname.endsWith('/settings/')) json = { currency: 'USD', time_format: 'system', date_format: 'system' };
    else if (pathname.endsWith('/queue/hold')) json = { held };
    else if (pathname.endsWith('/updates/check')) json = { update_available: false };
    else if (/\/printers\/?$/.test(pathname)) json = printers;
    else if (/\/printers\/1\/status/.test(pathname)) {
      json = { connected: true, state: 'RUNNING', progress: 94, remaining_time: 3, stg_cur: 0 };
    }
    await route.fulfill({ json });
  });
}

// The summary bar hides the divider that would start a wrapped line by clipping
// it (#427). jsdom cannot see layout, so check it in a real browser: every row
// must be the same height, and the bar must not clip the widget's content.
for (const width of [1440, 1100, 900, 390]) {
  test(`Queue summary bar rows are level and unclipped at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await stubWebSocket(page);
    await mockApi(page);
    await page.goto('/queue');
    const bar = page.getByTestId('queue-stats-bar');
    await expect(bar).toBeVisible();
    await expect(page.getByTestId('next-finishing')).toBeVisible();

    const metrics = await bar.evaluate((el) => {
      const box = el.getBoundingClientRect();
      const tops = new Map<number, number[]>();
      for (const child of el.querySelectorAll<HTMLElement>('[data-testid^="queue-stat-"]')) {
        const r = child.getBoundingClientRect();
        const key = Math.round(r.top);
        tops.set(key, [...(tops.get(key) ?? []), r.height]);
      }
      const clipped = [...el.querySelectorAll<HTMLElement>('*')].filter((c) => {
        const r = c.getBoundingClientRect();
        return r.width > 0 && (r.right > box.right + 1 || r.left < box.left - 1);
      }).length;
      return { rowHeights: [...tops.values()].map((h) => Math.round(Math.max(...h))), clipped, barHeight: box.height };
    });
    // Stat items share one height wherever they wrap.
    expect(new Set(metrics.rowHeights).size).toBe(1);
    // Nothing is cut off at the bar's edges (the 1px clipped divider borders excepted).
    expect(metrics.clipped).toBeLessThanOrEqual(1);
  });
}

test('on a phone the hold shares the counts row and Add Job has its own', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await stubWebSocket(page);
  await mockApi(page);
  await page.goto('/queue');

  const bar = (await page.getByTestId('queue-stats-bar').boundingBox())!;
  const stat = (await page.getByTestId('queue-stat-printing').boundingBox())!;
  const hold = (await page.getByRole('switch', { name: 'Hold Queue' }).boundingBox())!;
  const add = (await page.getByRole('button', { name: 'Add Job' }).boundingBox())!;
  expect(Math.abs(stat.y + stat.height / 2 - (hold.y + hold.height / 2))).toBeLessThan(8);
  expect(add.y).toBeGreaterThan(hold.y + hold.height);
  expect(add.width).toBeGreaterThan(bar.width * 0.85);
});

// The notice must not add height on desktop (#504). Checked in every language
// with the longer, no-permission hint, since longer strings are what wrap.
const locales = readdirSync(new URL('../src/i18n/locales', import.meta.url)).map((file) => file.replace('.ts', ''));
// 1024 is where the notice moves beside the tabs; 1144 is where the sidebar expands.
// Both leave it the least room.
for (const width of [1024, 1144]) {
  test(`holding the queue does not push the queue down at ${width}px`, async ({ page }) => {
    test.setTimeout(120_000); // every language, held and not, on the dev server
    await page.setViewportSize({ width, height: 800 });
    await stubWebSocket(page);
    await page.addInitScript(() => localStorage.setItem('auth_token', 'x'));
    // The search box sits below the summary bar, so a held-only box anywhere above moves it.
    const search = page.getByRole('searchbox');
    const notice = page.getByTestId('queue-hold-notice');

    for (const locale of locales) {
      // Init scripts run in the order added, so the latest language wins.
      await page.addInitScript((lng) => localStorage.setItem('bambutrack_language', lng), locale);
      const top = async (held: boolean) => {
        await mockApi(page, { held, readOnly: true });
        await page.goto('/queue');
        await expect(page.getByRole('switch')).toBeVisible();
        if (held) await expect(notice).toBeVisible();
        await page.evaluate(() => document.fonts.ready);
        return (await search.boundingBox())!.y;
      };
      const before = await top(false);
      expect(await top(true), locale).toBe(before);
    }
  });
}
