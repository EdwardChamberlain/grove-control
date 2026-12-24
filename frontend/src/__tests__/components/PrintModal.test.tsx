/**
 * Tests for the unified PrintModal component.
 *
 * The PrintModal supports two modes:
 * - 'create': Create a print queue item
 * - 'edit-queue-item': Edit an existing queue item
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import type React from 'react';
import { fireEvent, screen, waitFor, within, render as rtlRender } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { render } from '../utils';
import { PrintModal } from '../../components/PrintModal';
import { AuthProvider } from '../../contexts/AuthContext';
import { ThemeProvider } from '../../contexts/ThemeContext';
import { ToastProvider } from '../../contexts/ToastContext';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';
import type { PrintQueueItem } from '../../api/client';
import { formatDateInput, parseDateInput, parseTimeInput } from '../../utils/date';

/** A tray as the backend names it in a filament-match response. */
const matchTray = (id: number, label: string, color = '#FFFFFF') => ({
  global_tray_id: id, label, series: '', colour_name: '', color, tray_info_idx: '', extruder_id: null,
});

/**
 * A filament-match preview in which no slot has a tray yet but the backend offers `trays` for a manual
 * pick on every slot: the picker lists what the backend says is eligible and nothing else.
 */
const offersTrays = (...trays: ReturnType<typeof matchTray>[]) =>
  http.post('/api/v1/queue/filament-match', async ({ request }) => {
    const body = (await request.json()) as { slots?: Array<{ slot_id: number }> };
    return HttpResponse.json({
      slots: (body.slots ?? []).map((slot) => ({ slot_id: slot.slot_id, tray: null, eligible_trays: trays })),
      ams_mapping: null,
    });
  });

const mockPrinters = [
  { id: 1, name: 'X1 Carbon', model: 'X1C', ip_address: '192.168.1.100', enabled: true, is_active: true },
  { id: 2, name: 'P1S', model: 'P1S', ip_address: '192.168.1.101', enabled: true, is_active: true },
  { id: 3, name: 'A1 Mini', model: 'A1M', ip_address: '192.168.1.102', enabled: true, is_active: true },
];

const createMockQueueItem = (overrides: Partial<PrintQueueItem> = {}): PrintQueueItem => ({
  id: 1,
  printer_id: 1,
  target_model: null,
  target_location: null,
  waiting_reason: null,
  waiting_needs_action: false,
  library_file_id: null,
  archive_id: 1,
  position: 1,
  scheduled_time: null,
  require_previous_success: false,
  wait_for_drying_complete: false,
  auto_off_after: false,
  gcode_injection: false,
  manual_start: false,
  filament_short: false,
  skip_filament_check: false,
  filament_overrides: null,
  plate_id: null,
  bed_levelling: 'on',
  flow_cali: 'off',
  vibration_cali: true,
  layer_inspect: false,
  timelapse: false,
  use_ams: true,
  nozzle_offset_cali: 'auto',
  status: 'pending',
  dispatched_at: null,
  started_at: null,
  completed_at: null,
  error_message: null,
  created_at: '2024-01-01T00:00:00Z',
  archive_name: 'Test Print',
  archive_thumbnail: null,
  printer_name: 'Test Printer',
  print_time_seconds: 3600,
  ...overrides,
});

