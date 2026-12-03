/**
 * Bulk printer actions from the selection toolbar: which printers each action
 * reaches, the confirmation step for stop/pause, the result toast (including
 * partial failures), and selecting printers by state or location.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';
import { server } from '../mocks/server';

const printers = [
  { id: 1, name: 'X1 Carbon', ip_address: '192.168.1.100', serial_number: 'S1', model: 'X1C', enabled: true, is_active: true, nozzle_count: 1, location: 'Workshop', auto_archive: true, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
  { id: 2, name: 'P1S Backup', ip_address: '192.168.1.101', serial_number: 'S2', model: 'P1S', enabled: true, is_active: true, nozzle_count: 1, location: 'Garage', auto_archive: true, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
  { id: 3, name: 'A1 Mini', ip_address: '192.168.1.102', serial_number: 'S3', model: 'A1M', enabled: true, is_active: true, nozzle_count: 1, location: null, auto_archive: true, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' },
];

/** Each printer's state, keyed by id. */
const states: Record<number, string> = { 1: 'RUNNING', 2: 'IDLE', 3: 'PAUSE' };

interface Calls {
  clearPlate: number[];
  stop: number[];
  pause: number[];
  resume: number[];
}

function setup({ failing = [] as number[], stateOverrides = {} as Record<number, string>, offline = [] as number[], awaiting = [] as number[], requirePlateClear = true } = {}) {
  const calls: Calls = { clearPlate: [], stop: [], pause: [], resume: [] };
  const current = { ...states, ...stateOverrides };
  const statusFor = (id: number) => ({
    connected: !offline.includes(id),
    state: current[id] ?? 'IDLE',
    has_queued_work: false,
    awaiting_plate_clear: awaiting.includes(id),
    progress: 0,
    layer_num: 0,
    total_layers: 0,
    temperatures: { nozzle: 25, bed: 25, chamber: 25 },
    remaining_time: 0,
    filename: null,
    wifi_signal: -50,
    vt_tray: [],
    chamber_light: false,
  });
  const command = (kind: keyof Calls) => ({ params }: { params: Record<string, string> }) => {
    const id = Number(params.id);
    calls[kind].push(id);
    if (failing.includes(id)) return HttpResponse.json({ detail: 'Printer offline' }, { status: 500 });
    return HttpResponse.json({ success: true, message: 'ok' });
  };
  server.use(
    http.get('/api/v1/printers/', () => HttpResponse.json(printers)),
    http.get('/api/v1/printers/:id/status', ({ params }) => HttpResponse.json(statusFor(Number(params.id)))),
    http.get('/api/v1/queue/', () => HttpResponse.json([])),
    http.get('/api/v1/settings/ui-preferences', () => HttpResponse.json({ require_plate_clear: requirePlateClear })),
    http.post('/api/v1/printers/:id/print/stop', command('stop')),
    http.post('/api/v1/printers/:id/print/pause', command('pause')),
    http.post('/api/v1/printers/:id/print/resume', command('resume')),
    http.post('/api/v1/printers/:id/clear-plate', command('clearPlate')),
  );
  return calls;
}

async function selectAllPrinters(user: ReturnType<typeof userEvent.setup>) {
  render(<PrintersPage />);
  await screen.findAllByText('X1 Carbon');
  await user.click(screen.getByTestId('select-mode-toggle'));
  const toolbar = await screen.findByRole('toolbar');
  await user.click(within(toolbar).getByRole('button', { name: 'Select' }));
  await user.click(await screen.findByRole('menuitem', { name: 'Select All' }));
  return toolbar;
}

beforeEach(() => {
  localStorage.removeItem('printerViewMode');
  localStorage.removeItem('singlePrinterViewId');
  localStorage.removeItem('printerSortBy');
});

