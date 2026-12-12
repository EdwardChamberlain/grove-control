import type { ReactNode } from 'react';
import { Play, Clock, Timer, Weight, CheckCircle } from 'lucide-react';
import { formatDuration } from '../utils/date';
import { NextAvailable } from './NextAvailable';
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

  return (
    <div className="flex items-center gap-3 sm:gap-5 flex-wrap px-4 py-3 bg-bambu-dark-secondary rounded-xl border border-bambu-dark-tertiary mb-6">
      {stats.map((stat, i) => (
        <div key={stat.key} data-testid={`queue-stat-${stat.key}`} className="flex items-center gap-3">
          {i > 0 && <span className="hidden sm:block text-bambu-dark-tertiary">|</span>}
          <div className="flex items-center gap-1.5">
            <stat.icon className={`w-4 h-4 ${stat.color}`} />
            <span className="text-sm font-semibold text-white">{stat.value}</span>
            <span className="text-xs sm:text-sm text-bambu-gray">{stat.label}</span>
          </div>
        </div>
      ))}
      {nextFinish && (
        // No divider of its own: the bar wraps, and a leading divider would be
        // orphaned at the start of the wrapped row.
        <div className="flex items-center gap-3 text-sm">
          <NextAvailable nextFinish={nextFinish} />
        </div>
      )}
      {action && (
        <div className="ml-auto flex items-center gap-3">
          <span className="hidden sm:block text-bambu-dark-tertiary">|</span>
          {action}
        </div>
      )}
    </div>
  );
}
