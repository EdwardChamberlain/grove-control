import type { ReactNode } from 'react';

interface QueueSectionHeadingProps {
  label: string;
  count: number;
  /** A short state note after the count. Left out on phones, where it would take a second line. */
  note?: ReactNode;
  /** `kiosk` is the larger read-from-a-distance size. */
  size?: 'queue' | 'kiosk';
  testId?: string;
  className?: string;
}

/** Heading above a group of queue job lines: the group name, its count and a thin rule. */
export function QueueSectionHeading({ label, count, note, size = 'queue', testId, className = '' }: QueueSectionHeadingProps) {
  const k = size === 'kiosk';
  return (
    <div data-testid={testId} className={`flex items-center ${k ? 'gap-4' : 'gap-3'} ${className}`}>
      <h2 className={`font-bold uppercase tracking-[0.1em] text-white ${k ? 'text-[15px]' : 'text-[13px]'}`}>{label}</h2>
      <span className={`font-semibold tabular-nums text-bambu-gray-light ${k ? 'text-[15px]' : 'text-[13px]'}`}>{count}</span>
      {note && <span className="hidden text-[13px] font-semibold text-amber-700 dark:text-amber-400 md:inline">{note}</span>}
      <span aria-hidden="true" className="h-px flex-1 bg-bambu-dark-tertiary" />
    </div>
  );
}