describe('PrintModal', () => {
  const mockOnClose = vi.fn();
  const mockOnSuccess = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    server.use(
      http.get('/api/v1/printers/', () => {
        return HttpResponse.json(mockPrinters);
      }),
      http.get('/api/v1/archives/:id/plates', () => {
        return HttpResponse.json({ is_multi_plate: false, plates: [] });
      }),
      http.get('/api/v1/archives/:id/filament-requirements', () => {
        return HttpResponse.json({ filaments: [] });
      }),
      http.get('/api/v1/printers/:id/status', () => {
        return HttpResponse.json({ connected: true, state: 'IDLE', ams: [], vt_tray: [] });
      }),
      http.post('/api/v1/queue/', () => {
        return HttpResponse.json({ id: 1, status: 'pending' });
      }),
      http.patch('/api/v1/queue/:id', () => {
        return HttpResponse.json({ id: 1, status: 'pending' });
      })
    );
  });

  describe('create mode', () => {
    it('renders the modal title', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      expect(screen.getByRole('heading', { name: 'Print' })).toBeInTheDocument();
    });

    it('shows archive name', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      expect(screen.getByText('Benchy')).toBeInTheDocument();
    });

    it('shows printer selection with checkboxes for multi-select', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
        expect(screen.getByText('P1S')).toBeInTheDocument();
      });
    });

    it('defaults to the existing first-model fallback', async () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      const anyModel = await screen.findByRole('button', { name: 'Any A1M' });
      const specificPrinter = screen.getByRole('button', { name: 'Specific Printer' });

      expect(anyModel).toHaveClass('border-bambu-green');
      expect(anyModel.compareDocumentPosition(specificPrinter) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it('defaults farm assignment to the model the file was sliced for', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/archives/:id', () => HttpResponse.json({ sliced_for_model: 'X2D' })),
        http.get('/api/v1/printers/', () => HttpResponse.json([
          ...mockPrinters,
          { id: 4, name: 'X2D', model: 'X2D', ip_address: '192.168.1.103', enabled: true, is_active: true },
        ])),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      const anyX2D = await screen.findByRole('button', { name: 'Any X2D' });
      expect(anyX2D).toHaveClass('border-bambu-green');

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: null, target_model: 'X2D' });
    });

    it('selects no target and blocks printing while the file details are loading', async () => {
      let release!: () => void;
      const pending = new Promise<void>((resolve) => { release = resolve; });
      let printersServed = false;
      server.use(
        http.get('/api/v1/archives/:id', async () => {
          await pending;
          return HttpResponse.json({ sliced_for_model: 'P1S' });
        }),
        http.get('/api/v1/printers/', () => {
          printersServed = true;
          return HttpResponse.json(mockPrinters);
        }),
      );

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      await waitFor(() => expect(printersServed).toBe(true));
      expect(screen.queryByRole('button', { name: /^Any / })).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();

      release();

      expect(await screen.findByRole('button', { name: 'Any P1S' })).toHaveClass('border-bambu-green');
      await waitFor(() => expect(screen.getByRole('button', { name: /^print$/i })).toBeEnabled());
    });

    it.each([
      ['library file', { libraryFileId: 5 }, '/api/v1/library/files/:id'],
      ['specific printer', { archiveId: 1, initialSelectedPrinterIds: [1] }, '/api/v1/archives/:id'],
    ])('blocks printing until the details arrive: %s', async (_name, props, path) => {
      let release!: () => void;
      const pending = new Promise<void>((resolve) => { release = resolve; });
      server.use(
        http.get(path, async () => {
          await pending;
          return HttpResponse.json({ sliced_for_model: 'X1C' });
        }),
        http.get('/api/v1/library/files/:id/plates', () => HttpResponse.json({ is_multi_plate: false, plates: [] })),
        http.get('/api/v1/library/files/:id/filament-requirements', () => HttpResponse.json({ filaments: [] })),
      );

      render(<PrintModal mode="create" {...props} archiveName="Benchy" onClose={mockOnClose} />);

      const print = screen.getByRole('button', { name: /^print$/i });
      expect(print).toBeDisabled();
      release();
      await waitFor(() => expect(print).toBeEnabled());
    });

    it('blocks printing and explains why when the file details cannot be loaded', async () => {
      server.use(http.get('/api/v1/archives/:id', () => new HttpResponse(null, { status: 500 })));

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      expect(await screen.findByText(/could not read which printer this file was sliced for/i)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^Any / })).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();
    });

    it('never falls back to an incompatible model when no printer of the sliced model exists', async () => {
      server.use(http.get('/api/v1/archives/:id', () => HttpResponse.json({ sliced_for_model: 'H2S' })));

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      expect(await screen.findByRole('button', { name: 'Any H2S' })).toBeInTheDocument();
      expect(screen.getByText('This file was sliced for H2S and no active printer can run it.')).toBeInTheDocument();
      // There is no model selector to act on, so the prompt to use it is not shown.
      expect(screen.queryByText('Select a target printer model')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();
    });

    it('picks a compatible model when no printer is exactly the sliced one', async () => {
      server.use(
        http.get('/api/v1/archives/:id', () => HttpResponse.json({ sliced_for_model: 'X1C' })),
        http.get('/api/v1/printers/', () => HttpResponse.json([
          { id: 1, name: 'Mini', model: 'A1M', is_active: true },
          { id: 2, name: 'Workhorse', model: 'P1S', is_active: true },
        ])),
      );

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      expect(await screen.findByRole('button', { name: 'Any P1S' })).toHaveClass('border-bambu-green');
    });

    it('updates the archive model assignment when sliced metadata loads after printers', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/archives/:id', async () => {
          await new Promise((resolve) => setTimeout(resolve, 100));
          return HttpResponse.json({ sliced_for_model: 'X2D' });
        }),
        http.get('/api/v1/printers/', () => HttpResponse.json([
          ...mockPrinters,
          { id: 4, name: 'X2D', model: 'X2D', ip_address: '192.168.1.103', enabled: true, is_active: true },
        ])),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();
      expect(await screen.findByRole('button', { name: 'Any X2D' })).toHaveClass('border-bambu-green');
      expect(screen.queryByRole('button', { name: 'Any A1M' })).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: null, target_model: 'X2D' });
    });

    it('updates the library-file model assignment when sliced metadata loads after printers', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/library/files/:id', async () => {
          await new Promise((resolve) => setTimeout(resolve, 100));
          return HttpResponse.json({ sliced_for_model: 'X2D' });
        }),
        http.get('/api/v1/library/files/:id/plates', () => {
          return HttpResponse.json({ is_multi_plate: false, plates: [] });
        }),
        http.get('/api/v1/library/files/:id/filament-requirements', () => {
          return HttpResponse.json({ file_id: 5, filename: 'benchy.gcode.3mf', filaments: [] });
        }),
        http.get('/api/v1/printers/', () => HttpResponse.json([
          ...mockPrinters,
          { id: 4, name: 'X2D', model: 'X2D', ip_address: '192.168.1.103', enabled: true, is_active: true },
        ])),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          libraryFileId={5}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();
      expect(await screen.findByRole('button', { name: 'Any X2D' })).toHaveClass('border-bambu-green');
      expect(screen.queryByRole('button', { name: 'Any A1M' })).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: null, target_model: 'X2D', library_file_id: 5 });
    });

    it('falls back to specific-printer assignment when printer models are unknown', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/printers/', () => HttpResponse.json([
          { ...mockPrinters[0], model: null },
        ])),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      const printer = await screen.findByRole('button', { name: /X1 Carbon/ });
      await user.click(printer);
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: 1, target_model: null });
    });

    it('keeps direct-print flows assigned to their preselected printer', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: 1, target_model: null });
    });

    it('allows direct-print flows to switch to another specific printer', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: /^P1S/ }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: 2, target_model: null });
    });

    it('allows direct-print flows to switch to any matching machine', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      const user = userEvent.setup();
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Any A1M' }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: null, target_model: 'A1M' });
    });

    it('has print button', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      // Get the submit button specifically (not printer selection buttons)
      const submitButton = screen.getByRole('button', { name: /^print$/i });
      expect(submitButton).toBeInTheDocument();
    });

    it('has cancel button', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      expect(screen.getByRole('button', { name: /cancel/i })).toBeInTheDocument();
    });

    it('calls onClose when cancel is clicked', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(screen.getByRole('button', { name: /cancel/i }));

      expect(mockOnClose).toHaveBeenCalled();
    });

    it('print button is disabled until printer is selected', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      // Get the submit button specifically (not printer selection buttons)
      const printButton = screen.getByRole('button', { name: /^print$/i });
      expect(printButton).toBeDisabled();
    });

    it('shows no printers message when none active', async () => {
      server.use(
        http.get('/api/v1/printers/', () => {
          return HttpResponse.json([]);
        })
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await waitFor(() => {
        expect(screen.getByText('No active printers available')).toBeInTheDocument();
      });
    });

    it('keeps print modal option sections collapsed for direct printer-page prints', async () => {
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await waitFor(() => {
        expect(screen.getByRole('button', { name: 'Print Options' })).toHaveAttribute('aria-expanded', 'false');
      });
      expect(screen.getByRole('button', { name: /Filament Mapping/i })).toHaveAttribute('aria-expanded', 'false');
      expect(screen.getByRole('button', { name: /Queue options/i })).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByText('Auto-level bed before print')).not.toBeInTheDocument();
    });

    it('keeps model filament controls collapsed until they are needed', async () => {
      let filamentRequirementsRequested = false;
      server.use(
        http.get('/api/v1/archives/:id/plates', () =>
          HttpResponse.json({ is_multi_plate: false, plates: [] }),
        ),
        http.get('/api/v1/archives/:id/filament-requirements', () => {
          filamentRequirementsRequested = true;
          return HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 },
            ],
          });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={99}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Any A1M' }));
      await waitFor(() => expect(filamentRequirementsRequested).toBe(true));

      const filamentOptions = await screen.findByRole('button', { name: 'Filament Requirements' });
      expect(filamentOptions).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByRole('checkbox', { name: /Match Colour/i })).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Filament to use for PLA/i)).not.toBeInTheDocument();

      await user.click(filamentOptions);

      expect(filamentOptions).toHaveAttribute('aria-expanded', 'true');
      expect(screen.getByRole('checkbox', { name: /Match Colour: PLA/i })).toBeChecked();
      expect(await screen.findByLabelText(/Filament to use for PLA/i)).toBeInTheDocument();
      // The checks are per slot; there is no job-wide switch.
      expect(screen.queryByRole('switch', { name: /match colou?r/i })).not.toBeInTheDocument();
    });

    it('queues a postponed print with the selected UTC start time', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />,
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      const dateInput = screen.getByLabelText('Do not start before') as HTMLInputElement;
      const timeInput = screen.getByLabelText('Postpone time') as HTMLInputElement;
      await waitFor(() => expect(dateInput.value).not.toBe(''));
      const date = parseDateInput(dateInput.value, 'system')!;
      const time = parseTimeInput(timeInput.value)!;
      date.setHours(time.hours, time.minutes, 0, 0);

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.scheduled_time).toBe(date.toISOString());
    });

    it('queues a postponed model-assigned print with its target model', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      await user.click(await screen.findByRole('button', { name: 'Any A1M' }));
      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ target_model: 'A1M' });
      expect(capturedBody?.scheduled_time).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00\.000Z$/);
    });

    it('persists model filament overrides and the colour-match policy', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      let availableRequest: URL | null = null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json({
          filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 }],
        })),
        http.get('/api/v1/printers/available-filaments', ({ request }) => {
          availableRequest = new URL(request.url);
          return HttpResponse.json([
          {
            type: 'PLA', color: '#00FF00', tray_info_idx: '1', tray_sub_brands: 'PLA Basic', extruder_id: null,
            label: 'Bambu PLA Basic Green', series: 'Bambu PLA Basic', colour_name: 'Green', eligible_slot_ids: [1],
          },
        ]);
        }),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      await user.click(await screen.findByRole('button', { name: 'Any A1M' }));
      await user.click(await screen.findByRole('button', { name: 'Filament Requirements' }));
      await user.click(screen.getByRole('checkbox', { name: /Match Colour: PLA/i }));
      await user.click(await screen.findByRole('button', { name: /Filament to use for PLA/i }));
      await user.click(await screen.findByRole('option', { name: 'Bambu PLA Basic Green' }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      // The backend is asked about the job's slots so it can say which filaments each may be offered.
      expect(availableRequest!.searchParams.getAll('slot')).toEqual(['1:PLA']);
      expect(capturedBody).not.toHaveProperty('force_color_match');
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({
          slot_id: 1, type: 'PLA', color: '#00FF00', tray_info_idx: '1', force_color_match: false, force_series_match: true,
        }),
      ]);
      // The client names no colour: the queue stores no colour name from it.
      expect((capturedBody?.filament_overrides as Array<Record<string, unknown>>)[0]).not.toHaveProperty('color_name');
    });

    it('keeps the series ID of a stored model override when the job is edited and saved', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json({
          filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 }],
        })),
        http.patch('/api/v1/queue/:id', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Benchy"
          queueItem={createMockQueueItem({
            printer_id: null,
            target_model: 'A1M',
            filament_overrides: [{ slot_id: 1, type: 'PLA', color: '#00FF00', tray_info_idx: 'GFA01' }],
          })}
          onClose={mockOnClose}
        />,
      );

      await screen.findByRole('button', { name: 'Filament Requirements' });
      await user.click(screen.getByRole('button', { name: /save/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({ slot_id: 1, color: '#00FF00', tray_info_idx: 'GFA01' }),
      ]);
    });

    it('keeps a chosen filament with no series as one when the job is saved again', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json({
          filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 }],
        })),
        http.patch('/api/v1/queue/:id', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Benchy"
          queueItem={createMockQueueItem({
            printer_id: null,
            target_model: 'A1M',
            filament_overrides: [{ slot_id: 1, type: 'PLA', color: '#00FF00', tray_info_idx: '' }],
          })}
          onClose={mockOnClose}
        />,
      );

      await screen.findByRole('button', { name: 'Filament Requirements' });
      await user.click(screen.getByRole('button', { name: /save/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({ slot_id: 1, color: '#00FF00', tray_info_idx: '' }),
      ]);
    });

    it('keeps the original model filament profile as an exact-match wait requirement', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json({
          filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 }],
        })),
        http.get('/api/v1/printers/available-filaments', () => HttpResponse.json([
          {
            type: 'PLA', color: '#00FF00', tray_info_idx: '1', tray_sub_brands: 'PLA Basic', extruder_id: null,
            label: 'Bambu PLA Basic Green', series: 'Bambu PLA Basic', colour_name: 'Green', eligible_slot_ids: [1],
          },
        ])),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} />);

      await user.click(await screen.findByRole('button', { name: 'Any A1M' }));
      await user.click(await screen.findByRole('button', { name: 'Filament Requirements' }));
      const profile = await screen.findByRole('button', { name: /Filament to use for PLA/i });
      await user.click(profile);
      await user.click(await screen.findByRole('option', { name: 'Bambu PLA Basic Green' }));
      await user.click(profile);
      await user.click(await screen.findByRole('option', { name: 'Use Sliced Filament' }));
      expect(profile).toHaveTextContent('Use Sliced Filament');

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).not.toHaveProperty('force_color_match');
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({
          slot_id: 1, type: 'PLA', color: '#FF0000', force_color_match: true, force_series_match: true,
        }),
      ]);
    });

    it('queues printer-targeted jobs with force colour matching enabled by default', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      // One row per sliced filament; both checks are on by default.
      expect(await screen.findByRole('checkbox', { name: 'Match Series: PLA' })).toBeChecked();
      expect(screen.getByRole('checkbox', { name: 'Match Colour: PLA' })).toBeChecked();
      // App-styled (not the bare OS control): the accent class is how the app
      // colours native checkboxes.
      expect(screen.getByRole('checkbox', { name: 'Match Series: PLA' })).toHaveClass('accent-bambu-green');
      expect(screen.getByRole('checkbox', { name: 'Match Colour: PLA' })).toHaveClass('accent-bambu-green');
      expect(screen.queryByLabelText(/^Match colour$/)).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.printer_id).toBe(1);
      expect(capturedBody).not.toHaveProperty('force_color_match');
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({
          slot_id: 1,
          type: 'PLA',
          color: '#FF0000',
          force_color_match: true,
          force_series_match: true,
        }),
      ]);
    });

    it('uses the sliced profile by default so specific-printer jobs can wait for loading', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
        http.get('/api/v1/printers/:id/status', () =>
          HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [{ id: 0, tray: [{ id: 0, tray_type: 'PLA', tray_color: '00FF00FF', tray_sub_brands: 'PLA Basic' }] }],
            vt_tray: [],
          }),
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      const profile = await screen.findByRole('combobox', { name: /Filament to use for PLA/i });
      expect(profile).toHaveTextContent('Use Sliced Filament');

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).not.toHaveProperty('ams_mapping');
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({
          slot_id: 1, type: 'PLA', color: '#FF0000', force_color_match: true, force_series_match: true,
        }),
      ]);
    });

    it('preserves an explicit per-slot force colour opt-out', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      const matchColour = await screen.findByRole('checkbox', { name: 'Match Colour: PLA' });
      await user.click(matchColour);
      expect(matchColour).not.toBeChecked();
      expect(screen.getByRole('checkbox', { name: 'Match Series: PLA' })).toBeChecked();
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({ slot_id: 1, force_color_match: false, force_series_match: true }),
      ]);
    });

    it('persists a manually selected printer filament as the enforced profile', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        offersTrays(matchTray(0, 'PLA Basic Black', '#000000'), matchTray(1, 'PLA Matte White')),
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#000000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
        http.get('/api/v1/printers/:id/status', () =>
          HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [
              {
                id: 0,
                tray: [
                  { id: 0, tray_type: 'PLA', tray_color: '000000FF', tray_sub_brands: 'PLA Basic' },
                  { id: 1, tray_type: 'PLA', tray_color: 'FFFFFFFF', tray_sub_brands: 'PLA Matte' },
                ],
              },
            ],
            vt_tray: [],
          }),
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      const mappingSelect = await waitFor(() => {
        const select = screen
          .getAllByRole('combobox')
          .find((candidate) => candidate.querySelector('option[value="1"]'));
        expect(select).toBeDefined();
        return select!;
      });
      fireEvent.change(mappingSelect, { target: { value: '1' } });
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({
          slot_id: 1,
          type: 'PLA',
          color: '#FFFFFF',
          // A pin is always honoured, so the slot's real checks go with it.
          force_color_match: true,
          force_series_match: true,
          pinned_tray_id: 1,
        }),
      ]);
      expect(capturedBody).not.toHaveProperty('ams_mapping');
    });

    it('clears a printer-specific filament profile when switching printers', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        offersTrays(matchTray(0, 'PLA Basic Black', '#000000'), matchTray(1, 'PLA Matte White')),
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#000000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
        http.get('/api/v1/printers/:id/status', () =>
          HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [
              {
                id: 0,
                tray: [
                  { id: 0, tray_type: 'PLA', tray_color: '000000FF', tray_sub_brands: 'PLA Basic' },
                  { id: 1, tray_type: 'PLA', tray_color: 'FFFFFFFF', tray_sub_brands: 'PLA Matte' },
                ],
              },
            ],
            vt_tray: [],
          }),
        ),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      const mappingSelect = await waitFor(() => {
        const select = screen
          .getAllByRole('combobox')
          .find((candidate) => candidate.querySelector('option[value="1"]'));
        expect(select).toBeDefined();
        return select!;
      });
      fireEvent.change(mappingSelect, { target: { value: '1' } });

      await user.click(await screen.findByRole('button', { name: /^P1S/ }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.printer_id).toBe(2);
      expect(capturedBody).not.toHaveProperty('ams_mapping');
      expect(capturedBody?.filament_overrides).toEqual([
        expect.objectContaining({
          slot_id: 1,
          type: 'PLA',
          color: '#000000',
          force_color_match: true,
        }),
      ]);
    });
  });

  describe('create mode', () => {
    it('renders the modal title', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('heading', { name: 'Print' })).toBeInTheDocument();
    });

    it('shows archive name', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      expect(screen.getByText('Test Print')).toBeInTheDocument();
    });

    it('shows add button', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('button', { name: /^print$/i })).toBeInTheDocument();
    });

    it('shows cancel button', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('button', { name: /cancel/i })).toBeInTheDocument();
    });

    it('shows queue insertion controls', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByRole('checkbox', { name: /insert at top of queue/i })).toBeInTheDocument();
    });

    it('defaults heat soak off, shows bed-only guidance, and submits explicit settings', async () => {
      let body: Record<string, unknown> | undefined;
      server.use(http.post('/api/v1/queue/', async ({ request }) => {
        body = await request.json() as Record<string, unknown>;
        return HttpResponse.json({ id: 1, status: 'pending' });
      }));
      const user = userEvent.setup();
      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" initialSelectedPrinterIds={[1]} onClose={mockOnClose} />);
      await user.click(screen.getByRole('button', { name: /queue options/i }));
      const toggle = screen.getByRole('checkbox', { name: 'Chamber heat-soak' });
      expect(toggle).not.toBeChecked();
      expect(screen.queryByRole('spinbutton', { name: 'Target temperature (°C)' })).not.toBeInTheDocument();
      await user.click(toggle);
      const temperature = screen.getByRole('spinbutton', { name: 'Target temperature (°C)' });
      const duration = screen.getByRole('spinbutton', { name: 'Soak duration (minutes)' });
      expect(temperature).toHaveValue(60);
      expect(duration).toHaveValue(30);
      const chamberGroup = toggle.closest('label')?.parentElement;
      expect(chamberGroup).not.toBeNull();
      expect(chamberGroup).toContainElement(temperature);
      expect(chamberGroup).toContainElement(duration);
      expect(screen.getByText(/Chamber Heater not available on this machine/)).toBeInTheDocument();
      fireEvent.change(temperature, { target: { value: '55' } });
      fireEvent.change(duration, { target: { value: '15' } });
      await user.click(screen.getByRole('button', { name: /^print$/i }));
      await waitFor(() => expect(body).toMatchObject({ chamber_heat_soak: true, heat_soak_temperature: 55, heat_soak_minutes: 15 }));
    });

    it('restores heat-soak settings when editing and rejects invalid ranges', async () => {
      const user = userEvent.setup();
      render(<PrintModal mode="edit-queue-item" archiveName="Benchy" queueItem={createMockQueueItem({ chamber_heat_soak: true, heat_soak_temperature: 50, heat_soak_minutes: 10 })} onClose={mockOnClose} />);
      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByRole('checkbox', { name: 'Chamber heat-soak' })).toBeChecked();
      const temperature = screen.getByRole('spinbutton', { name: 'Target temperature (°C)' });
      expect(temperature).toHaveValue(50);
      expect(screen.getByRole('spinbutton', { name: 'Soak duration (minutes)' })).toHaveValue(10);
      fireEvent.change(temperature, { target: { value: '61' } });
      expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
      fireEvent.change(temperature, { target: { value: '' } });
      expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
      fireEvent.change(temperature, { target: { value: '60' } });
      fireEvent.change(screen.getByRole('spinbutton', { name: 'Soak duration (minutes)' }), { target: { value: '0' } });
      expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
    });

    it('offers an ungated wait-for-drying policy and defaults it off', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      const waitForDrying = screen.getByRole('checkbox', { name: 'Wait for drying to complete' });
      expect(waitForDrying).toBeInTheDocument();
      expect(waitForDrying).not.toBeChecked();
    });

    it('submits the wait-for-drying queue policy', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Wait for drying to complete' }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.wait_for_drying_complete).toBe(true);
    });

    it('uses a native time picker with a quarter-hour default when postponing a print', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      const postponePrint = screen.getByRole('checkbox', { name: 'Postpone print' });
      await user.click(postponePrint);
      expect(screen.getByText('Do not start before')).toBeInTheDocument();
      expect(postponePrint.closest('label')?.nextElementSibling).toHaveTextContent('Do not start before');
      const timePicker = screen.getByLabelText('Postpone time');
      expect(timePicker).toHaveAttribute('type', 'time');
      expect(timePicker).toHaveAttribute('step', '60');
      expect((timePicker as HTMLInputElement).value).toMatch(/^\d{2}:(00|15|30|45)$/);
      const calendarTrigger = screen.getByTitle('Open calendar');
      await user.click(calendarTrigger);
      const datePicker = screen.getByRole('dialog', { name: 'Choose date' });
      expect(datePicker).toBeInTheDocument();
      expect(datePicker).toHaveClass('bottom-full', 'z-50');
      expect(within(datePicker).getByRole('grid', { name: 'Choose date' })).toBeInTheDocument();
      expect(within(datePicker).getAllByRole('columnheader')).toHaveLength(7);
      const previousMonth = within(datePicker).getByRole('button', { name: 'Previous month' });
      expect(previousMonth).toBeInTheDocument();
      expect(within(datePicker).getByRole('button', { name: 'Next month' })).toBeInTheDocument();
      expect(previousMonth).toHaveFocus();
      const save = within(datePicker).getByRole('button', { name: 'Save' });
      save.focus();
      await user.tab();
      expect(previousMonth).toHaveFocus();
      await user.tab({ shift: true });
      expect(save).toHaveFocus();
      await user.keyboard('{Escape}');
      expect(screen.queryByRole('dialog', { name: 'Choose date' })).not.toBeInTheDocument();
      expect(calendarTrigger).toHaveFocus();
    });

    it('browses months in the postpone calendar and cancels without changing the date', async () => {
      const user = userEvent.setup();
      render(<PrintModal mode="create" archiveId={1} archiveName="Test Print" onClose={mockOnClose} />);

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      const dateInput = screen.getByLabelText('Do not start before') as HTMLInputElement;
      const initialDate = dateInput.value;
      await user.click(screen.getByTitle('Open calendar'));
      const calendar = screen.getByRole('dialog', { name: 'Choose date' });
      const month = () => within(calendar).getByText(/^\p{L}+ \d{4}$/u).textContent;
      const initialMonth = month();

      await user.click(within(calendar).getByRole('button', { name: 'Next month' }));
      expect(month()).not.toBe(initialMonth);
      await user.click(within(calendar).getByRole('button', { name: 'Previous month' }));
      expect(month()).toBe(initialMonth);
      await user.click(within(calendar).getByRole('button', { name: 'Cancel' }));

      expect(screen.queryByRole('dialog', { name: 'Choose date' })).not.toBeInTheDocument();
      expect(dateInput.value).toBe(initialDate);
    });

    it('applies a date selected in the postpone calendar', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      const dateInput = screen.getByLabelText('Do not start before') as HTMLInputElement;
      await waitFor(() => expect(dateInput.value).not.toBe(''));
      const selectedDay = String(parseDateInput(dateInput.value, 'system')!.getDate());

      await user.click(screen.getByTitle('Open calendar'));
      const datePicker = screen.getByRole('dialog', { name: 'Choose date' });
      const selectedDayButton = within(datePicker).getAllByRole('button').find((button) => button.textContent === selectedDay);
      expect(selectedDayButton).toBeDefined();
      await user.click(selectedDayButton!);
      await user.click(within(datePicker).getByRole('button', { name: 'Save' }));

      expect(screen.queryByRole('dialog', { name: 'Choose date' })).not.toBeInTheDocument();
      expect(dateInput).not.toHaveValue('');
    });

    it('prevents a postponed print from using a past start time', async () => {
      // Pin the clock to midday: the default date rolls to tomorrow late in
      // the evening, which makes 00:00 a future time and flaked this test.
      vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 15, 12, 0) });
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      fireEvent.change(screen.getByLabelText('Postpone time'), { target: { value: '00:00' } });

      try {
        expect(screen.getByText('Choose a future date and time')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();
      } finally {
        vi.useRealTimers();
      }
    });

    it('clears the scheduled value when the postpone date becomes invalid', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      const dateInput = screen.getByLabelText('Do not start before');
      expect(dateInput).not.toHaveValue('');

      await user.clear(dateInput);

      expect(screen.getByText('Please enter a valid date and time')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^print$/i })).toBeDisabled();
    });

    it('allows a postponed print more than six months away', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      const dateInput = screen.getByLabelText('Do not start before');
      await waitFor(() => expect(dateInput).not.toHaveValue(''));
      const longFutureDate = new Date(2099, 11, 31, 9, 30, 0, 0);
      fireEvent.change(dateInput, { target: { value: formatDateInput(longFutureDate, 'system') } });
      fireEvent.change(screen.getByLabelText('Postpone time'), { target: { value: '09:30' } });

      expect(screen.queryByText('Choose a date within six months')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^print$/i })).toBeEnabled();
    });

    it('only shows power off when the selected printer has a smart socket', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.queryByText(/power off/i)).not.toBeInTheDocument();
    });

    it('shows power off for a selected printer with a smart socket', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await waitFor(() => {
        expect(screen.getByText(/power off/i)).toBeInTheDocument();
      });
    });

    it('removes the queue, ASAP, and schedule switcher', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      expect(screen.queryByRole('button', { name: /^(asap|queue|schedule)$/i })).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByRole('checkbox', { name: /insert at top of queue/i })).not.toBeChecked();
    });

    it('calls onClose when cancel is clicked', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /cancel/i }));

      expect(mockOnClose).toHaveBeenCalled();
    });
  });

  describe('edit-queue-item mode', () => {
    const queuedItem = {
      id: 1, printer_id: null, target_model: 'P1S', archive_id: null, library_file_id: 5, position: 1,
      status: 'pending', sliced_for_model: 'P1S',
    } as unknown as PrintQueueItem;

    it('can still edit a job whose library file is in the trash', async () => {
      server.use(http.get('/api/v1/library/files/:id', () => new HttpResponse(null, { status: 404 })));

      render(<PrintModal mode="edit-queue-item" libraryFileId={5} queueItem={queuedItem} archiveName="Benchy" onClose={mockOnClose} />);

      await waitFor(() => expect(screen.getByRole('button', { name: /save/i })).toBeEnabled());
      expect(screen.queryByText(/could not read which printer/i)).not.toBeInTheDocument();
    });

    it('drops a saved model when no printer can run the file', async () => {
      render(
        <PrintModal
          mode="edit-queue-item"
          libraryFileId={5}
          queueItem={{ ...queuedItem, target_model: 'X1C', sliced_for_model: 'H2S' }}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      expect(await screen.findByRole('button', { name: 'Any H2S' })).toBeInTheDocument();
      expect(screen.getByText(/no active printer can run it/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
    });

    it('replaces a saved model the file cannot run on', async () => {
      render(
        <PrintModal
          mode="edit-queue-item"
          libraryFileId={5}
          queueItem={{ ...queuedItem, target_model: 'X1C', sliced_for_model: 'A1M' }}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      expect(await screen.findByRole('button', { name: 'Any A1M' })).toHaveClass('border-bambu-green');
    });

    it('renders the modal title', () => {
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      expect(screen.getByText('Edit Queue Item')).toBeInTheDocument();
    });

    it('shows save button', () => {
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('button', { name: /save/i })).toBeInTheDocument();
    });

    it('preserves a long-future scheduled time when saving an existing queue item', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.patch('/api/v1/queue/:id', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();
      const scheduledTime = new Date(2099, 11, 31, 9, 30, 0, 0);
      const item = createMockQueueItem({ scheduled_time: scheduledTime.toISOString() });

      render(<PrintModal mode="edit-queue-item" archiveId={1} archiveName="Test Print" queueItem={item} onClose={mockOnClose} />);

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByRole('checkbox', { name: 'Postpone print' })).toBeChecked();
      await user.click(screen.getByRole('button', { name: /^save$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: 1, target_model: null });
      expect(capturedBody?.scheduled_time).toBe(scheduledTime.toISOString());
    });

    it('preserves an existing model assignment when editing a queue item', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.patch('/api/v1/queue/:id', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();
      const item = createMockQueueItem({ printer_id: null, target_model: 'P1S', target_location: null });

      render(<PrintModal mode="edit-queue-item" archiveId={1} archiveName="Test Print" queueItem={item} onClose={mockOnClose} />);

      await user.click(screen.getByRole('button', { name: /^save$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody).toMatchObject({ printer_id: null, target_model: 'P1S' });
    });

    it('clears a scheduled time when postponing is disabled during edit', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.patch('/api/v1/queue/:id', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      const user = userEvent.setup();
      const scheduledTime = new Date(2099, 11, 31, 9, 30, 0, 0);
      const item = createMockQueueItem({ scheduled_time: scheduledTime.toISOString() });

      render(<PrintModal mode="edit-queue-item" archiveId={1} archiveName="Test Print" queueItem={item} onClose={mockOnClose} />);

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: 'Postpone print' }));
      await user.click(screen.getByRole('button', { name: /^save$/i }));

      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody?.scheduled_time).toBeNull();
    });

    it('shows cancel button', () => {
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      expect(screen.getByRole('button', { name: /cancel/i })).toBeInTheDocument();
    });

    it('shows print options toggle', () => {
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      expect(screen.getByText('Print Options')).toBeInTheDocument();
    });

    it('shows queue insertion controls', async () => {
      const user = userEvent.setup();
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByRole('checkbox', { name: /insert at top of queue/i })).toBeInTheDocument();
    });

    it('shows power off option', async () => {
      const user = userEvent.setup();
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByText(/power off/i)).toBeInTheDocument();
    });

    it('calls onClose when cancel button is clicked', async () => {
      const user = userEvent.setup();
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      const cancelButton = screen.getByRole('button', { name: /cancel/i });
      await user.click(cancelButton);

      expect(mockOnClose).toHaveBeenCalled();
    });

    it('shows printer selector for single selection', async () => {
      const item = createMockQueueItem();

      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Test Print"
          queueItem={item}
          onClose={mockOnClose}
        />
      );

      // PrinterSelector shows printer names directly
      await waitFor(() => {
        expect(screen.getByText('P1S')).toBeInTheDocument();
      });
    });

    describe('retargeting (#184)', () => {
      const capturePatch = () => {
        const captured: { body: Record<string, unknown> | null } = { body: null };
        server.use(
          http.patch('/api/v1/queue/:id', async ({ request }) => {
            captured.body = (await request.json()) as Record<string, unknown>;
            return HttpResponse.json({ id: 1, status: 'pending' });
          }),
        );
        return captured;
      };

      const renderEdit = (item: PrintQueueItem, onClose = mockOnClose) =>
        render(
          <PrintModal
            mode="edit-queue-item"
            archiveId={1}
            archiveName="Test Print"
            queueItem={item}
            onClose={onClose}
          />,
        );

      it('moves a specific-printer item to any printer of a model', async () => {
        const captured = capturePatch();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: 1 }));

        await user.click(await screen.findByRole('button', { name: /^any /i }));
        await user.click(await screen.findByRole('combobox', { name: /target model/i }));
        await user.click(await screen.findByRole('option', { name: 'P1S' }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body).toMatchObject({ printer_id: null, target_model: 'P1S' });
      });

      it('moves a model-based item to a specific printer', async () => {
        const captured = capturePatch();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: 'Workshop' }));

        await user.click(await screen.findByRole('button', { name: /specific printer/i }));
        await user.click(await screen.findByRole('button', { name: /P1S/ }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body).toMatchObject({ printer_id: 2, target_model: null, target_location: null });
      });

      it('keeps the saved target model when the sliced model loads afterwards', async () => {
        server.use(
          http.get('/api/v1/archives/:id', () => HttpResponse.json({ id: 1, sliced_for_model: 'P1S' })),
        );
        const captured = capturePatch();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C' }));

        await screen.findByRole('button', { name: /any x1c/i });
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body).toMatchObject({ target_model: 'X1C' });
      });

      it('lists an inactive original printer but does not offer its model as a target', async () => {
        server.use(
          http.get('/api/v1/printers/', () => HttpResponse.json([
            ...mockPrinters,
            { id: 4, name: 'Old H2D', model: 'H2D', ip_address: '192.168.1.104', enabled: true, is_active: false },
          ])),
        );
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: 4 }));

        expect(await screen.findByText('Old H2D')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /^any /i }));
        await user.click(await screen.findByRole('combobox', { name: /target model/i }));
        expect(await screen.findByRole('option', { name: 'P1S' })).toBeInTheDocument();
        expect(screen.queryByRole('option', { name: 'H2D' })).not.toBeInTheDocument();
      });

      it('keeps print options visible while no printer is selected', async () => {
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C' }));

        await user.click(await screen.findByRole('button', { name: /specific printer/i }));

        expect(screen.getByText(/select at least one printer/i)).toBeInTheDocument();
        expect(screen.getByText(/print options/i)).toBeInTheDocument();
      });

      it('warns about insufficient filament when saving, as creating does', async () => {
        server.use(
          offersTrays(matchTray(0, 'PLA Basic Red', '#FF0000')),
          http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json({
            filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 100, used_meters: 30 }],
          })),
          http.get('/api/v1/printers/:id/status', () => HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [{ id: 0, tray: [
              { id: 0, tray_type: 'PLA', tray_color: 'FF0000FF', remain: 5 },
              { id: 1, tray_type: 'PETG', tray_color: '000000FF', remain: 80 },
            ] }],
            vt_tray: [],
          })),
          http.get('/api/v1/inventory/assignments', () => {
            assignmentRequests += 1;
            return HttpResponse.json([
              { id: 1, printer_id: 1, ams_id: 0, tray_id: 0, spool_id: 1, spool: { id: 1, label_weight: 1000, weight_used: 950 } },
            ]);
          }),
        );
        let assignmentRequests = 0;
        const captured = capturePatch();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: 1 }));

        // The modal and the mapping panel each load spool assignments. Picking
        // the tray by its remaining weight proves printer status and spool data
        // have both arrived before saving.
        await waitFor(() => expect(assignmentRequests).toBeGreaterThanOrEqual(2));
        await user.click(await screen.findByRole('button', { name: /filament mapping/i }));
        const picker = await screen.findByRole('combobox', { name: /Filament to use for PLA/i });
        // The picker is disabled until the backend has listed the trays it may offer.
        await waitFor(() => expect(picker).toBeEnabled());
        await user.click(picker);
        await user.click(await screen.findByRole('option', { name: /50g left/i }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        expect(await screen.findByText('Not enough filament')).toBeInTheDocument();
        expect(captured.body).toBeNull();

        // Print Anyway must reach the saved item, or the scheduler re-holds it.
        await user.click(screen.getByRole('button', { name: /print anyway/i }));
        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body).toMatchObject({ skip_filament_check: true });
      });

      it('edits one item: picking another printer replaces the selection and creates no jobs', async () => {
        const captured = capturePatch();
        let created = 0;
        server.use(
          http.post('/api/v1/queue/', () => {
            created += 1;
            return HttpResponse.json({ id: 2, status: 'pending' });
          }),
        );
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({ printer_id: 1 }));

        await user.click(await screen.findByRole('button', { name: /P1S/ }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body).toMatchObject({ printer_id: 2 });
        expect(created).toBe(0);
        expect(screen.queryByText(/select all/i)).not.toBeInTheDocument();
      });

      describe('target location', () => {
        beforeEach(() => {
          server.use(
            http.get('/api/v1/printers/', () => HttpResponse.json([
              { ...mockPrinters[0], location: 'Workshop' },
              { ...mockPrinters[1], location: 'Office' },
              mockPrinters[2],
            ])),
          );
        });

        it('clears the location when switching assignment mode', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: 'Workshop' }));

          // Back to "Any" lands on the default model (A1M), which has no
          // printer in the Workshop — the old location must not come along.
          await user.click(await screen.findByRole('button', { name: /specific printer/i }));
          await user.click(screen.getByRole('button', { name: /^any /i }));
          await user.click(screen.getByRole('button', { name: /save/i }));

          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'A1M', target_location: null });
        });

        it('drops a saved location that no printer of the target model is in', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'P1S', target_location: 'Workshop' }));

          await screen.findByRole('button', { name: /any p1s/i });
          await user.click(screen.getByRole('button', { name: /save/i }));

          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'P1S', target_location: null });
        });

        it('keeps a saved location that is still valid', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: 'Workshop' }));

          await screen.findByRole('button', { name: /any x1c/i });
          await user.click(screen.getByRole('button', { name: /save/i }));

          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'X1C', target_location: 'Workshop' });
        });

        const openQueueOptions = (user: ReturnType<typeof userEvent.setup>) =>
          user.click(screen.getByRole('button', { name: /queue options/i }));

        it('offers the location filter as a toggle under queue options, not above them', async () => {
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: null }));

          await screen.findByRole('button', { name: /any x1c/i });
          // Nothing location-related sits above the collapsed queue options.
          expect(screen.queryByText(/any location/i)).not.toBeInTheDocument();
          expect(screen.queryByRole('checkbox', { name: /location filter/i })).not.toBeInTheDocument();

          await openQueueOptions(user);
          expect(screen.getByRole('checkbox', { name: /location filter/i })).not.toBeChecked();
          expect(screen.queryByLabelText(/^location$/i)).not.toBeInTheDocument();
        });

        it('keeps the postpone fields directly below their toggle, above the location filter (#490)', async () => {
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: null }));

          await screen.findByRole('button', { name: /any x1c/i });
          await openQueueOptions(user);
          const postpone = screen.getByRole('checkbox', { name: 'Postpone print' });
          await user.click(postpone);

          expect(screen.getByRole('checkbox', { name: /location filter/i })).toBeInTheDocument();
          expect(postpone.closest('label')?.nextElementSibling).toHaveTextContent('Do not start before');
        });

        it('expands to "Any location" when switched on, and saves a chosen location', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: null }));

          await screen.findByRole('button', { name: /any x1c/i });
          await openQueueOptions(user);
          await user.click(screen.getByRole('checkbox', { name: /location filter/i }));
          // Switching on does not restrict the job by itself.
          expect(screen.getByRole('combobox', { name: /^location/i })).toHaveTextContent(/any location/i);

          await user.click(screen.getByRole('combobox', { name: /^location/i }));
          await user.click(screen.getByRole('option', { name: 'Workshop' }));
          await user.click(screen.getByRole('button', { name: /save/i }));
          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'X1C', target_location: 'Workshop' });
        });

        it('saves any location when switched on but no location is chosen', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: null }));

          await screen.findByRole('button', { name: /any x1c/i });
          await openQueueOptions(user);
          await user.click(screen.getByRole('checkbox', { name: /location filter/i }));
          await user.click(screen.getByRole('button', { name: /save/i }));
          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'X1C', target_location: null });
        });

        it('switches to a second location', async () => {
          server.use(
            http.get('/api/v1/printers/', () => HttpResponse.json([
              { ...mockPrinters[0], location: 'Workshop' },
              { ...mockPrinters[0], id: 4, name: 'X1 Carbon 2', location: 'Office' },
              mockPrinters[2],
            ])),
          );
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: 'Workshop' }));

          await screen.findByRole('button', { name: /any x1c/i });
          // A saved location opens queue options so the filter is not hidden.
          await user.click(await screen.findByRole('combobox', { name: /^location/i }));
          await user.click(screen.getByRole('option', { name: 'Office' }));
          await user.click(screen.getByRole('button', { name: /save/i }));
          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'X1C', target_location: 'Office' });
        });

        it('clears the location when the toggle is switched off', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: 'Workshop' }));

          await screen.findByRole('button', { name: /any x1c/i });
          const toggle = await screen.findByRole('checkbox', { name: /location filter/i });
          expect(toggle).toBeChecked();
          await user.click(toggle);
          expect(screen.queryByLabelText(/^location$/i)).not.toBeInTheDocument();

          await user.click(screen.getByRole('button', { name: /save/i }));
          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_model: 'X1C', target_location: null });
        });

        it('keeps the filter open on any location when a model change drops the location', async () => {
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: 'Workshop' }));

          await screen.findByRole('button', { name: /any x1c/i });
          await screen.findByRole('checkbox', { name: /location filter/i });
          await user.click(screen.getByRole('combobox', { name: /target model/i }));
          await user.click(screen.getByRole('option', { name: 'P1S' }));

          // P1S has a printer in Office only, so Workshop is dropped but the filter stays on.
          expect(await screen.findByRole('combobox', { name: /^location/i })).toHaveTextContent(/any location/i);
          expect(screen.getByRole('checkbox', { name: /location filter/i })).toBeChecked();
        });

        it('does not bring the toggle back switched on after its row was hidden', async () => {
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'X1C', target_location: null }));

          await screen.findByRole('button', { name: /any x1c/i });
          await openQueueOptions(user);
          await user.click(screen.getByRole('checkbox', { name: /location filter/i }));
          expect(screen.getByRole('combobox', { name: /^location/i })).toBeInTheDocument();

          // A1M has no locations, so the row is hidden; X1C then shows it again.
          await user.click(screen.getByRole('combobox', { name: /target model/i }));
          await user.click(screen.getByRole('option', { name: 'A1M' }));
          expect(screen.queryByRole('checkbox', { name: /location filter/i })).not.toBeInTheDocument();
          await user.click(screen.getByRole('combobox', { name: /target model/i }));
          await user.click(screen.getByRole('option', { name: 'X1C' }));

          expect(await screen.findByRole('checkbox', { name: /location filter/i })).not.toBeChecked();
          expect(screen.queryByRole('combobox', { name: /^location/i })).not.toBeInTheDocument();
        });

        it('drops a stale saved location even when the printer selector is not shown', async () => {
          const captured = capturePatch();
          const user = userEvent.setup();
          // An item with several model variants hides the printer selector entirely.
          renderEdit(createMockQueueItem({
            printer_id: null,
            target_model: 'X1C',
            target_location: 'Garage',
            variants: [
              { library_file_id: 10, filename: 'a.3mf', target_model: 'X1C', position: 0 },
              { library_file_id: 11, filename: 'b.3mf', target_model: 'P1S', position: 1 },
            ],
          }));

          await screen.findByText('a.3mf');
          expect(screen.queryByRole('button', { name: /any x1c/i })).not.toBeInTheDocument();
          await user.click(screen.getByRole('button', { name: /save/i }));
          await waitFor(() => expect(captured.body).not.toBeNull());
          expect(captured.body).toMatchObject({ target_location: null });
        });

        it('hides the toggle when the target model has no locations', async () => {
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: null, target_model: 'A1M', target_location: null }));

          await screen.findByRole('button', { name: /any a1m/i });
          await openQueueOptions(user);
          expect(screen.getByRole('checkbox', { name: /postpone print/i })).toBeInTheDocument();
          expect(screen.queryByRole('checkbox', { name: /location filter/i })).not.toBeInTheDocument();
        });

        it('hides the toggle for a specific printer', async () => {
          const user = userEvent.setup();
          renderEdit(createMockQueueItem({ printer_id: 1, target_model: null, target_location: null }));

          await screen.findByText('X1 Carbon');
          await openQueueOptions(user);
          expect(screen.getByRole('checkbox', { name: /postpone print/i })).toBeInTheDocument();
          expect(screen.queryByRole('checkbox', { name: /location filter/i })).not.toBeInTheDocument();
        });
      });

      it('closes once and shows a single toast after saving', async () => {
        const onClose = vi.fn();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem(), onClose);

        await screen.findByText('X1 Carbon');
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
        expect(await screen.findAllByText('Queue item updated')).toHaveLength(1);
      });
    });
  });

  describe('multi-printer selection', () => {
    it('shows select all button when multiple printers available', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });
    });

    it('shows selected count when multiple printers selected', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      await waitFor(() => {
        expect(screen.getByText(/3 printers selected/)).toBeInTheDocument();
      });
    });

    it('updates button text when multiple printers selected', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^print$/i })).toBeInTheDocument();
      });
    });

    it('says matching is unavailable on each printer when the preview fails, not how many matched', async () => {
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [{ slot_id: 1, type: 'PLA', color: '#000000', used_grams: 10, used_meters: 3 }],
          }),
        ),
        http.get('/api/v1/printers/:id/status', () =>
          HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [{ id: 0, tray: [{ id: 0, tray_type: 'PLA', tray_color: '000000FF', tray_sub_brands: 'PLA Basic' }] }],
            vt_tray: [],
          }),
        ),
        http.post('/api/v1/queue/filament-match', () =>
          HttpResponse.json({ detail: 'Printer status is not available' }, { status: 409 })),
      );
      const user = userEvent.setup();

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} onSuccess={mockOnSuccess} />);

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await user.click((await screen.findByText('X1 Carbon')).closest('button')!);
      await user.click((await screen.findByText('P1S')).closest('button')!);

      expect(await screen.findAllByText('Filament matching unavailable')).toHaveLength(2);
      expect(screen.queryByText(/matched\)/)).not.toBeInTheDocument();
    });

    it('counts a pinned slot as matched only when the preview finds its tray, with no job-wide switch', async () => {
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [{ slot_id: 1, type: 'PLA', color: '#000000', used_grams: 10, used_meters: 3 }],
          }),
        ),
        http.get('/api/v1/printers/:id/status', () =>
          HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [{ id: 0, tray: [
              { id: 0, tray_type: 'PLA', tray_color: '000000FF', tray_sub_brands: 'PLA Basic' },
              { id: 1, tray_type: 'PLA', tray_color: 'FFFFFFFF', tray_sub_brands: 'PLA Matte' },
            ] }],
            vt_tray: [],
          }),
        ),
        // The backend finds no tray, e.g. the pinned tray has gone.
        http.post('/api/v1/queue/filament-match', () =>
          HttpResponse.json({
          slots: [{ slot_id: 1, tray: null, eligible_trays: [matchTray(0, 'PLA Basic Black', '#000000'), matchTray(1, 'PLA Matte White')] }],
          ams_mapping: [-1],
        })),
      );
      const user = userEvent.setup();

      render(<PrintModal mode="create" archiveId={1} archiveName="Benchy" onClose={mockOnClose} onSuccess={mockOnSuccess} />);

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await user.click((await screen.findByText('X1 Carbon')).closest('button')!);
      await user.click((await screen.findByText('P1S')).closest('button')!);
      await user.click((await screen.findAllByLabelText('Customise this printer'))[0]);
      const select = await waitFor(() => {
        const found = screen.getAllByRole('combobox').find((candidate) => candidate.querySelector('option[value="1"]'));
        expect(found).toBeDefined();
        return found!;
      });
      fireEvent.change(select, { target: { value: '1' } });

      await waitFor(() => expect(screen.getAllByText(/matched\)|unavailable/).map((e) => e.textContent)).toEqual(['(0/1 matched)', '(0/1 matched)']));
      expect(screen.getByRole('checkbox', { name: /Match Colour: PLA/i })).toBeInTheDocument();
      expect(screen.queryByRole('switch', { name: /match colou?r/i })).not.toBeInTheDocument();
    });

    it('persists each custom mapping and exposes one match policy for all selected printers', async () => {
      const capturedBodies: Array<Record<string, unknown>> = [];
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () =>
          HttpResponse.json({
            filaments: [
              { slot_id: 1, type: 'PLA', color: '#000000', used_grams: 10, used_meters: 3 },
            ],
          }),
        ),
        http.get('/api/v1/printers/:id/status', ({ params }) => {
          const printerId = Number(params.id);
          return HttpResponse.json({
            connected: true,
            state: 'IDLE',
            ams: [
              {
                id: 0,
                tray: printerId === 1
                  ? [
                      { id: 0, tray_type: 'PLA', tray_color: '000000FF', tray_sub_brands: 'PLA Basic' },
                      { id: 1, tray_type: 'PLA', tray_color: 'FFFFFFFF', tray_sub_brands: 'PLA Matte' },
                      { id: 2, tray_type: 'ABS', tray_color: 'FF0000FF', tray_sub_brands: 'ABS' },
                    ]
                  : [
                      { id: 0, tray_type: 'PLA', tray_color: '000000FF', tray_sub_brands: 'PLA Basic' },
                    ],
              },
            ],
            vt_tray: [],
          });
        }),
        // The backend matcher picks tray 0 on both printers.
        http.post('/api/v1/queue/filament-match', () => HttpResponse.json({
          slots: [{
            slot_id: 1,
            tray: matchTray(0, 'PLA Basic Black', '#000000'),
            // The ABS tray is not offered: the backend leaves it out, the client does not compare materials.
            eligible_trays: [matchTray(0, 'PLA Basic Black', '#000000'), matchTray(1, 'PLA Matte White')],
          }],
          ams_mapping: [0],
        })),
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBodies.push((await request.json()) as Record<string, unknown>);
          return HttpResponse.json({ id: capturedBodies.length, status: 'pending' });
        }),
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await user.click((await screen.findByText('X1 Carbon')).closest('button')!);
      await user.click((await screen.findByText('P1S')).closest('button')!);
      const customMapping = await screen.findAllByLabelText('Customise this printer');
      await user.click(customMapping[0]);
      const mappingSelect = await waitFor(() => {
        const select = screen
          .getAllByRole('combobox')
          .find((candidate) => candidate.querySelector('option[value="1"]'));
        expect(select).toBeDefined();
        return select!;
      });
      expect(mappingSelect.querySelector('option[value="2"]')).not.toBeInTheDocument();
      fireEvent.change(mappingSelect, { target: { value: '1' } });
      // One checkbox per slot, shared by every selected printer.
      const matchColour = screen.getByRole('checkbox', { name: /Match Colour: PLA/i });
      expect(matchColour).toBeChecked();
      await user.click(matchColour);
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(capturedBodies).toHaveLength(2));
      const printerOne = capturedBodies.find((body) => body.printer_id === 1);
      const printerTwo = capturedBodies.find((body) => body.printer_id === 2);
      expect(printerOne?.filament_overrides).toEqual([
        expect.objectContaining({
          type: 'PLA', color: '#FFFFFF', force_color_match: false, force_series_match: true, pinned_tray_id: 1,
        }),
      ]);
      expect(printerTwo?.filament_overrides).toEqual([
        expect.objectContaining({
          type: 'PLA', color: '#000000', force_color_match: false, force_series_match: true,
        }),
      ]);
    });
  });

  describe('filament mapping table (#438)', () => {
    const twoSlotReqs = {
      filaments: [
        { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 10, used_meters: 3, label: 'PLA Basic Red' },
        { slot_id: 2, type: 'PETG', color: '#00FF00', used_grams: 5, used_meters: 2, label: 'PETG Basic Green' },
      ],
    };
    const loadedTrays = {
      connected: true,
      state: 'IDLE',
      ams: [{ id: 0, tray: [
        { id: 0, tray_type: 'PLA', tray_color: 'FF0000FF', tray_sub_brands: 'PLA Basic', label: 'PLA Basic Red' },
        { id: 1, tray_type: 'PLA', tray_color: 'FFFFFFFF', tray_sub_brands: 'PLA Matte', label: 'PLA Matte White' },
        { id: 2, tray_type: 'PETG', tray_color: '00FF00FF', tray_sub_brands: 'PETG Basic', label: 'PETG Basic Green' },
      ] }],
      vt_tray: [],
    };

    const useRequirementsAndTrays = () => {
      const previews: Array<Record<string, unknown>> = [];
      const queued: Array<Record<string, unknown>> = [];
      server.use(
        http.get('/api/v1/archives/:id/filament-requirements', () => HttpResponse.json(twoSlotReqs)),
        http.get('/api/v1/printers/:id/status', () => HttpResponse.json(loadedTrays)),
        http.post('/api/v1/queue/filament-match', async ({ request }) => {
          previews.push((await request.json()) as Record<string, unknown>);
          // The backend picks tray 0 for slot 1 and tray 2 for slot 2.
          return HttpResponse.json({
            slots: [
              {
                slot_id: 1,
                tray: matchTray(0, 'PLA Basic Red', '#FF0000'),
                eligible_trays: [matchTray(0, 'PLA Basic Red', '#FF0000'), matchTray(1, 'PLA Matte White')],
              },
              {
                slot_id: 2,
                tray: matchTray(2, 'PETG Basic Green', '#00FF00'),
                eligible_trays: [matchTray(2, 'PETG Basic Green', '#00FF00')],
              },
            ],
            ams_mapping: [0, 2],
          });
        }),
        http.post('/api/v1/queue/', async ({ request }) => {
          queued.push((await request.json()) as Record<string, unknown>);
          return HttpResponse.json({ id: 1, status: 'pending' });
        }),
      );
      return { previews, queued };
    };

    const renderForPrinterOne = () =>
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

    it('asks the backend matcher with each slot\'s checks and re-asks when one changes', async () => {
      const { previews } = useRequirementsAndTrays();
      const user = userEvent.setup();
      renderForPrinterOne();

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      await waitFor(() => expect(previews.length).toBeGreaterThan(0));
      expect(previews[0]).toEqual({
        printer_id: 1,
        archive_id: 1,
        slots: [
          { slot_id: 1, force_series_match: true, force_color_match: true },
          { slot_id: 2, force_series_match: true, force_color_match: true },
        ],
      });

      await user.click(screen.getByRole('checkbox', { name: 'Match Series: PETG Basic Green' }));
      await waitFor(() => {
        expect(previews[previews.length - 1].slots).toEqual([
          { slot_id: 1, force_series_match: true, force_color_match: true },
          { slot_id: 2, force_series_match: false, force_color_match: true },
        ]);
      });
    });

    it('sends a manual pick as the pinned tray with the slot\'s real checks', async () => {
      const { previews, queued } = useRequirementsAndTrays();
      const user = userEvent.setup();
      renderForPrinterOne();

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      const select = await screen.findByRole('combobox', { name: /Filament to use for PLA Basic Red/i });
      await waitFor(() => expect(select.querySelector('option[value="1"]')).toBeTruthy());
      fireEvent.change(select, { target: { value: '1' } });

      // The picked row is greyed out; the other row is unchanged.
      expect(screen.getByRole('checkbox', { name: 'Match Colour: PLA Basic Red' })).toBeDisabled();
      expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG Basic Green' })).toBeEnabled();
      await waitFor(() => {
        expect(previews[previews.length - 1].slots).toEqual([
          { slot_id: 1, force_series_match: true, force_color_match: true, pinned_tray_id: 1 },
          { slot_id: 2, force_series_match: true, force_color_match: true },
        ]);
      });

      await user.click(screen.getByRole('button', { name: /^print$/i }));
      await waitFor(() => expect(queued).toHaveLength(1));
      // Slot 1 carries the pick; the dispatcher assigns slot 2, so no mapping is sent.
      expect(queued[0]).not.toHaveProperty('ams_mapping');
      expect(queued[0].filament_overrides).toEqual([
        expect.objectContaining({ slot_id: 1, color: '#FFFFFF', pinned_tray_id: 1, force_color_match: true, force_series_match: true }),
        expect.objectContaining({ slot_id: 2, color: '#00FF00', force_color_match: true, force_series_match: true }),
      ]);
    });

    it('says matching is unavailable when the preview fails, and can still be saved', async () => {
      const { queued } = useRequirementsAndTrays();
      server.use(
        http.post('/api/v1/queue/filament-match', () => HttpResponse.json({ detail: 'Printer status is not available' }, { status: 409 })),
      );
      const user = userEvent.setup();
      renderForPrinterOne();

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      expect(await screen.findByText('Filament matching unavailable')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: /^print$/i }));
      await waitFor(() => expect(queued).toHaveLength(1));
    });

    it('saves each slot\'s own series and colour flags', async () => {
      const { queued } = useRequirementsAndTrays();
      const user = userEvent.setup();
      renderForPrinterOne();

      await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
      await user.click(await screen.findByRole('checkbox', { name: 'Match Series: PLA Basic Red' }));
      await user.click(screen.getByRole('checkbox', { name: 'Match Colour: PETG Basic Green' }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => expect(queued).toHaveLength(1));
      expect(queued[0].filament_overrides).toEqual([
        expect.objectContaining({ slot_id: 1, force_color_match: true, force_series_match: false }),
        expect.objectContaining({ slot_id: 2, force_color_match: false, force_series_match: true }),
      ]);
      expect(queued[0].ams_mapping).toBeUndefined();
    });

    describe('editing a queue item', () => {
      const renderEdit = (item: PrintQueueItem) =>
        render(
          <PrintModal
            mode="edit-queue-item"
            archiveId={1}
            archiveName="Test Print"
            queueItem={item}
            onClose={mockOnClose}
          />,
        );

      const overrides = (rows: Array<Record<string, unknown>>) =>
        rows.map((row) => ({ type: 'PLA', color: '#FF0000', ...row })) as PrintQueueItem['filament_overrides'];

      it('treats a missing flag as on, independently of the other flag', async () => {
        useRequirementsAndTrays();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({
          printer_id: 1,
          filament_overrides: overrides([
            { slot_id: 1, force_color_match: false },
            { slot_id: 2, type: 'PETG', color: '#00FF00', force_series_match: false },
          ]),
        }));

        await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
        expect(await screen.findByRole('checkbox', { name: 'Match Colour: PLA Basic Red' })).not.toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Match Series: PLA Basic Red' })).toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG Basic Green' })).toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Match Series: PETG Basic Green' })).not.toBeChecked();
      });

      it('shows a slot with neither flag stored with both on', async () => {
        useRequirementsAndTrays();
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({
          printer_id: 1,
          filament_overrides: overrides([{ slot_id: 1 }]),
        }));

        await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
        expect(await screen.findByRole('checkbox', { name: 'Match Colour: PLA Basic Red' })).toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Match Series: PLA Basic Red' })).toBeChecked();
      });

      it('keeps a stored series flag that differs from the colour flag, and saves it', async () => {
        useRequirementsAndTrays();
        const captured: { body: Record<string, unknown> | null } = { body: null };
        server.use(
          http.patch('/api/v1/queue/:id', async ({ request }) => {
            captured.body = (await request.json()) as Record<string, unknown>;
            return HttpResponse.json({ id: 1, status: 'pending' });
          }),
        );
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({
          printer_id: 1,
          filament_overrides: overrides([
            { slot_id: 1, force_color_match: true, force_series_match: false },
            { slot_id: 2, type: 'PETG', color: '#00FF00', force_color_match: false, force_series_match: true },
          ]),
        }));

        await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
        expect(await screen.findByRole('checkbox', { name: 'Match Series: PLA Basic Red' })).not.toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG Basic Green' })).not.toBeChecked();
        expect(screen.getByRole('checkbox', { name: 'Match Series: PETG Basic Green' })).toBeChecked();

        await user.click(screen.getByRole('button', { name: /save/i }));
        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body?.filament_overrides).toEqual([
          expect.objectContaining({ slot_id: 1, force_color_match: true, force_series_match: false }),
          expect.objectContaining({ slot_id: 2, force_color_match: false, force_series_match: true }),
        ]);
      });

      it('shows a stored pinned tray as a manual pick and keeps the slot\'s own flags', async () => {
        useRequirementsAndTrays();
        const captured: { body: Record<string, unknown> | null } = { body: null };
        server.use(
          http.patch('/api/v1/queue/:id', async ({ request }) => {
            captured.body = (await request.json()) as Record<string, unknown>;
            return HttpResponse.json({ id: 1, status: 'pending' });
          }),
        );
        const user = userEvent.setup();
        renderEdit(createMockQueueItem({
          printer_id: 1,
          filament_overrides: overrides([
            { slot_id: 1, color: '#FFFFFF', pinned_tray_id: 1, force_color_match: true, force_series_match: false },
            { slot_id: 2, type: 'PETG', color: '#00FF00', force_color_match: true, force_series_match: true },
          ]),
        }));

        await user.click(await screen.findByRole('button', { name: /Filament Mapping/i }));
        const picked = await screen.findByRole('combobox', { name: /Filament to use for PLA Basic Red/i });
        const matched = screen.getByRole('combobox', { name: /Filament to use for PETG Basic Green/i });
        await waitFor(() => expect(picked).toHaveTextContent(/PLA Matte White/));
        expect(picked.className).toMatch(/text-blue-400/);
        expect(matched).toHaveTextContent('Use Sliced Filament');
        expect(screen.getByRole('checkbox', { name: 'Match Colour: PLA Basic Red' })).toBeDisabled();
        expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG Basic Green' })).toBeEnabled();

        await user.click(screen.getByRole('button', { name: /save/i }));
        await waitFor(() => expect(captured.body).not.toBeNull());
        expect(captured.body?.filament_overrides).toEqual([
          expect.objectContaining({ slot_id: 1, pinned_tray_id: 1, force_color_match: true, force_series_match: false }),
          expect.objectContaining({ slot_id: 2, force_color_match: true, force_series_match: true }),
        ]);
      });
    });
  });

  describe('busy printer handling (#622)', () => {
    beforeEach(() => {
      // Set up per-printer statuses: printer 1 RUNNING, printer 2 IDLE, printer 3 FINISH
      server.use(
        http.get('/api/v1/printers/:id/status', ({ params }) => {
          const id = Number(params.id);
          if (id === 1) {
            return HttpResponse.json({
              connected: true, state: 'RUNNING', stg_cur_name: null,
              ams: [], vt_tray: [], nozzles: [],
            });
          }
          if (id === 2) {
            return HttpResponse.json({
              connected: true, state: 'IDLE', stg_cur_name: null,
              ams: [], vt_tray: [], nozzles: [],
            });
          }
          // printer 3: job ended, plate still waiting to be cleared
          return HttpResponse.json({
            connected: true, state: 'FINISH', awaiting_plate_clear: true, stg_cur_name: null,
            ams: [], vt_tray: [], nozzles: [],
          });
        })
      );
    });

    it('shows state badges on printers in create mode', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Printing')).toBeInTheDocument();
        expect(screen.getByText('Idle')).toBeInTheDocument();
        expect(screen.getByText('Finished')).toBeInTheDocument();
      }, { timeout: 5000 });
    });

    it('shows a finished printer as Idle once its plate is cleared (#406)', async () => {
      server.use(
        http.get('/api/v1/printers/:id/status', () =>
          HttpResponse.json({
            connected: true, state: 'FINISH', awaiting_plate_clear: false, stg_cur_name: null,
            ams: [], vt_tray: [], nozzles: [],
          })),
      );
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getAllByText('Idle').length).toBeGreaterThan(0);
      }, { timeout: 5000 });
      expect(screen.queryByText('Finished')).not.toBeInTheDocument();
    });

    it('allows selecting a busy printer in create mode', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Printing')).toBeInTheDocument();
      }, { timeout: 5000 });

      const busyButton = screen.getByText('X1 Carbon').closest('button');
      expect(busyButton).not.toBeDisabled();
      await user.click(busyButton!);

      await waitFor(() => {
        expect(screen.getByText('1 printer selected')).toBeInTheDocument();
      });
    });

    it('select all includes busy printers in create mode', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
        expect(screen.getByText('Printing')).toBeInTheDocument();
      }, { timeout: 5000 });

      await user.click(screen.getByText('Select all'));

      await waitFor(() => {
        expect(screen.getByText(/3 printers selected/)).toBeInTheDocument();
      });
    });

    it('allows selecting busy printers in create mode', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Printing')).toBeInTheDocument();
      }, { timeout: 5000 });

      // The busy printer button should NOT be disabled in queue mode
      const busyButton = screen.getByText('X1 Carbon').closest('button');
      expect(busyButton).not.toBeDisabled();

      await user.click(busyButton!);

      await waitFor(() => {
        expect(screen.getByText('1 printer selected')).toBeInTheDocument();
      });
    });

    it('shows Offline badge for disconnected printers', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/printers/:id/status', () => {
          return HttpResponse.json({
            connected: false, state: null, stg_cur_name: null,
            ams: [], vt_tray: [], nozzles: [],
          });
        })
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        const offlineBadges = screen.getAllByText('Offline');
        expect(offlineBadges.length).toBeGreaterThanOrEqual(1);
      });
    });

    it('shows calibration stage name when printer is calibrating', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/printers/:id/status', () => {
          return HttpResponse.json({
            connected: true, state: 'RUNNING', stg_cur_name: 'Auto bed leveling',
            ams: [], vt_tray: [], nozzles: [],
          });
        })
      );

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        const badges = screen.getAllByText('Auto bed leveling');
        expect(badges.length).toBeGreaterThanOrEqual(1);
      });
    });
  });

  describe('removed stagger scheduling controls', () => {
    it('does not show stagger option with single printer in queue mode', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
      });

      // Select single printer
      await user.click(screen.getByText('X1 Carbon'));

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
    });

    it('does not show stagger option when multiple printers are selected', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
    });

    it('does not show stagger option in create mode with multiple printers', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      await waitFor(() => {
        expect(screen.getByText(/2 printers selected|3 printers selected/)).toBeInTheDocument();
      });

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
    });

    it('does not show stagger preview controls in create mode', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
      expect(screen.queryByText(/printers.*groups/)).not.toBeInTheDocument();
    });

    it('does not show stagger option in create mode with single printer', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
      });

      // Select only one printer
      await user.click(screen.getByText('X1 Carbon'));

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
    });

    it('does not show stagger input controls', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
      expect(screen.queryByText('Group size')).not.toBeInTheDocument();
      expect(screen.queryByText('Interval (min)')).not.toBeInTheDocument();
    });

    it('does not show stagger preview after selecting all printers', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Test Print"
          onClose={mockOnClose}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      await waitFor(() => {
        expect(screen.getByText('Select all')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select all'));

      expect(screen.queryByText('Stagger printer starts')).not.toBeInTheDocument();
      expect(screen.queryByText(/3 printers.*2 groups/)).not.toBeInTheDocument();
    });
  });

  describe('multi-plate selection', () => {
    const multiPlateResponse = {
      is_multi_plate: true,
      plates: [
        { index: 1, name: 'Plate 1', has_thumbnail: false, thumbnail_url: null, objects: ['Part A'], filaments: [{ type: 'PLA', color: '#FF0000' }], print_time_seconds: 1800, filament_used_grams: 50 },
        { index: 2, name: 'Plate 2', has_thumbnail: false, thumbnail_url: null, objects: ['Part B'], filaments: [{ type: 'PLA', color: '#00FF00' }], print_time_seconds: 2400, filament_used_grams: 60 },
        { index: 3, name: 'Plate 3', has_thumbnail: false, thumbnail_url: null, objects: ['Part C'], filaments: [{ type: 'PETG', color: '#0000FF' }], print_time_seconds: 3000, filament_used_grams: 70 },
      ],
    };

    beforeEach(() => {
      server.use(
        http.get('/api/v1/archives/:id/plates', () => {
          return HttpResponse.json(multiPlateResponse);
        }),
      );
    });

    it('shows "Select All" button only in create mode', async () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="MultiPlate.3mf"
          onClose={mockOnClose}
        />
      );

      await waitFor(() => {
        expect(screen.getByText('Select All 3 Plates')).toBeInTheDocument();
      });
    });

    it('shows "Select All" button in create mode', async () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="MultiPlate.3mf"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
        />
      );

      await waitFor(() => {
        expect(screen.getByText('Plate 1')).toBeInTheDocument();
      });
      expect(screen.getByText('Select All 3 Plates')).toBeInTheDocument();
    });

    it('selects all plates when "Select All" is clicked', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="MultiPlate.3mf"
          onClose={mockOnClose}
        />
      );

      await waitFor(() => {
        expect(screen.getByText('Select All 3 Plates')).toBeInTheDocument();
      });

      await user.click(screen.getByText('Select All 3 Plates'));

      // All plates should be highlighted (green border)
      await waitFor(() => {
        const plateButtons = document.querySelectorAll('button[type="button"].border-bambu-green');
        // 3 plate buttons + the "Deselect All" toggle button = 4 green-bordered buttons
        expect(plateButtons.length).toBeGreaterThanOrEqual(3);
      });
    });

    it('allows selecting a subset of plates to queue', async () => {
      const queueRequests: unknown[] = [];
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          const body = await request.json();
          queueRequests.push(body);
          return HttpResponse.json({ id: queueRequests.length, status: 'pending' });
        }),
      );

      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="MultiPlate.3mf"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      // Wait for plates and select a printer
      await waitFor(() => {
        expect(screen.getByText('Select All 3 Plates')).toBeInTheDocument();
        expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
      });

      // Select printer
      await user.click(screen.getByText('X1 Carbon'));

      // Plate 1 is auto-selected. Click Plate 3 to add it (multi-select in create mode)
      await user.click(screen.getByText('Plate 3'));

      // Submit — should queue plates 1 and 3
      const submitButton = document.querySelector('button[type="submit"]') as HTMLElement;
      await user.click(submitButton);

      await waitFor(() => {
        expect(queueRequests.length).toBe(2);
      });

      expect((queueRequests[0] as { plate_id: number }).plate_id).toBe(1);
      expect((queueRequests[1] as { plate_id: number }).plate_id).toBe(3);
    });

    it('creates one queue item per plate when submitting with select-all', async () => {
      const queueRequests: unknown[] = [];
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          const body = await request.json();
          queueRequests.push(body);
          return HttpResponse.json({ id: queueRequests.length, status: 'pending' });
        }),
      );

      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="MultiPlate.3mf"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(await screen.findByRole('button', { name: 'Specific Printer' }));
      // Wait for plates and select a printer
      await waitFor(() => {
        expect(screen.getByText('Select All 3 Plates')).toBeInTheDocument();
        expect(screen.getByText('X1 Carbon')).toBeInTheDocument();
      });

      // Select printer
      await user.click(screen.getByText('X1 Carbon'));

      // Click select all
      await user.click(screen.getByText('Select All 3 Plates'));

      // Find the submit button (type="submit") — distinct from the toggle button (type="button")
      const submitButton = document.querySelector('button[type="submit"]') as HTMLElement;
      await user.click(submitButton);

      await waitFor(() => {
        expect(queueRequests.length).toBe(3);
      });

      // Verify each request has the correct plate_id
      expect((queueRequests[0] as { plate_id: number }).plate_id).toBe(1);
      expect((queueRequests[1] as { plate_id: number }).plate_id).toBe(2);
      expect((queueRequests[2] as { plate_id: number }).plate_id).toBe(3);
    });
  });

  describe('hosted plate selection', () => {
    const filePlates = {
      is_multi_plate: true,
      plates: [
        { index: 1, name: 'Plate 1', has_thumbnail: false, thumbnail_url: null, objects: [], filaments: [], print_time_seconds: 10, filament_used_grams: 1 },
        { index: 2, name: 'Plate 2', has_thumbnail: false, thumbnail_url: null, objects: [], filaments: [], print_time_seconds: 20, filament_used_grams: 2 },
      ],
    };

    beforeEach(() => {
      server.use(
        http.get('/api/v1/library/files/:id', () => HttpResponse.json({
          id: 5,
          filename: 'part.3mf',
          file_type: '3mf',
          created_by_id: 7,
        })),
        http.get('/api/v1/library/files/:id/plates', () => HttpResponse.json(filePlates)),
        http.get('/api/v1/library/files/:id/filament-requirements', () => HttpResponse.json({ filaments: [] })),
        http.post('/api/v1/queue/', () => HttpResponse.json({
          id: 61,
          status: 'pending',
          created_queue_item_ids: [61],
        })),
      );
    });

    it('submits the supplied plate without selecting another plate', async () => {
      const submitted = vi.fn();
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          submitted(await request.json());
          return HttpResponse.json({ id: 61, status: 'pending', created_queue_item_ids: [61] });
        }),
      );
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          libraryFileId={5}
          archiveName="part.3mf"
          initialSelectedPrinterIds={[1]}
          initialPlateId={2}
          onClose={mockOnClose}
        />
      );

      await screen.findByText('Plate 2');
      await user.click(document.querySelector('button[type="submit"]') as HTMLElement);
      await waitFor(() => expect(submitted).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({ plate_id: 2 }),
      ));
    });

    it('blocks submission when the supplied plate is unavailable', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          libraryFileId={5}
          archiveName="part.3mf"
          initialSelectedPrinterIds={[1]}
          initialPlateId={3}
          onClose={mockOnClose}
        />
      );

      expect(await screen.findByRole('alert')).toHaveTextContent(/Plate 3 is not available/);
      const submit = document.querySelector('button[type="submit"]') as HTMLButtonElement;
      expect(submit.disabled).toBe(true);
      await user.click(submit);
      expect(mockOnSuccess).not.toHaveBeenCalled();
    });
  });

  describe('batch quantity', () => {
    it('shows quantity input in create mode', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      expect(screen.getByLabelText('Quantity')).toBeInTheDocument();
    });

    it('shows quantity input in create mode', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      expect(screen.getByLabelText('Quantity')).toBeInTheDocument();
    });

    it('does not show quantity input in edit-queue-item mode', () => {
      render(
        <PrintModal
          mode="edit-queue-item"
          archiveId={1}
          archiveName="Benchy"
          queueItem={createMockQueueItem()}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      expect(screen.queryByLabelText('Quantity')).not.toBeInTheDocument();
    });

    it('defaults quantity to 1', () => {
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      const input = screen.getByLabelText('Quantity') as HTMLInputElement;
      expect(input.value).toBe('1');
    });

    it('quantity input has default value of 1 and accepts changes', async () => {
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      const input = screen.getByLabelText('Quantity') as HTMLInputElement;
      expect(input.value).toBe('1');

      await user.tripleClick(input);
      await user.keyboard('5');
      expect(input.value).toBe('5');
    });

    it('reports every created row for a quantity submission', async () => {
      const onResult = vi.fn();
      server.use(
        http.post('/api/v1/queue/', () => HttpResponse.json({
          id: 41,
          status: 'pending',
          created_queue_item_ids: [41, 42, 43],
        })),
      );
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onResult={onResult}
        />
      );

      const input = await screen.findByLabelText('Quantity');
      await user.tripleClick(input);
      await user.keyboard('3');
      await user.click(document.querySelector('button[type="submit"]') as HTMLElement);

      await waitFor(() => {
        expect(onResult).toHaveBeenCalledWith({
          outcome: 'success',
          queueItemIds: [41, 42, 43],
        });
      });
    });

    it('reports an uncertain result when a successful batch response omits row IDs', async () => {
      const onResult = vi.fn();
      server.use(
        http.post('/api/v1/queue/', () => HttpResponse.json({ id: 51, status: 'pending' })),
      );
      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onResult={onResult}
        />
      );

      const input = await screen.findByLabelText('Quantity');
      await user.tripleClick(input);
      await user.keyboard('3');
      await user.click(document.querySelector('button[type="submit"]') as HTMLElement);

      await waitFor(() => {
        expect(onResult).toHaveBeenCalledWith(expect.objectContaining({
          outcome: 'uncertain',
          queueItemIds: [51],
        }));
      });
      expect(mockOnSuccess).not.toHaveBeenCalled();
    });
  });

  describe('reprint G-code injection dispatch (#422 / auto-eject)', () => {
    // Guards the fix: when "Inject auto-print G-code" is ticked on a create with
    // quantity > 1, ALL copies must go through the queue so every one is injected by
    // the scheduler. The first copy must NOT be dispatched immediately via the direct
    // create path — that path bypasses injection and would leave the first copy stuck
    // on the plate for auto-eject setups.
    const withSnippets = () =>
      http.get('/api/v1/settings/', () =>
        HttpResponse.json({ gcode_snippets: { X1C: { start_gcode: '', end_gcode: 'M400' } } }),
      );

    it('injection ON queues all copies and dispatches none immediately', async () => {
      const queueCalls: Record<string, unknown>[] = [];
      server.use(
        withSnippets(),
        http.post('/api/v1/queue/', async ({ request }) => {
          queueCalls.push((await request.json()) as Record<string, unknown>);
          return HttpResponse.json({ id: queueCalls.length, status: 'pending' });
        }),
      );

      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      // Quantity > 1 so the injection checkbox is offered
      const qty = (await screen.findByLabelText('Quantity')) as HTMLInputElement;
      await user.tripleClick(qty);
      await user.keyboard('3');
      expect(qty.value).toBe('3');

      // Checkbox only renders once snippets are loaded AND quantity > 1
      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(await screen.findByLabelText(/inject auto-print/i));

      await user.click(document.querySelector('button[type="submit"]') as HTMLElement);

      await waitFor(() => expect(queueCalls.length).toBe(1));
      // One queue item carrying all copies, and zero immediate reprint dispatches
      expect(queueCalls[0].quantity).toBe(3);
    });

    it('injection OFF queues all copies through the scheduler path', async () => {
      const queueCalls: Record<string, unknown>[] = [];
      server.use(
        withSnippets(),
        http.post('/api/v1/queue/', async ({ request }) => {
          queueCalls.push((await request.json()) as Record<string, unknown>);
          return HttpResponse.json({ id: queueCalls.length, status: 'pending' });
        }),
      );

      const user = userEvent.setup();
      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      const qty = (await screen.findByLabelText('Quantity')) as HTMLInputElement;
      await user.tripleClick(qty);
      await user.keyboard('3');
      expect(qty.value).toBe('3');

      // Leave injection unticked: unified dispatch still queues all copies.
      await user.click(document.querySelector('button[type="submit"]') as HTMLElement);

      await waitFor(() => expect(queueCalls.length).toBe(1));
      expect(queueCalls[0].quantity).toBe(3);
    });
  });

  describe('project_id forwarding', () => {
    beforeEach(() => {
      // Additional handlers needed for library file mode
      server.use(
        http.get('/api/v1/library/files/:id', () => {
          return HttpResponse.json({
            id: 5,
            filename: 'benchy.gcode.3mf',
            print_name: null,
            file_type: '3mf',
            folder_id: null,
            project_id: null,
            file_hash: null,
            file_size_bytes: 1024,
            thumbnail_path: null,
            created_at: '2024-01-01T00:00:00Z',
            updated_at: '2024-01-01T00:00:00Z',
          });
        }),
        http.get('/api/v1/library/files/:id/plates', () => {
          return HttpResponse.json({ is_multi_plate: false, plates: [] });
        }),
        http.get('/api/v1/library/files/:id/filament-requirements', () => {
          return HttpResponse.json({ file_id: 5, filename: 'benchy.gcode.3mf', filaments: [] });
        }),
        http.get('/api/v1/printers/:id/status', () => {
          return HttpResponse.json({ connected: true, state: 'IDLE', ams: [], vt_tray: [] });
        }),
      );
    });

    it('includes project_id in queue item when printing a library file with projectId set', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        })
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          libraryFileId={5}
          archiveName="Benchy"
          projectId={42}
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      // Wait for the modal to load printer and file data
      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^print$/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
        expect(capturedBody?.library_file_id).toBe(5);
        expect(capturedBody?.project_id).toBe(42);
      });
    });

    it('queues archive prints through the scheduler path', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        })
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          projectId={42}
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^print$/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
        expect(capturedBody?.archive_id).toBe(1);
        expect(capturedBody?.project_id).toBe(42);
      });
    });

    it('adds prints to the top of the queue when selected', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        })
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^print$/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      await user.click(screen.getByRole('checkbox', { name: /insert at top of queue/i }));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
        expect(capturedBody?.insert_at_top).toBe(true);
        expect(capturedBody?.insert_position).toBe(1);
        expect(capturedBody?.manual_start).toBe(false);
        expect(capturedBody?.scheduled_time).toBeUndefined();
      });
    });

    it('adds prints to the back by default and supports manual start', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = await request.json() as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        })
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          archiveId={1}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await user.click(screen.getByRole('button', { name: /queue options/i }));
      expect(screen.getByLabelText(/require manual start/i)).toBeInTheDocument();
      await user.click(screen.getByLabelText(/require manual start/i));
      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
        expect(capturedBody?.insert_at_top).toBeUndefined();
        expect(capturedBody?.insert_position).toBeUndefined();
        expect(capturedBody?.manual_start).toBe(true);
      });
    });
  });

  describe('cleanup_library_after_dispatch is no longer sent (#237)', () => {
    // Direct uploads now land in Temporary Files and the scheduler removes them by
    // location, so the modal never asks for a File to be deleted.
    beforeEach(() => {
      server.use(
        http.get('/api/v1/library/files/:id', () => {
          return HttpResponse.json({
            id: 5,
            filename: 'benchy.gcode.3mf',
            file_type: '3mf',
            folder_id: null,
            project_id: null,
            file_hash: null,
            file_size_bytes: 1024,
            thumbnail_path: null,
            created_at: '2024-01-01T00:00:00Z',
            updated_at: '2024-01-01T00:00:00Z',
          });
        }),
        http.get('/api/v1/library/files/:id/plates', () => {
          return HttpResponse.json({ is_multi_plate: false, plates: [] });
        }),
        http.get('/api/v1/library/files/:id/filament-requirements', () => {
          return HttpResponse.json({ file_id: 5, filename: 'benchy.gcode.3mf', filaments: [] });
        }),
        http.get('/api/v1/printers/:id/status', () => {
          return HttpResponse.json({ connected: true, state: 'IDLE', ams: [], vt_tray: [] });
        }),
      );
    });

    it('omits cleanup_library_after_dispatch from queue requests', async () => {
      let capturedBody = null as Record<string, unknown> | null;
      server.use(
        http.post('/api/v1/queue/', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json({ id: 1, status: 'pending' });
        })
      );
      const user = userEvent.setup();

      render(
        <PrintModal
          mode="create"
          libraryFileId={5}
          archiveName="Benchy"
          initialSelectedPrinterIds={[1]}
          onClose={mockOnClose}
          onSuccess={mockOnSuccess}
        />
      );

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /^print$/i })).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: /^print$/i }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
      });
      expect(capturedBody?.cleanup_library_after_dispatch).toBeUndefined();
    });
  });
});
describe('PrintModal — per-plate quantity (#342)', () => {
  const mockOnClose = vi.fn();

  const PLATES = {
    is_multi_plate: true,
    plates: [
      { index: 1, name: 'Plate 1', has_thumbnail: false, thumbnail_url: null, objects: ['A'], filaments: [{ type: 'PLA', color: '#FF0000' }], print_time_seconds: 1800, filament_used_grams: 50 },
      { index: 2, name: 'Plate 2', has_thumbnail: false, thumbnail_url: null, objects: ['B'], filaments: [{ type: 'PLA', color: '#FF0000' }], print_time_seconds: 1800, filament_used_grams: 50 },
      { index: 3, name: 'Plate 3', has_thumbnail: false, thumbnail_url: null, objects: ['C'], filaments: [{ type: 'PLA', color: '#FF0000' }], print_time_seconds: 1800, filament_used_grams: 50 },
    ],
  };

  const renderModal = (ui: React.ReactElement) => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    queryClient.setQueryData(['archive-plates', 1], PLATES);
    return rtlRender(
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AuthProvider>
            <ThemeProvider>
              <ToastProvider>{ui}</ToastProvider>
            </ThemeProvider>
          </AuthProvider>
        </BrowserRouter>
      </QueryClientProvider>,
    );
  };

  beforeEach(() => {
    vi.clearAllMocks();
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json(mockPrinters)),
      http.get('/api/v1/archives/:id/plates', () => HttpResponse.json(PLATES)),
      http.get('/api/v1/archives/:id/filament-requirements', () =>
        HttpResponse.json({ filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', tray_info_idx: '', used_grams: 50 }] }),
      ),
      http.get('/api/v1/printers/available-filaments', () => HttpResponse.json([])),
      http.post('/api/v1/queue/', () => HttpResponse.json({ id: 1, status: 'pending' })),
    );
  });

  const qtyInput = (plateName: string) =>
    screen.getByRole('spinbutton', { name: new RegExp(plateName, 'i') });

  it('replaces the single Quantity field with one control per selected plate', async () => {
    const user = userEvent.setup();
    renderModal(<PrintModal mode="create" archiveId={1} archiveName="Three.gcode.3mf" onClose={mockOnClose} />);

    await waitFor(() => expect(screen.getByText('Plate 2')).toBeInTheDocument());
    // Plate 1 is auto-selected and already carries its own quantity control.
    expect(qtyInput('Plate 1')).toBeInTheDocument();
    // The global field is gone — two controls for the same number would be ambiguous.
    expect(screen.queryByLabelText(/^Quantity$/i)).not.toBeInTheDocument();
    // Unselected plates have no control.
    expect(screen.queryByRole('spinbutton', { name: /Plate 2/i })).not.toBeInTheDocument();

    await user.click(screen.getByText('Plate 2'));
    await waitFor(() => expect(qtyInput('Plate 2')).toBeInTheDocument());
  });

  it('keeps the single Quantity field for a single-plate file', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    queryClient.setQueryData(['archive-plates', 1], { is_multi_plate: false, plates: [] });
    rtlRender(
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AuthProvider>
            <ThemeProvider>
              <ToastProvider>
                <PrintModal mode="create" archiveId={1} archiveName="One.gcode.3mf" onClose={mockOnClose} />
              </ToastProvider>
            </ThemeProvider>
          </AuthProvider>
        </BrowserRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByLabelText(/^Quantity$/i)).toBeInTheDocument());
  });

  it('queues the reporter\'s example: plate 1 once, plate 2 twice, plate 3 three times', async () => {
    type Queued = { plate_id: number | null; quantity?: number };
    const queued: Queued[] = [];
    server.use(
      http.post('/api/v1/queue/', async ({ request }) => {
        queued.push((await request.json()) as Queued);
        return HttpResponse.json({ id: queued.length, status: 'pending' });
      }),
    );

    const user = userEvent.setup();
    renderModal(<PrintModal mode="create" archiveId={1} archiveName="Three.gcode.3mf" onClose={mockOnClose} />);

    await waitFor(() => expect(screen.getByText('Plate 2')).toBeInTheDocument());
    await user.click(screen.getByText('Plate 2'));
    await user.click(screen.getByText('Plate 3'));

    fireEvent.change(qtyInput('Plate 2'), { target: { value: '2' } });
    fireEvent.change(qtyInput('Plate 3'), { target: { value: '3' } });

    await waitFor(() => expect(screen.getByText(/6 runs in total/i)).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: 'Specific Printer' }));
    await waitFor(() => expect(screen.getAllByRole('button', { name: /X1 Carbon/i }).length).toBeGreaterThan(0));
    await user.click(screen.getAllByRole('button', { name: /X1 Carbon/i })[0]);
    await user.click(document.querySelector('button[type="submit"]') as HTMLElement);

    await waitFor(() => expect(queued.length).toBe(3));

    // Each plate is submitted as independent queue work, one call per plate
    // carrying that plate's own count. Quantity 1 is left off the payload.
    const byPlate = Object.fromEntries(queued.map((q) => [q.plate_id, q]));
    expect(byPlate[1].quantity).toBeUndefined();
    expect(byPlate[2].quantity).toBe(2);
    expect(byPlate[3].quantity).toBe(3);
  });

  it('does not multiply per-plate counts across a multi-printer fan-out', async () => {
    type Queued = { plate_id: number | null; quantity?: number; printer_id: number | null };
    const queued: Queued[] = [];
    server.use(
      http.post('/api/v1/queue/', async ({ request }) => {
        queued.push((await request.json()) as Queued);
        return HttpResponse.json({ id: queued.length, status: 'pending' });
      }),
    );

    const user = userEvent.setup();
    renderModal(<PrintModal mode="create" archiveId={1} archiveName="Three.gcode.3mf" onClose={mockOnClose} />);

    await waitFor(() => expect(screen.getByText('Plate 2')).toBeInTheDocument());
    await user.click(screen.getByText('Plate 2'));
    fireEvent.change(qtyInput('Plate 2'), { target: { value: '4' } });

    // Two printers: the printer count already answers "how many".
    await user.click(screen.getByRole('button', { name: 'Specific Printer' }));
    await waitFor(() => expect(screen.getAllByRole('button', { name: /X1 Carbon/i }).length).toBeGreaterThan(0));
    await user.click(screen.getAllByRole('button', { name: /X1 Carbon/i })[0]);
    await user.click(screen.getAllByRole('button', { name: /P1S/i })[0]);
    await user.click(document.querySelector('button[type="submit"]') as HTMLElement);

    await waitFor(() => expect(queued.length).toBe(4)); // 2 plates × 2 printers
    expect(queued.every((q) => q.quantity === undefined)).toBe(true);
  });
});