describe('Bulk printer actions', () => {
  it('stops only the printers that are printing or paused, after confirmation', async () => {
    const calls = setup();
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Stop' }));
    expect(await screen.findByText('Stop 3 Prints')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Stop All' }));

    await waitFor(() => expect(calls.stop.sort()).toEqual([1, 3]));
    expect(await screen.findByText('Stop completed on 2 printer(s)')).toBeInTheDocument();
  });

  it('pauses only the printers that are running, after confirmation', async () => {
    const calls = setup();
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Pause' }));
    await user.click(await screen.findByRole('button', { name: 'Pause All' }));

    await waitFor(() => expect(calls.pause).toEqual([1]));
    expect(await screen.findByText('Pause completed on 1 printer(s)')).toBeInTheDocument();
  });

  it('does not pause anything when the confirmation is dismissed', async () => {
    const calls = setup();
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Pause' }));
    await user.click(await screen.findByRole('button', { name: 'Cancel' }));

    expect(screen.queryByRole('button', { name: 'Pause All' })).not.toBeInTheDocument();
    expect(calls.pause).toHaveLength(0);
  });

  it('resumes the paused printers straight away, with no confirmation', async () => {
    const calls = setup();
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Resume' }));

    await waitFor(() => expect(calls.resume).toEqual([3]));
    expect(await screen.findByText('Resume completed on 1 printer(s)')).toBeInTheDocument();
  });

  it('reports a partial result when one printer refuses the command', async () => {
    const calls = setup({ failing: [3] });
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Stop' }));
    await user.click(await screen.findByRole('button', { name: 'Stop All' }));

    await waitFor(() => expect(calls.stop.sort()).toEqual([1, 3]));
    expect(await screen.findByText('1 succeeded, 1 failed')).toBeInTheDocument();
  });

  it('disables an action, and says why, when no selected printer is in the right state', async () => {
    const calls = setup({ stateOverrides: { 3: 'IDLE' } });
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    const resume = within(toolbar).getByRole('button', { name: 'Resume' });
    expect(resume).toBeDisabled();
    expect(resume).toHaveAttribute('title', 'No selected printers are in the right state for this action');
    await user.click(resume);
    expect(calls.resume).toHaveLength(0);
  });
});

async function openEmptySelection(user: ReturnType<typeof userEvent.setup>) {
  render(<PrintersPage />);
  await screen.findAllByText('X1 Carbon');
  await user.click(screen.getByTestId('select-mode-toggle'));
  const toolbar = await screen.findByRole('toolbar');
  expect(within(toolbar).getByText('0 selected')).toBeInTheDocument();
  return toolbar;
}

/** Clear Bed lives in the toolbar's More menu. */
async function openClearBed(user: ReturnType<typeof userEvent.setup>, toolbar: HTMLElement) {
  await user.click(within(toolbar).getByRole('button', { name: 'More' }));
  return screen.findByRole('menuitem', { name: 'Clear Bed' });
}

describe('Bulk clear bed (#408)', () => {
  it('enables Clear Bed for a printer waiting for its plate', async () => {
    setup({ awaiting: [2] });
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    const clearBed = await openClearBed(user, toolbar);
    await waitFor(() => expect(clearBed).toBeEnabled());
  });

  it('clears only the printers the page shows as waiting, not a busy one with a stale flag', async () => {
    // Printer 2 is idle and waiting; printer 3 is paused with a stale flag; printer 1 is printing.
    const calls = setup({ awaiting: [2, 3] });
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    const clearBed = await openClearBed(user, toolbar);
    await waitFor(() => expect(clearBed).toBeEnabled());
    await user.click(clearBed);
    await user.click(await screen.findByRole('button', { name: 'Clear All' }));

    await waitFor(() => expect(calls.clearPlate).toEqual([2]));
  });

  it('disables Clear Bed when no selected printer is waiting', async () => {
    setup();
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    expect(await openClearBed(user, toolbar)).toBeDisabled();
  });

  it('disables Clear Bed for a stale flag when plate clearing is not tracked', async () => {
    setup({ awaiting: [2], requirePlateClear: false });
    const user = userEvent.setup();
    const toolbar = await selectAllPrinters(user);

    const clearBed = await openClearBed(user, toolbar);
    await waitFor(() => expect(clearBed).toBeDisabled());
  });
});

describe('Bulk selection shortcuts', () => {
  it('selects the printers in a given state', async () => {
    setup();
    const user = userEvent.setup();
    const toolbar = await openEmptySelection(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Select' }));
    await user.click(await screen.findByRole('menuitem', { name: /^Printing\s*1$/ }));

    expect(within(toolbar).getByText('1 selected')).toBeInTheDocument();
  });

  it('draws idle as a solid dot and offline as a hollow ring in the state menu (#408)', async () => {
    setup({ offline: [3] });
    const user = userEvent.setup();
    const toolbar = await openEmptySelection(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Select' }));
    const idleDot = (await screen.findByRole('menuitem', { name: /^Idle\s*1$/ })).firstElementChild;
    const offlineDot = screen.getByRole('menuitem', { name: /^Offline\s*1$/ }).firstElementChild;

    expect(idleDot).toHaveClass('bg-bambu-gray-dark');
    expect(offlineDot).toHaveClass('border-2', 'border-bambu-gray-dark');
    expect(offlineDot).not.toHaveClass('bg-bambu-gray-dark');
  });

  it('selects the printers in a given location', async () => {
    setup();
    const user = userEvent.setup();
    const toolbar = await openEmptySelection(user);

    await user.click(within(toolbar).getByRole('button', { name: 'Select' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Garage' }));

    expect(within(toolbar).getByText('1 selected')).toBeInTheDocument();
  });
});

describe('Select mode item checkboxes', () => {
  it('selects a printer from its checkbox in the grid', async () => {
    setup();
    const user = userEvent.setup();
    render(<PrintersPage />);
    await screen.findAllByText('X1 Carbon');
    expect(screen.queryByRole('checkbox', { name: 'X1 Carbon' })).not.toBeInTheDocument();

    await user.click(screen.getByTestId('select-mode-toggle'));
    await user.click(screen.getByRole('checkbox', { name: 'X1 Carbon' }));
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'X1 Carbon' })).toHaveAttribute('aria-checked', 'true');
  });

  it('selects a printer from the checkbox in each list layout', async () => {
    setup();
    vi.mocked(localStorage.getItem).mockImplementation((key: string) => (key === 'printerViewMode' ? 'list' : null));
    const user = userEvent.setup();
    render(<PrintersPage />);
    await screen.findAllByText('X1 Carbon');

    await user.click(screen.getByTestId('select-mode-toggle'));
    // The list renders a phone row and a desktop row for each printer.
    const boxes = screen.getAllByRole('checkbox', { name: 'X1 Carbon' });
    expect(boxes).toHaveLength(2);
    await user.click(boxes[0]);
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    await user.click(boxes[1]);
    expect(screen.getByText('0 selected')).toBeInTheDocument();
  });

  it('selects every printer of one model from a group header', async () => {
    setup();
    vi.mocked(localStorage.getItem).mockImplementation((key: string) => (key === 'printerSortBy' ? 'model' : null));
    const user = userEvent.setup();
    render(<PrintersPage />);
    await screen.findAllByText('X1 Carbon');

    await user.click(screen.getByTestId('select-mode-toggle'));
    const groupButtons = screen.getAllByRole('button', { name: 'Select All' }).filter((b) => b.closest('h2'));
    expect(groupButtons.length).toBeGreaterThan(0);
    await user.click(groupButtons[0]);
    expect(screen.getByText('1 selected')).toBeInTheDocument();
  });
});
