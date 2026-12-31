import { useEffect, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface SelectionBarProps {
  count: number;
  onClose: () => void;
  /** Page-specific actions: SelectionBarAction, SelectionBarMenu and SelectionBarDivider. */
  children?: ReactNode;
  /** Replaces the count and "selected" label in the lead block. */
  countLabel?: string;
  className?: string;
  /**
   * Add bottom padding to the page's scroll container while the bar is shown, so the last
   * rows and pagination stay reachable. Turn off for a bar shown over a dialog.
   */
  reserveSpace?: boolean;
}

/** Bars currently reserving space on each scroll container, with its padding from before the first one. */
const reservations = new WeakMap<HTMLElement, { count: number; previous: string }>();

/** Vertical divider used between groups of actions in the bar. */
export function SelectionBarDivider() {
  return <div role="separator" aria-orientation="vertical" className="self-stretch w-px my-2 mx-1.5 bg-bambu-dark-tertiary shrink-0" />;
}

/**
 * The multi-select action bar, fixed to the bottom of the screen while select
 * mode is on. A lead block carries the count and the exit button, and each page
 * hosts its own actions as children. On phones it becomes a full-width card
 * whose actions scroll sideways.
 */
export function SelectionBar({ count, onClose, children, countLabel, className = '', reserveSpace = true }: SelectionBarProps) {
  const { t } = useTranslation();
  const barRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!reserveSpace) return;
    const main = barRef.current?.closest('main');
    if (!main) return;
    const entry = reservations.get(main) ?? { count: 0, previous: main.style.paddingBottom };
    entry.count += 1;
    reservations.set(main, entry);
    // The phone layout is two rows tall; wider screens have a single row.
    const query = typeof window.matchMedia === 'function' ? window.matchMedia('(max-width: 767px)') : null;
    const apply = () => {
      main.style.paddingBottom = query?.matches ? '9rem' : '7rem';
    };
    apply();
    query?.addEventListener?.('change', apply);
    return () => {
      query?.removeEventListener?.('change', apply);
      entry.count -= 1;
      if (entry.count === 0) {
        main.style.paddingBottom = entry.previous;
        reservations.delete(main);
      }
    };
  }, [reserveSpace]);

  const text = countLabel ?? t('selection.count', { count });

  return (
    <div
      ref={barRef}
      role="toolbar"
      aria-label={t('selection.barLabel')}
      data-testid="selection-bar"
      // The bar can sit inside a dialog backdrop that closes on click; its buttons must not reach it.
      onClick={(e) => e.stopPropagation()}
      // Centred with auto margins, not a transform, so the menus inside can use fixed positioning.
      className={`fixed bottom-4 md:bottom-6 inset-x-0 mx-auto z-40 w-[calc(100%-2rem)] md:w-fit max-w-[calc(100%-2rem)] bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-2xl shadow-xl flex flex-col md:flex-row md:items-stretch ${className}`}
    >
      <div className={`flex items-center gap-3 px-2 py-2 md:pr-4 shrink-0 bg-bambu-green/10 rounded-2xl ${children ? 'rounded-b-none md:rounded-b-2xl md:rounded-r-none border-b md:border-b-0 md:border-r border-bambu-dark-tertiary' : ''}`}>
        <button
          type="button"
          onClick={onClose}
          aria-label={t('selection.exit')}
          title={t('selection.exit')}
          className="w-9 h-9 inline-flex items-center justify-center rounded-lg text-bambu-gray-light hover:text-white hover:bg-bambu-dark-tertiary transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-bambu-green"
        >
          <X className="w-4 h-4" />
        </button>
        <span className="sr-only" data-testid="selection-count">{text}</span>
        <span aria-hidden="true" className="flex items-center gap-2 text-sm">
          {countLabel ? (
            <span className="text-white font-medium">{countLabel}</span>
          ) : (
            <>
              <span className="text-2xl font-semibold leading-none text-bambu-green-light tabular-nums">{count}</span>
              <span className="text-bambu-gray-light">{t('selection.selected')}</span>
            </>
          )}
        </span>
      </div>
      {children ? (
        <div className="flex items-stretch gap-0.5 p-1.5 overflow-x-auto min-w-0">{children}</div>
      ) : null}
    </div>
  );
}
