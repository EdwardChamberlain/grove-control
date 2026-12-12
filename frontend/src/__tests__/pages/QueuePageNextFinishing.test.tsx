/**
 * The Queue summary bar shows the running printer that finishes soonest (#425),
 * using the same rule as the Printers page.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { server } from '../mocks/server';
import { QueuePage } from '../../pages/QueuePage';

const printers = [
  { id: 1, name: 'X1C Workshop', model: 'X1C', is_active: true },
  { id: 2, name: 'P1S - 2', model: 'P1S', is_active: true },
  { id: 3, name: 'A1 Spare', model: 'A1', is_active: false },
];

const running = (remaining_time: number, progress: number, extra: object = {}) => ({
  connected: true,
  state: 'RUNNING',
  remaining_time,
  progress,
  ...extra,
});

describe('QueuePage next finishing', () => {
  let statuses: Record<number, object>;

  beforeEach(() => {
    statuses = {
      1: running(90, 10),
      2: running(3, 94),
      3: running(1, 99),
    };
    vi.mocked(localStorage.getItem).mockImplementation((key: string) =>
      key === 'queue.viewMode' ? 'list' : null,
    );
    server.use(
      http.get('/api/v1/queue/', () => HttpResponse.json([])),
      http.get('/api/v1/printers/', () => HttpResponse.json(printers)),
      http.get('/api/v1/settings/', () => HttpResponse.json({ require_plate_clear: true })),
      http.get('/api/v1/printers/:id/status', ({ params }) => HttpResponse.json(statuses[Number(params.id)])),
    );
  });

  it('shows the running printer that finishes soonest, even with no queued jobs', async () => {
    render(<QueuePage />);

    const widget = await screen.findByTestId('next-finishing');
    expect(widget).toHaveTextContent('P1S - 2');
    expect(widget).toHaveTextContent('94%');
    expect(widget).toHaveTextContent('(3m)');
  });

  it('ignores inactive printers', async () => {
    render(<QueuePage />);

    // A1 Spare is inactive with 1 minute left; it must not win.
    expect(await screen.findByTestId('next-finishing')).not.toHaveTextContent('A1 Spare');
  });

  it('ignores an offline printer holding a stale RUNNING state', async () => {
    statuses[2] = running(3, 94, { connected: false });
    render(<QueuePage />);

    expect(await screen.findByTestId('next-finishing')).toHaveTextContent('X1C Workshop');
  });

  it('is hidden when nothing is running', async () => {
    statuses = {
      1: { connected: true, state: 'IDLE', remaining_time: 0, progress: 0 },
      2: { connected: true, state: 'IDLE', remaining_time: 0, progress: 0 },
      3: { connected: true, state: 'IDLE', remaining_time: 0, progress: 0 },
    };
    render(<QueuePage />);

    await screen.findByText('Print Queue');
    await waitFor(() => expect(screen.queryByTestId('next-finishing')).not.toBeInTheDocument());
  });
});
