import { expect, test, type Page } from '@playwright/test';
import { stubWebSocket } from './mockWebSocket';

const printers = [
  { id: 1, name: 'P1S', serial_number: 'S1', ip_address: '10.0.0.1', access_code: 'x', model: 'P1S', is_active: true },
];

const job = (id: number, fields: Record<string, unknown>) => ({
  id,
  printer_id: 1,
  printer_name: 'P1S',
  position: id,
  status: 'pending',
  library_file_id: id,
  library_file_name: `Job ${id}`,
  manual_start: false,
  created_at: '2026-01-01T00:00:00Z',
  ...fields,
});

// One strip of each kind: a plain waiting reason, a staged job and a heat soak.
const queue = [
  job(1, { waiting_reason: 'Printer busy' }),
  job(2, { manual_start: true, waiting_reason: 'Printer busy' }),
  job(3, { manual_start: true }),
  job(4, { status: 'preheating', chamber_heat_soak: true, heat_soak_minutes: 10, preheat_started_at: null }),
];

async function mockApi(page: Page, items: unknown[] = queue) {
  await page.route('**/api/v1/**', async (route) => {
    const { pathname } = new URL(route.request().url());
    let json: unknown = [];
    if (pathname.endsWith('/auth/status')) json = { auth_enabled: false, requires_setup: false };
    else if (pathname.endsWith('/settings/')) json = { currency: 'USD', time_format: 'system', date_format: 'system' };
    else if (pathname.endsWith('/queue/hold')) json = { held: false };
    else if (pathname.endsWith('/updates/check')) json = { update_available: false };
    else if (/\/printers\/?$/.test(pathname)) json = printers;
    else if (/\/printers\/1\/status/.test(pathname)) json = { connected: true, state: 'IDLE' };
    else if (/\/queue\/?$/.test(pathname)) json = items;
    await route.fulfill({ json });
  });
}

// Each language with its short Start label, which also proves the page really is in that language.
const languages = {
  en: 'Start', de: 'Starten', es: 'Iniciar', fr: 'Démarrer', it: 'Avvia', ja: '開始', ko: '시작',
  'pt-BR': 'Iniciar', tr: 'Başlat', 'zh-CN': '开始', 'zh-TW': '開始',
};

// Labels differ in length by language, and a long countdown is wider than a short one. Check the narrow widths in
// every language, both while waiting for the heater and with the longest soak counting down.
for (const width of [390, 360]) {
  for (const [language, startLabel] of Object.entries(languages)) {
    test(`queue footer strips stay level at ${width}px in ${language}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript((value) => localStorage.setItem('bambutrack_language', value), language);
      await stubWebSocket(page);
      for (const startedAt of [null, new Date().toISOString()]) {
        await mockApi(page, [...queue.slice(0, -1), { ...queue[3], heat_soak_minutes: 120, preheat_started_at: startedAt }]);
        await page.goto('/queue');
        const strips = page.getByTestId('queue-footer-strip');
        await expect(strips).toHaveCount(queue.length);
        await expect(strips.locator('button', { hasText: startLabel }).first()).toHaveText(startLabel, { useInnerText: true });
        const heights = await strips.evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
        expect(Math.max(...heights) - Math.min(...heights)).toBeLessThan(0.5);
      }
    });
  }
}

test('both footer actions share the accent colour', async ({ page }) => {
  await stubWebSocket(page);
  await mockApi(page);
  await page.goto('/queue');

  const buttons = page.locator('[data-testid="queue-footer-strip"] > button');
  await expect(buttons).toHaveCount(3);
  const colours = (accent: string) =>
    buttons.evaluateAll((els, name) => {
      document.documentElement.classList.remove('accent-green', 'accent-blue');
      document.documentElement.classList.add(name);
      return els.map((el) => {
        // Read the settled colours, not a frame of the hover transition.
        (el as HTMLElement).style.transition = 'none';
        const style = getComputedStyle(el);
        return [style.color, style.backgroundColor, style.borderLeftColor].join(' ');
      });
    }, accent);

  const green = await colours('accent-green');
  const blue = await colours('accent-blue');
  expect(new Set(green).size).toBe(1);
  expect(new Set(blue).size).toBe(1);
  expect(blue[0]).not.toBe(green[0]);
});

test('gutters and footer actions are white in the dark theme', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('theme-mode', 'dark'));
  await stubWebSocket(page);
  await mockApi(page);
  await page.goto('/queue');
  await expect(page.getByTestId('queue-footer-strip')).toHaveCount(queue.length);

  // Three waiting or staged cards (purple) and one heat soaking (green).
  const gutters = page.locator('div.border-r[data-no-card-click]');
  await expect(gutters).toHaveCount(queue.length);
  for (const gutter of await gutters.all()) await expect(gutter).toHaveCSS('color', 'rgb(255, 255, 255)');
  for (const button of await page.locator('[data-testid="queue-footer-strip"] > button').all()) {
    await expect(button).toHaveCSS('color', 'rgb(255, 255, 255)');
  }
});

// A finished job on a second printer, waiting for its plate to be cleared.
async function mockPlateClear(page: Page) {
  await page.route(/\/api\/v1\/printers\/?(\?.*)?$/, (route) =>
    route.fulfill({ json: [...printers, { ...printers[0], id: 2, name: 'X1', serial_number: 'S2' }] }),
  );
  await page.route(/\/api\/v1\/printers\/2\/status/, (route) =>
    route.fulfill({
      json: { connected: true, state: 'FINISH', awaiting_plate_clear: true, awaiting_plate_clear_print: { print_name: 'Done' } },
    }),
  );
}

for (const width of [1440, 390, 360]) {
  for (const language of Object.keys(languages)) {
    test(`the plate-clear button fills its footer strip at ${width}px in ${language}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript((value) => localStorage.setItem('bambutrack_language', value), language);
      await stubWebSocket(page);
      await mockApi(page, []);
      await mockPlateClear(page);
      await page.goto('/queue');

      const strip = page.getByTestId('plate-clear-2').getByTestId('queue-footer-strip');
      const button = strip.locator('> button');
      await button.scrollIntoViewIfNeeded();
      const box = await button.evaluate((el) => {
        const own = el.getBoundingClientRect();
        const parent = el.parentElement!.getBoundingClientRect();
        return {
          gapRight: parent.right - own.right,
          // The strip's top border sits above the button.
          spareHeight: parent.height - own.height,
          reach: document.elementFromPoint(own.left + own.width / 2, own.bottom - 31)?.closest('button') === el,
          overflow: el.parentElement!.scrollWidth - el.parentElement!.clientWidth,
        };
      });
      expect(box.gapRight).toBeLessThan(1);
      expect(box.spareHeight).toBeLessThanOrEqual(1.5);
      expect(box.reach).toBe(true);
      expect(box.overflow).toBeLessThanOrEqual(0);
      if (language === 'en') {
        await expect(button).toHaveText(width < 640 ? 'Clear' : 'Mark plate as cleared', { useInnerText: true });
      }
    });
  }
}

