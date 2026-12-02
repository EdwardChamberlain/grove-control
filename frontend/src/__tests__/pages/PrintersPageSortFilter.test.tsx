/**
 * Printer page sorting, grouping and filtering: sort by name, model and
 * location, the direction toggle, grouping headers, the status filter and
 * hiding offline printers.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';
import { server } from '../mocks/server';

const base = {
  ip_address: '192.168.1.100',
  serial_number: 'S',
  enabled: true,
  is_active: true,
  nozzle_count: 1,
  auto_archive: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const printers = [
  { ...base, id: 1, name: 'Zeta', model: 'X1C', location: 'Workshop' },
  { ...base, id: 2, name: 'Alpha', model: 'A1', location: 'Garage' },
  { ...base, id: 3, name: 'Mid', model: 'P1S', location: 'Workshop' },
  { ...base, id: 4, name: 'Ghost', model: 'P1P', location: 'Garage' },
];

/** Status per printer id: Zeta prints, Ghost is disconnected, the rest are idle. */
const statusById: Record<number, Record<string, unknown>> = {
  1: { connected: true, state: 'RUNNING', progress: 30 },
  2: { connected: true, state: 'IDLE' },
  3: { connected: true, state: 'IDLE' },
  4: { connected: false, state: null },
};

function setup() {
  server.use(
    http.get('/api/v1/printers/', () => HttpResponse.json(printers)),
    http.get('/api/v1/printers/:id/status', ({ params }) => {
      const extra = statusById[Number(params.id)] ?? {};
      return HttpResponse.json({
        connected: true,
        state: 'IDLE',
        has_queued_work: false,
        awaiting_plate_clear: false,
        progress: 0,
        layer_num: 0,
        total_layers: 0,
        temperatures: { nozzle: 25, bed: 25, chamber: 25 },
        remaining_time: 0,
        filename: null,
        wifi_signal: -50,
        vt_tray: [],
        chamber_light: false,
        ...extra,
      });
    }),
    http.get('/api/v1/queue/', () => HttpResponse.json([])),
  );
}

/** The printer names currently on screen, in display order. */
async function visibleOrder(names = ['Zeta', 'Alpha', 'Mid', 'Ghost']) {
  await screen.findAllByText(new RegExp(`^(${names.join('|')})$`));
  return screen
    .queryAllByText(/^(Zeta|Alpha|Mid|Ghost)$/)
    .map((el) => el.textContent);
}

beforeEach(() => {
  localStorage.removeItem('printerViewMode');
  localStorage.removeItem('singlePrinterViewId');
  localStorage.removeItem('printerSortBy');
  localStorage.removeItem('printerSortAsc');
  localStorage.removeItem('hideDisconnectedPrinters');
});

describe('Printer page sorting', () => {
  it('lists printers by name ascending by default', async () => {
    setup();
    render(<PrintersPage />);

    await waitFor(async () => {
      expect(await visibleOrder()).toEqual(['Alpha', 'Ghost', 'Mid', 'Zeta']);
    });
  });

  it('reverses the order with the direction toggle', async () => {
    setup();
    render(<PrintersPage />);
    const user = userEvent.setup();
    await screen.findAllByText('Zeta');

    await user.click(screen.getByRole('button', { name: 'Sort descending' }));

    await waitFor(async () => {
      expect(await visibleOrder()).toEqual(['Zeta', 'Mid', 'Ghost', 'Alpha']);
    });
    expect(localStorage.setItem).toHaveBeenCalledWith('printerSortAsc', 'false');
  });

  it('sorts by model, remembering the choice', async () => {
    setup();
    render(<PrintersPage />);
    const user = userEvent.setup();
    await screen.findAllByText('Zeta');

    await user.click(screen.getByRole('button', { name: 'Name' }));
    await user.click(await screen.findByRole('button', { name: 'Model' }));

    // Model codes: A1, P1P, P1S, X1C.
    await waitFor(async () => {
      expect(await visibleOrder()).toEqual(['Alpha', 'Ghost', 'Mid', 'Zeta']);
    });
    expect(localStorage.setItem).toHaveBeenCalledWith('printerSortBy', 'model');
  });

  it('groups printers under their location headings when sorting by location', async () => {
    setup();
    render(<PrintersPage />);
    const user = userEvent.setup();
    await screen.findAllByText('Zeta');

    await user.click(screen.getByRole('button', { name: 'Name' }));
    await user.click(await screen.findByRole('button', { name: 'Location' }));

    expect(await screen.findByText('Garage')).toBeInTheDocument();
    expect(screen.getByText('Workshop')).toBeInTheDocument();
    expect(screen.getByText('Zeta')).toBeInTheDocument();
    expect(screen.getByText('Alpha')).toBeInTheDocument();
  });
});

