/**
 * Tests for the PrinterQueueWidget component.
 *
 * This is a compact widget that shows "Next in queue" with the first pending
 * item's name and a "+N" badge if there are more items. Returns null when empty.
 */

import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { render } from '../utils';
import { PrinterQueueWidget } from '../../components/PrinterQueueWidget';
import type { PrinterStatus } from '../../api/client';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const mockQueueItems = [
  {
    id: 1,
    printer_id: 1,
    archive_id: 1,
    position: 1,
    status: 'pending',
    archive_name: 'First Print',
    printer_name: 'X1 Carbon',
    print_time_seconds: 3600,
    scheduled_time: null,
  },
  {
    id: 2,
    printer_id: 1,
    archive_id: 2,
    position: 2,
    status: 'pending',
    archive_name: 'Second Print',
    printer_name: 'X1 Carbon',
    print_time_seconds: 7200,
    scheduled_time: null,
  },
];

describe('PrinterQueueWidget', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/queue/', ({ request }) => {
        const url = new URL(request.url);
        const printerId = url.searchParams.get('printer_id');
        if (printerId === '1') {
          return HttpResponse.json(mockQueueItems);
        }
        return HttpResponse.json([]);
      })
    );
  });

  describe('rendering', () => {
    it('shows next in queue label', async () => {
      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        expect(screen.getByText('Next in queue')).toBeInTheDocument();
      });
    });

    it('shows first pending item name', async () => {
      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        expect(screen.getByText('First Print')).toBeInTheDocument();
      });
    });

    it('shows additional items badge when multiple pending', async () => {
      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        // Shows "+1" badge since there are 2 items
        expect(screen.getByText('+1')).toBeInTheDocument();
      });
    });

    it('shows Waiting for unscheduled items', async () => {
      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        expect(screen.getByText('Waiting')).toBeInTheDocument();
      });
    });
  });

  describe('empty state', () => {
    it('renders nothing when no pending items', async () => {
      const { container } = render(<PrinterQueueWidget printerId={999} />);

      // Wait for query to resolve
      await waitFor(() => {
        // Widget returns null when empty, so container should have no visible widget
        expect(container.querySelector('a[href="/queue"]')).not.toBeInTheDocument();
      });
    });
  });

  describe('single item', () => {
    it('does not show badge when only one item', async () => {
      server.use(
        http.get('/api/v1/queue/', () => {
          return HttpResponse.json([mockQueueItems[0]]);
        })
      );

      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        expect(screen.getByText('First Print')).toBeInTheDocument();
      });

      // Should not have a "+N" badge
      expect(screen.queryByText(/^\+\d+$/)).not.toBeInTheDocument();
    });
  });

  describe('long item names', () => {
    it.each([
      'PrintmepleasethisisareallylongprinjobnameandshouldbetruncatedsoIhopeitworksok',
      'print me please this is a very long job name that should be truncates so I hope it is',
    ])('keeps the queue row constrained for %s', async (archiveName) => {
      server.use(
        http.get('/api/v1/queue/', () => {
          return HttpResponse.json([{ ...mockQueueItems[0], archive_name: archiveName }]);
        })
      );

      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        expect(screen.getByText(archiveName)).toBeInTheDocument();
      });

      expect(screen.getByText(archiveName)).toHaveClass('truncate');
      expect(screen.getByRole('link')).toHaveClass('min-w-0', 'max-w-full', 'overflow-hidden');
      expect(screen.getByRole('link').firstElementChild).toHaveClass('min-w-0', 'overflow-hidden');
    });
  });

  describe('compatibility comes from the backend', () => {
    const statusWith = (trayType: string) =>
      ({
        connected: true,
        ams: [{ id: 0, tray: [{ id: 0, tray_type: trayType, tray_color: 'FF0000FF', tray_info_idx: 'GFA00' }] }],
        vt_tray: [],
      }) as unknown as PrinterStatus;

    it('asks for the printer-compatible queue and shows exactly what it returns', async () => {
      const requests: URL[] = [];
      server.use(
        http.get('/api/v1/queue/', ({ request }) => {
          requests.push(new URL(request.url));
          // The backend has already dropped the jobs this printer cannot run.
          return HttpResponse.json([mockQueueItems[1]]);
        })
      );

      render(<PrinterQueueWidget printerId={1} printerModel="X1C" status={statusWith('PLA')} />);

      await waitFor(() => {
        expect(screen.getByText('Second Print')).toBeInTheDocument();
      });
      expect(screen.queryByText('First Print')).not.toBeInTheDocument();
      expect(screen.queryByText(/^\+\d+$/)).not.toBeInTheDocument();
      expect(requests[0].searchParams.get('printer_id')).toBe('1');
      expect(requests[0].searchParams.get('status')).toBe('pending');
      expect(requests[0].searchParams.get('target_model')).toBe('X1C');
      expect(requests[0].searchParams.get('compatible')).toBe('true');
    });

    it('does no matching of its own: items the backend returns are shown whatever is loaded', async () => {
      server.use(http.get('/api/v1/queue/', () => HttpResponse.json(mockQueueItems)));

      render(<PrinterQueueWidget printerId={1} status={statusWith('ABS')} />);

      await waitFor(() => {
        expect(screen.getByText('First Print')).toBeInTheDocument();
      });
      expect(screen.getByText('+1')).toBeInTheDocument();
    });

    it('asks again when the loaded trays change', async () => {
      let calls = 0;
      server.use(
        http.get('/api/v1/queue/', () => {
          calls += 1;
          return HttpResponse.json(calls === 1 ? [] : [mockQueueItems[0]]);
        })
      );

      const { rerender } = render(<PrinterQueueWidget printerId={1} status={statusWith('PETG')} />);
      await waitFor(() => expect(calls).toBe(1));

      rerender(<PrinterQueueWidget printerId={1} status={statusWith('PLA')} />);

      await waitFor(() => {
        expect(screen.getByText('First Print')).toBeInTheDocument();
      });
      expect(calls).toBe(2);
    });
  });

  describe('link behavior', () => {
    it('links to queue page', async () => {
      render(<PrinterQueueWidget printerId={1} />);

      await waitFor(() => {
        const link = screen.getByRole('link');
        expect(link).toHaveAttribute('href', '/queue');
      });
    });
  });
});
