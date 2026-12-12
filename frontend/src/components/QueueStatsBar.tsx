import type { ReactNode } from 'react';
import { Play, Clock, Timer, Weight, CheckCircle } from 'lucide-react';
import { formatDuration } from '../utils/date';
import { NextFinishing } from './NextFinishing';
import type { NextFinish } from '../utils/nextFinish';

function formatWeight(g: number): string {
  if (g >= 1000) return `${(g / 1000).toFixed(1)}kg`;
  return `${Math.round(g)}g`;
}

export function QueueStatsBar({
  printingCount,
  queuedCount,
  totalTime,
  totalWeight,
  historyCount,
  nextFinish,
  t,
  action,
}: {
  printingCount: number;
  queuedCount: number;
  totalTime: number;
  totalWeight: number;
  historyCount: number;
  nextFinish?: NextFinish | null;
  t: (key: string) => string;
  action?: ReactNode;
}) {
  const stats = [
    { key: 'printing', icon: Play, value: printingCount, label: t('queue.summary.printing'), color: 'text-blue-400' },
    { key: 'queued', icon: Clock, value: queuedCount, label: t('queue.summary.queued'), color: 'text-yellow-400' },
    { key: 'time', icon: Timer, value: formatDuration(totalTime), label: t('queue.summary.totalTime'), color: 'text-bambu-green' },
    { key: 'weight', icon: Weight, value: formatWeight(totalWeight), label: t('queue.summary.totalWeight'), color: 'text-purple-400' },
    { key: 'history', icon: CheckCircle, value: historyCount, label: t('queue.summary.history'), color: 'text-bambu-gray' },
  ];

  // One row that only wraps when it has to (#427). Two groups wrap as units: the
  // counts, and next finishing with Add Job. So the widget and Add Job drop to a
  // second row together rather than Add Job being left on its own. Dividers are
  // a border on each item and the row is shifted 1px up and left inside an
  // overflow-hidden box, so whatever starts a line has its border clipped: a
  // divider is never stranded at the start of a wrapped line, and the horizontal
  // rule only appears above a second row. Logical utilities (border-s, -ms-px,
  // ms-auto) keep it mirrored in right-to-left layouts. Every row has the same minimum height.
  return (
    <div data-testid="queue-stats-bar" className="bg-bambu-dark-secondary rounded-xl border border-bambu-dark-tertiary mb-6 overflow-hidden">
      <div className="-ms-px -mt-px flex flex-wrap items-stretch">
        <div className="flex min-h-[calc(3rem+1px)] items-center overflow-hidden py-1.5">
          <div className="-ms-px flex flex-wrap items-center gap-y-1">
            {stats.map((stat) => (
              <div
                key={stat.key}
                data-testid={`queue-stat-${stat.key}`}
                className="flex min-h-9 items-center gap-1.5 border-s border-bambu-dark-tertiary px-3 sm:px-4"
              >
                <stat.icon className={`w-4 h-4 ${stat.color}`} />
                <span className="text-sm font-semibold text-white">{stat.value}</span>
                <span className="text-xs sm:text-sm text-bambu-gray">{stat.label}</span>
              </div>
            ))}
          </div>
        </div>
        {(nextFinish || action) && (
          <div className="flex min-h-12 w-full max-w-full flex-col items-stretch border-t border-bambu-dark-tertiary sm:w-auto sm:flex-auto sm:flex-row sm:items-center sm:py-1.5">
            {nextFinish && (
              <div className="flex min-h-9 w-full min-w-0 items-center border-s border-bambu-dark-tertiary px-4 py-3 text-sm sm:w-auto sm:whitespace-nowrap sm:py-0 [&>*]:w-full sm:[&>*]:w-auto">
                <NextFinishing nextFinish={nextFinish} muted />
              </div>
            )}
            {action && (
              <div
                className={`flex min-h-9 items-center px-4 py-3 sm:ms-auto sm:border-t-0 sm:py-0 [&>button]:w-full sm:[&>button]:w-auto ${
                  nextFinish ? 'border-t border-bambu-dark-tertiary' : ''
                }`}
              >
                {action}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