test('a long next job name wraps beside the plate-clear button', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 900 });
  await stubWebSocket(page);
  const name = 'Gridfinity_baseplate_6x4_magnet_holes_0.2mm_PETG_v3';
  await mockApi(page, [job(1, { printer_id: 2, library_file_name: name })]);
  await mockPlateClear(page);
  await page.goto('/queue');

  const strip = page.getByTestId('plate-clear-2').getByTestId('queue-footer-strip');
  await expect(strip).toContainText(name);
  const overlap = await strip.evaluate((el) => {
    const range = document.createRange();
    range.selectNodeContents(el.querySelector('div > span')!);
    const textRight = Math.max(...[...range.getClientRects()].map((r) => r.right));
    return textRight - el.querySelector('button')!.getBoundingClientRect().left;
  });
  expect(overlap).toBeLessThanOrEqual(0);
});

// jsdom cannot see layout or hit testing, so check both in a real browser (#365).
test.describe('queue footer strips', () => {
  test.use({ hasTouch: true });

  for (const width of [1440, 390]) {
    test(`match in height and give their buttons a touch target at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await stubWebSocket(page);
      await mockApi(page);
      await page.goto('/queue');

      const strips = page.getByTestId('queue-footer-strip');
      await expect(strips).toHaveCount(queue.length);
      const heights = await strips.evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
      expect(Math.max(...heights) - Math.min(...heights)).toBeLessThan(0.5);

      const buttons = page.locator('[data-testid="queue-footer-strip"] > button');
      // Phones read the short wording and wider screens the full one.
      const phone = width < 640;
      await expect(buttons).toHaveText(
        phone ? ['Skip', 'Start', 'Start'] : ['Skip soaking', 'Start Now', 'Start Now'],
        { useInnerText: true },
      );
      await expect(strips.first()).toContainText(phone ? 'Waiting for heater' : 'Waiting for heater confirmation', {
        useInnerText: true,
      });
      if (phone) await expect(strips.first()).not.toContainText('confirmation', { useInnerText: true });
      // The word beside the hand icon stays in the page for screen readers, so measure what it takes up on screen.
      const staged = strips.getByText('Staged', { exact: true });
      const stagedWidth = (await staged.boundingBox())!.width;
      if (phone) expect(stagedWidth).toBeLessThanOrEqual(1);
      else expect(stagedWidth).toBeGreaterThan(20);
      await expect(buttons).toHaveCount(3);
      for (const button of await buttons.all()) {
        await button.scrollIntoViewIfNeeded();
        // Probe the screen as a finger would: how far up from the strip's lower edge does a tap still land?
        const reach = await button.evaluate((el) => {
          const box = el.getBoundingClientRect();
          const x = box.left + box.width / 2;
          let pixels = 0;
          while (document.elementFromPoint(x, box.bottom - 0.5 - pixels)?.closest('button') === el) pixels += 1;
          // The row's own buttons must keep their whole area.
          const card = el.closest('[data-testid="queue-footer-strip"]')!.parentElement!;
          const covered = [...card.querySelectorAll('button')].filter((other) => {
            if (other === el) return false;
            const r = other.getBoundingClientRect();
            return r.width > 0 && r.bottom > box.bottom - pixels && r.left < box.right && r.right > box.left;
          }).length;
          return { pixels, covered };
        });
        expect(reach.pixels).toBeGreaterThanOrEqual(32);
        expect(reach.covered).toBe(0);
      }
    });
  }
});
