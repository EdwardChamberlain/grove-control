import type { ReactNode } from 'react';
import { Play, Clock, Timer, Weight } from 'lucide-react';
import { formatDuration } from '../utils/date';
import { NextFinishing } from './NextFinishing';
import { Toggle } from './Toggle';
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
  nextFinish,
  t,
  action,
  hold,
}: {
  printingCount: number;
  queuedCount: number;
  totalTime: number;
  totalWeight: number;
  nextFinish?: NextFinish | null;
  t: (key: string) => string;
  action?: ReactNode;
  hold: { held: boolean; canChange: boolean; pending: boolean; onChange: (held: boolean) => void };
}) {
  const stats = [
    { key: 'printing', icon: Play, value: printingCount, label: t('queue.summary.printing'), color: 'text-blue-400' },
    { key: 'queued', icon: Clock, value: queuedCount, label: t('queue.summary.queued'), color: 'text-yellow-400' },
    { key: 'time', icon: Timer, value: formatDuration(totalTime), label: t('queue.summary.totalTime'), color: 'text-bambu-green' },
    { key: 'weight', icon: Weight, value: formatWeight(totalWeight), label: t('queue.summary.totalWeight'), color: 'text-purple-400' },
  ];

  // One row that only wraps when it has to (#427). Next finishing, the hold and
  // Add Job wrap as one group, so Add Job is not left on its own. On a phone the
  // group dissolves (`contents`): the counts drop their words and share the first
  // row with the hold, and Add Job takes a full row of its own. Dividers are a
  // border on each item and the row is shifted 1px up and left inside an
  // overflow-hidden box, so whatever starts a line has its border clipped.
  // Logical utilities (border-s, -ms-px, ms-auto) keep it mirrored in
  // right-to-left layouts.
  return (
    <div
      data-testid="queue-stats-bar"
      className={`bg-bambu-dark-secondary rounded-xl border mb-6 overflow-hidden ${
        hold.held ? 'border-amber-500/70' : 'border-bambu-dark-tertiary'
      }`}
    >
      <div className="-ms-px -mt-px flex flex-wrap items-stretch">
        <div className="flex min-h-[calc(3rem+1px)] flex-auto items-center overflow-hidden py-1.5 sm:flex-none">
          <div className="-ms-px flex flex-wrap items-center gap-y-1">
            {stats.map((stat) => (
              <div
                key={stat.key}
                data-testid={`queue-stat-${stat.key}`}
                title={stat.label}
                className="flex min-h-9 items-center gap-1 px-1.5 sm:gap-1.5 sm:border-s sm:border-bambu-dark-tertiary sm:px-4 first:ps-3 sm:first:ps-4"
              >
                <stat.icon className={`w-4 h-4 ${stat.color}`} aria-hidden="true" />
                <span className="text-sm font-semibold text-white">{stat.value}</span>
                <span className="sr-only sm:not-sr-only sm:text-sm sm:text-bambu-gray">{stat.label}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="contents sm:flex sm:min-h-12 sm:flex-auto sm:items-center sm:py-1.5">
          {nextFinish && (
            <div className="order-2 flex min-h-9 w-full min-w-0 items-center border-t border-bambu-dark-tertiary px-4 py-3 text-sm sm:order-none sm:w-auto sm:whitespace-nowrap sm:border-s sm:border-t-0 sm:py-0 [&>*]:w-full sm:[&>*]:w-auto">
              <NextFinishing nextFinish={nextFinish} muted />
            </div>
          )}
          <div className="contents sm:ms-auto sm:flex sm:items-center sm:gap-4 sm:px-4">
            <label
              className={`order-1 ms-auto flex min-h-[44px] items-center gap-2 whitespace-nowrap pe-3 text-sm font-medium text-white sm:order-none sm:ms-0 sm:min-h-9 sm:pe-0 ${
                hold.canChange ? 'cursor-pointer' : 'cursor-not-allowed'
              }`}
              title={
                  hold.canChange ? undefined : t(hold.held ? 'queue.hold.noticeNoPermission' : 'queue.hold.noPermission')
                }
            >
              {/* Both wordings share one cell, so the label keeps its width and the switch stays under the pointer. */}
              <span className="grid justify-items-end">
                <span className={`col-start-1 row-start-1 ${hold.held ? 'invisible' : ''}`}>{t('queue.hold.label')}</span>
                {/* Always mounted, so screen readers hear the change, with the whole message on every tab. */}
                <span
                  role="status"
                  data-testid="queue-hold-status"
                  className="col-start-1 row-start-1 font-semibold text-amber-700 dark:text-amber-400"
                >
                  {hold.held && (
                    <>
                      <span aria-hidden="true">{t('queue.hold.onHold')}</span>
                      <span className="sr-only">{t(hold.canChange ? 'queue.hold.notice' : 'queue.hold.noticeNoPermission')}</span>
                    </>
                  )}
                </span>
              </span>
              <Toggle
                checked={hold.held}
                onChange={hold.onChange}
                disabled={!hold.canChange || hold.pending}
                // Matches the visible wording, so voice control finds the switch by what it says.
                aria-label={t(hold.held ? 'queue.hold.onHold' : 'queue.hold.label')}
              />
            </label>
            {action && (
              <div className="order-3 w-full px-3 pb-3 sm:order-none sm:w-auto sm:p-0 [&>button]:w-full sm:[&>button]:w-auto">
                {action}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
