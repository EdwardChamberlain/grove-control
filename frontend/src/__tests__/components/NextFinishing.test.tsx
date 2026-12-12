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

  it('renders the widget and the action in the same bar as the stats', () => {
    render(
      <QueueStatsBar
        {...props}
        nextFinish={{ name: 'P1S - 2', remainingMin: 3, progress: 94 }}
        action={<button>Add job</button>}
      />,
    );
    const bar = screen.getByTestId('queue-stats-bar');
    expect(bar).toContainElement(screen.getByTestId('next-finishing'));
    expect(bar).toContainElement(screen.getByRole('button', { name: 'Add job' }));
  });

  it('keeps the action when nothing is running', () => {
    render(<QueueStatsBar {...props} nextFinish={null} action={<button>Add job</button>} />);
    expect(screen.getByRole('button', { name: 'Add job' })).toBeInTheDocument();
    expect(screen.queryByTestId('next-finishing')).not.toBeInTheDocument();
  });

  // On mobile the action stacks under the widget. The group carries the
  // horizontal rule above the second row, so the action only adds its own rule
  // when a widget sits above it; otherwise two rules would stack.
  it('puts a rule above the action only when the widget is above it', () => {
    const { rerender } = render(
      <QueueStatsBar {...props} nextFinish={{ name: 'P1S - 2', remainingMin: 3, progress: 94 }} action={<button>Add job</button>} />,
    );
    expect(screen.getByRole('button', { name: 'Add job' }).parentElement).toHaveClass('border-t');
    rerender(<QueueStatsBar {...props} nextFinish={null} action={<button>Add job</button>} />);
    expect(screen.getByRole('button', { name: 'Add job' }).parentElement).not.toHaveClass('border-t');
  });

  it('truncates a long printer name instead of clipping the rest of the widget', () => {
    render(<QueueStatsBar {...props} nextFinish={{ name: 'A very long printer name '.repeat(6), remainingMin: 3, progress: 94 }} />);
    const name = screen.getByText(/A very long printer name/);
    expect(name).toHaveClass('truncate');
    expect(name).toHaveAttribute('title', expect.stringContaining('A very long printer name'));
  });
});
