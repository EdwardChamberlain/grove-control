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

  // Two tiers, so the bar never wraps awkwardly (#427). The stats sit on top: a
  // grid that breaks at fixed columns on small screens, and a single row with
  // dividers only where there is room for all of them, so a divider can never
  // be left at the start of a wrapped line. The footer holds the next finishing
  // printer and the action, and stays put whether or not a printer is running.
  return (
    <div className="bg-bambu-dark-secondary rounded-xl border border-bambu-dark-tertiary mb-6">
      <div className="grid grid-cols-2 sm:grid-cols-3 xl:flex xl:items-center gap-x-3 gap-y-2 xl:gap-5 px-4 py-3">
        {stats.map((stat, i) => (
          <div key={stat.key} data-testid={`queue-stat-${stat.key}`} className="flex items-center gap-3">
            {i > 0 && <span className="hidden xl:block text-bambu-dark-tertiary">|</span>}
            <div className="flex items-center gap-1.5">
              <stat.icon className={`w-4 h-4 ${stat.color}`} />
              <span className="text-sm font-semibold text-white">{stat.value}</span>
              <span className="text-xs sm:text-sm text-bambu-gray">{stat.label}</span>
            </div>
          </div>
        ))}
      </div>
      {(nextFinish || action) && (
        <div
          data-testid="queue-stats-footer"
          className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between px-4 py-3 border-t border-bambu-dark-tertiary text-sm"
        >
          <div className="min-w-0">{nextFinish && <NextFinishing nextFinish={nextFinish} muted />}</div>
          {action && (
            <div className="shrink-0 sm:ml-auto [&>button]:w-full sm:[&>button]:w-auto">{action}</div>
          )}
        </div>
      )}
    </div>
  );
}
