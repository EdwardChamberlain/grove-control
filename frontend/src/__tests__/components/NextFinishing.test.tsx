import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { NextFinishing } from '../../components/NextFinishing';
import { pickNextFinish } from '../../utils/nextFinish';
import { QueueStatsBar } from '../../components/QueueStatsBar';

const running = (remaining_time: number | null, progress = 50, state: string | null = 'RUNNING') => ({
  state,
  remaining_time,
  progress,
});

describe('pickNextFinish', () => {
  it('picks the running printer with the least time left', () => {
    const next = pickNextFinish([
      { name: 'X1C', status: running(90, 10) },
      { name: 'P1S - 2', status: running(3, 94) },
    ]);
    expect(next).toEqual({ name: 'P1S - 2', remainingMin: 3, progress: 94 });
  });

  it('ignores printers that are not running or have no known time', () => {
    expect(
      pickNextFinish([
        { name: 'A', status: undefined },
        { name: 'B', status: running(5, 10, 'PAUSE') },
        { name: 'C', status: running(null) },
        { name: 'D', status: running(0) },
      ]),
    ).toBeNull();
  });
});

describe('NextFinishing', () => {
  it('shows the printer, progress and time remaining', () => {
    render(<NextFinishing nextFinish={{ name: 'P1S - 2', remainingMin: 3, progress: 94 }} />);
    expect(screen.getByText('P1S - 2')).toBeInTheDocument();
    expect(screen.getByText('94%')).toBeInTheDocument();
    expect(screen.getByText('(3m)')).toBeInTheDocument();
  });
});

describe('QueueStatsBar next finishing', () => {
  const props = { printingCount: 1, queuedCount: 2, totalTime: 60, totalWeight: 10, historyCount: 3, t: (k: string) => k };

  it('renders the widget when a printer is running', () => {
    render(<QueueStatsBar {...props} nextFinish={{ name: 'P1S - 2', remainingMin: 3, progress: 94 }} />);
    expect(screen.getByTestId('next-finishing')).toBeInTheDocument();
  });

  it('hides it when nothing is running', () => {
    render(<QueueStatsBar {...props} nextFinish={null} />);
    expect(screen.queryByTestId('next-finishing')).not.toBeInTheDocument();
  });

  it('keeps the next finishing printer and the action together in the footer', () => {
    render(
      <QueueStatsBar
        {...props}
        nextFinish={{ name: 'P1S - 2', remainingMin: 3, progress: 94 }}
        action={<button>Add job</button>}
      />,
    );
    const footer = screen.getByTestId('queue-stats-footer');
    expect(footer).toContainElement(screen.getByTestId('next-finishing'));
    expect(footer).toContainElement(screen.getByRole('button', { name: 'Add job' }));
  });

  it('keeps the action in the footer when nothing is running, so it does not move', () => {
    render(<QueueStatsBar {...props} nextFinish={null} action={<button>Add job</button>} />);
    expect(screen.getByTestId('queue-stats-footer')).toContainElement(screen.getByRole('button', { name: 'Add job' }));
  });

  it('renders no footer when there is neither a widget nor an action', () => {
    render(<QueueStatsBar {...props} nextFinish={null} />);
    expect(screen.queryByTestId('queue-stats-footer')).not.toBeInTheDocument();
  });
});
