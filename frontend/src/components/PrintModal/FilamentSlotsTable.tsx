import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Circle } from 'lucide-react';
import type { SlotChecksValue } from '../../hooks/useFilamentMatch';
import type { FilamentReqsData } from './types';

const checkboxClasses =
  'accent-bambu-green w-4 h-4 rounded cursor-pointer focus-visible:ring-2 focus-visible:ring-bambu-green focus-visible:ring-offset-0 disabled:opacity-40 disabled:cursor-not-allowed';

type Req = FilamentReqsData['filaments'][number];

interface FilamentSlotsTableProps {
  reqs: Req[];
  slotChecks: (slotId: number) => SlotChecksValue;
  onSlotChecksChange: (slotId: number, change: Partial<SlotChecksValue>) => void;
  /** The "Filament to use" cell of a slot. Without it the column is left out. */
  renderChoice?: (req: Req) => ReactNode;
  /** A slot whose tray was picked by hand: its checks are greyed out. */
  isPinned?: (slotId: number) => boolean;
  /** A slot whose selected filament has no series: there is nothing for Match Series to check. */
  hasNoSeries?: (slotId: number) => boolean;
  /** With a filament switcher the nozzle is not a constraint, so no L/R badge. */
  hideNozzleBadge?: boolean;
}

/**
 * One row per sliced filament: its name, the optional "Filament to use" choice,
 * and the per-slot Match Series and Match Colour checkboxes. Every panel of the
 * print dialog shows its slots through this table.
 */
export function FilamentSlotsTable({
  reqs,
  slotChecks,
  onSlotChecksChange,
  renderChoice,
  isPinned,
  hasNoSeries,
  hideNozzleBadge = false,
}: FilamentSlotsTableProps) {
  const { t } = useTranslation();
  return (
    <table className="w-full text-xs border-separate border-spacing-y-1.5">
      <thead>
        <tr className="text-left text-bambu-gray">
          <th scope="col" className="font-normal pr-2">{t('printModal.slicedFilamentColumn')}</th>
          {renderChoice && <th scope="col" className="font-normal pr-2">{t('printModal.filamentToUseColumn')}</th>}
          <th
            scope="col"
            className="font-normal px-2 text-center"
            title={t('printModal.matchSeriesTooltip')}
          >
            {t('printModal.matchSeriesColumn')}
          </th>
          <th
            scope="col"
            className="font-normal pl-2 text-center"
            title={t('printModal.matchColourTooltip')}
          >
            {t('printModal.matchColourColumn')}
          </th>
        </tr>
      </thead>
      <tbody>
        {reqs.map((req, idx) => {
          const slotId = req.slot_id ?? 0;
          const name = req.label || req.type;
          const pinned = isPinned?.(slotId) ?? false;
          const checks = slotChecks(slotId);
          // L/R only where a nozzle is required: dual-nozzle jobs, and not with
          // a filament switcher (the nozzle is not a constraint then).
          const showNozzle = req.nozzle_id != null && !hideNozzleBadge;
          const sliced = [req.tray_info_idx, req.color, `${req.used_grams}g`].filter(Boolean).join(' · ');
          return (
            <tr key={slotId || idx}>
              <td className="pr-2 align-middle">
                <div className="flex items-center gap-2 min-w-0">
                  <Circle className="w-3 h-3 shrink-0" fill={req.color} stroke={req.color} />
                  <div className="min-w-0">
                    <div className="text-white">
                      {name}
                      {showNozzle && ' '}
                      {showNozzle && (
                        <span
                          className="font-bold text-bambu-gray"
                          title={req.nozzle_id === 1 ? t('printModal.leftNozzleTooltip') : t('printModal.rightNozzleTooltip')}
                        >
                          [{req.nozzle_id === 1 ? t('printModal.leftNozzle') : t('printModal.rightNozzle')}]
                        </span>
                      )}
                    </div>
                    <div className="text-[10px] text-bambu-gray">{sliced}</div>
                  </div>
                </div>
              </td>
              {renderChoice && <td className="pr-2 align-middle">{renderChoice(req)}</td>}
              <td className="px-2 text-center align-middle">
                {hasNoSeries?.(slotId) ? (
                  <span className="text-[11px] text-bambu-gray">{t('printModal.anySeries')}</span>
                ) : (
                    <input
                      type="checkbox"
                      checked={!pinned && checks.series}
                      disabled={pinned}
                      onChange={(event) => onSlotChecksChange(slotId, { series: event.target.checked })}
                      aria-label={`${t('printModal.matchSeriesColumn')}: ${name}`}
                      title={t('printModal.matchSeriesTooltip')}
                      className={checkboxClasses}
                    />
                )}
              </td>
              <td className="pl-2 text-center align-middle">
                <input
                  type="checkbox"
                  checked={!pinned && checks.color}
                  disabled={pinned}
                  onChange={(event) => onSlotChecksChange(slotId, { color: event.target.checked })}
                  aria-label={`${t('printModal.matchColourColumn')}: ${name}`}
                  title={t('printModal.matchColourTooltip')}
                  className={checkboxClasses}
                />
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