describe('Printer page filtering', () => {
  it('shows only printers in the chosen status', async () => {
    setup();
    render(<PrintersPage />);
    const user = userEvent.setup();
    await screen.findAllByText('Zeta');

    await user.click(screen.getByRole('button', { name: 'All statuses' }));
    await user.click(await screen.findByRole('button', { name: 'Printing' }));

    await waitFor(async () => {
      expect(await visibleOrder()).toEqual(['Zeta']);
    });
  });

  it('hides disconnected printers and remembers that choice', async () => {
    setup();
    render(<PrintersPage />);
    const user = userEvent.setup();
    await screen.findAllByText('Ghost');

    await user.click(screen.getByRole('button', { name: 'Hide offline' }));

    await waitFor(() => expect(screen.queryByText('Ghost')).not.toBeInTheDocument());
    expect(screen.getByText('Zeta')).toBeInTheDocument();
    expect(localStorage.setItem).toHaveBeenCalledWith('hideDisconnectedPrinters', 'true');
  });
});

describe('Printer page status filter and card status with plate clearing (#406)', () => {
  const HMS_PRINTER_ERROR = [{ code: '0x4000', attr: 0x0300_0000, severity: 1 }];

  function setupStates(requirePlateClear: boolean) {
    // Zeta ended with its plate waiting, Alpha ended and was cleared, Mid is paused,
    // Ghost failed with an active HMS error.
    statusById[1] = { connected: true, state: 'FINISH', awaiting_plate_clear: true };
    statusById[2] = { connected: true, state: 'FINISH', awaiting_plate_clear: false };
    statusById[3] = { connected: true, state: 'PAUSE' };
    statusById[4] = { connected: true, state: 'FAILED', awaiting_plate_clear: false, hms_errors: HMS_PRINTER_ERROR };
    setup();
    server.use(
      http.get('/api/v1/settings/ui-preferences', () => HttpResponse.json({ require_plate_clear: requirePlateClear })),
    );
  }

  async function filterBy(label: string) {
    const user = userEvent.setup();
    await screen.findAllByText('Zeta');
    await user.click(screen.getByRole('button', { name: 'All statuses' }));
    await user.click(await screen.findByRole('button', { name: label }));
  }

  afterEach(() => {
    statusById[1] = { connected: true, state: 'RUNNING', progress: 30 };
    statusById[2] = { connected: true, state: 'IDLE' };
    statusById[3] = { connected: true, state: 'IDLE' };
    statusById[4] = { connected: false, state: null };
  });

  it('lists only the printer still waiting for its plate under Finished', async () => {
    setupStates(true);
    render(<PrintersPage />);
    await filterBy('Finished');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Zeta']));
  });

  it('lists a printer whose plate was cleared under Idle, not Finished', async () => {
    setupStates(true);
    render(<PrintersPage />);
    await filterBy('Idle');
    // Ghost has an active HMS error but is still idle, as in the summary and on the kiosk.
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Alpha', 'Ghost']));
  });

  it('lists a paused printer under Paused', async () => {
    setupStates(true);
    render(<PrintersPage />);
    await filterBy('Paused');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Mid']));
  });

  it('lists a failed print with an active HMS error under Error, not Finished', async () => {
    setupStates(true);
    render(<PrintersPage />);
    await filterBy('Error');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Ghost']));
  });

  it('lists every ended job under Idle when plate clearing is not tracked', async () => {
    setupStates(false);
    render(<PrintersPage />);
    await filterBy('Idle');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Alpha', 'Ghost', 'Zeta']));
  });

  it('lists nothing under Finished when plate clearing is not tracked', async () => {
    setupStates(false);
    render(<PrintersPage />);
    await filterBy('Finished');
    await waitFor(() => expect(screen.getByText(/no printers match/i)).toBeInTheDocument());
  });

  it('treats plate clearing as tracked until the setting has loaded', async () => {
    setupStates(true);
    server.use(
      http.get('/api/v1/settings/ui-preferences', async () => {
        await new Promise((resolve) => setTimeout(resolve, 300));
        return HttpResponse.json({ require_plate_clear: true });
      }),
    );
    render(<PrintersPage />);
    await filterBy('Idle');
    // Zeta is still waiting for its plate, so it must never be listed as idle,
    // not even while the setting is loading.
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Alpha', 'Ghost']));
    expect(screen.queryByText('Zeta')).not.toBeInTheDocument();
  });

  /** The status words shown in the smallest block around a printer's name. */
  function statusWordsFor(name: string): string[] {
    let el: HTMLElement | null = screen.getAllByText(name)[0];
    while (el) {
      const found = within(el).queryAllByText(/^(Finished|Idle|Paused|Failed)$/);
      if (found.length > 0) return found.map((node) => node.textContent ?? '');
      el = el.parentElement;
    }
    return [];
  }

  /** Zeta waits for its plate (Finished); Alpha was cleared (Idle). */
  async function expectFinishedAndIdle() {
    await screen.findAllByText('Zeta');
    await waitFor(() => expect(statusWordsFor('Zeta')).toEqual(['Finished']));
    expect(statusWordsFor('Alpha')).toEqual(['Idle']);
  }

  it('shows Finished on the card of the printer waiting for its plate and Idle on the cleared one', async () => {
    setupStates(true);
    render(<PrintersPage />);
    await expectFinishedAndIdle();
  });

  it('shows the same card status in the list view', async () => {
    vi.mocked(localStorage.getItem).mockImplementation((key: string) => (key === 'printerViewMode' ? 'list' : null));
    setupStates(true);
    render(<PrintersPage />);
    await expectFinishedAndIdle();
  });

  it('shows the same card status in the detail view', async () => {
    vi.mocked(localStorage.getItem).mockImplementation((key: string) => (key === 'printerViewMode' ? 'detail' : null));
    setupStates(true);
    render(<PrintersPage />);
    await expectFinishedAndIdle();
  });

  it('lists a printer that power cycled into IDLE with its plate pending under Finished', async () => {
    setupStates(true);
    statusById[3] = { connected: true, state: 'IDLE', awaiting_plate_clear: true };
    render(<PrintersPage />);
    await filterBy('Finished');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Mid', 'Zeta']));
  });

  it('lists a heat soaking printer under Printing, not Idle', async () => {
    setupStates(true);
    statusById[2] = { connected: true, state: 'IDLE', preheating: true };
    render(<PrintersPage />);
    await filterBy('Printing');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Alpha']));
  });

  it('does not list a printer in maintenance mode as idle', async () => {
    setupStates(true);
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json(
        printers.map((printer) => (printer.id === 2 ? { ...printer, is_active: false } : printer)),
      )),
    );
    render(<PrintersPage />);
    await filterBy('Idle');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Ghost']));
  });

  it('lists a printer preparing a print under Printing, not Finished, even with a stale plate flag', async () => {
    setupStates(true);
    statusById[3] = { connected: true, state: 'PREPARE', awaiting_plate_clear: true };
    render(<PrintersPage />);
    await filterBy('Finished');
    await waitFor(async () => expect(await visibleOrder()).toEqual(['Zeta']));
  });

  it('counts a printer in maintenance mode with an HMS error as offline only, not as a problem', async () => {
    setupStates(true);
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json(
        printers.map((printer) => (printer.id === 4 ? { ...printer, is_active: false } : printer)),
      )),
    );
    render(<PrintersPage />);
    await screen.findAllByText('Zeta');
    await waitFor(() => expect(screen.getByText('offline')).toBeInTheDocument());
    expect(screen.queryByText('problem')).not.toBeInTheDocument();
    await filterBy('Error');
    await waitFor(() => expect(screen.getByText(/no printers match/i)).toBeInTheDocument());
  });

  it('draws the idle group heading as a solid dot and the offline one as a hollow ring', async () => {
    vi.mocked(localStorage.getItem).mockImplementation((key: string) => (key === 'printerSortBy' ? 'status' : null));
    setupStates(true);
    statusById[4] = { connected: false, state: null };
    render(<PrintersPage />);

    const idleHeading = await screen.findByRole('heading', { name: /^Idle/ });
    const offlineHeading = await screen.findByRole('heading', { name: /^Offline/ });
    expect(idleHeading.firstElementChild).toHaveClass('bg-bambu-gray-dark');
    expect(offlineHeading.firstElementChild).toHaveClass('border-2', 'border-bambu-gray-dark');
    expect(offlineHeading.firstElementChild).not.toHaveClass('bg-bambu-gray-dark');
  });
});
