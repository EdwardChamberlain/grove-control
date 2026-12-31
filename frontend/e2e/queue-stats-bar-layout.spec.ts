import { readdirSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { stubWebSocket } from './mockWebSocket';

const printers = [
  { id: 1, name: 'P1S - 2', serial_number: 'S1', ip_address: '10.0.0.1', access_code: 'x', model: 'P1S', is_active: true },
];

async function mockApi(page: Page, { held = false, readOnly = false, jobs = [] as unknown[] } = {}) {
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
    else if (/\/queue\/?$/.test(pathname)) json = jobs;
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

// Holding the queue must not move the switch or the jobs (#504). Checked in every language with the longer,
// no-permission note, since longer strings are what wrap.
const locales = readdirSync(new URL('../src/i18n/locales', import.meta.url)).map((file) => file.replace('.ts', ''));
const pending = {
  id: 1, printer_id: 1, printer_name: 'P1S - 2', position: 1, status: 'pending', library_file_id: 1,
  library_file_name: 'Job 1', manual_start: false, created_at: '2026-01-01T00:00:00Z',
};
// jsdom cannot tell whether the note is shown. 768px is the narrowest width that shows it.
test('the Up next heading shows the hold note from 768px', async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 800 });
  await stubWebSocket(page);
  await mockApi(page, { held: true, jobs: [pending] });
  await page.goto('/queue');

  const heading = page.getByTestId('queue-section-up-next');
  await expect(heading.getByText('On hold. No queued jobs will start.')).toBeVisible();
});

// Two widths where the bar is tight. Kept to two because CI caps the browser-test step at five minutes.
for (const width of [640, 1024]) {
  test(`holding the queue moves neither the switch nor the jobs at ${width}px`, async ({ page }) => {
    test.setTimeout(120_000); // every language, held and not, on the dev server
    await page.setViewportSize({ width, height: 800 });
    await stubWebSocket(page);
    await page.addInitScript(() => localStorage.setItem('auth_token', 'x'));
    // The heading sits below the summary bar and toolbar; the job line follows the heading.
    const heading = page.getByTestId('queue-section-up-next');

    for (const locale of locales) {
      // Init scripts run in the order added, so the latest language wins.
      await page.addInitScript((lng) => localStorage.setItem('bambutrack_language', lng), locale);
      const measure = async (held: boolean) => {
        await mockApi(page, { held, readOnly: true, jobs: [pending] });
        await page.goto('/queue');
        await expect(page.getByRole('switch')).toBeVisible();
        if (held) await expect(page.getByTestId('queue-hold-status')).toBeVisible();
        await expect(heading).toBeVisible();
        await page.evaluate(() => document.fonts.ready);
        const toggle = (await page.getByRole('switch').boundingBox())!;
        const box = (await heading.boundingBox())!;
        return { switchX: toggle.x, switchY: toggle.y, headingY: box.y, headingHeight: box.height };
      };
      const before = await measure(false);
      expect(await measure(true), locale).toEqual(before);
    }
  });
}
