import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import type { AvailableFilament } from '../../api/client';
import type { SlotChecksValue } from '../../hooks/useFilamentMatch';
import { chosenFilament } from './chosenFilament';
import { FilamentPicker } from './FilamentPicker';
import type { FilamentChoice } from './FilamentPicker';
import { FilamentSlotsTable } from './FilamentSlotsTable';
import type { FilamentReqsData } from './types';

interface FilamentOverrideProps {
  filamentReqs: FilamentReqsData | undefined;
  /** Loaded filaments, named by the backend, each with the job slots it may be offered for. */
  availableFilaments: AvailableFilament[];
  overrides: Record<number, FilamentChoice>;
  onChange: (overrides: Record<number, FilamentChoice>) => void;
  slotChecks: (slotId: number) => SlotChecksValue;
  onSlotChecksChange: (slotId: number, change: Partial<SlotChecksValue>) => void;
  showHeader?: boolean;
  embedded?: boolean;
  currencySymbol?: string;
  defaultCostPerKg?: number;
}

/**
 * Filament override UI for model-based queue assignment.
 * Allows users to override the 3MF's original filament choices with a filament
 * loaded on a printer of the selected model, or any catalogue filament of the
 * slot's material (see FilamentPicker).
 */
export function FilamentOverride({
  filamentReqs,
  availableFilaments,
  overrides,
  onChange,
  slotChecks,
  onSlotChecksChange,
  showHeader = true,
  embedded = false,
  currencySymbol,
  defaultCostPerKg,
}: FilamentOverrideProps) {
  const { t } = useTranslation();

  const filaments = filamentReqs?.filaments;
  const totalCost = useMemo(() => {
    if (!filaments || defaultCostPerKg == null || defaultCostPerKg <= 0) return 0;
    return filaments.reduce((total, filament) => total + (filament.used_grams / 1000) * defaultCostPerKg, 0);
  }, [filaments, defaultCostPerKg]);
  const hasCostEstimate = defaultCostPerKg != null && defaultCostPerKg > 0;

  // One catalogue per distinct slot material, named and filtered by the backend.
  const slotTypes = useMemo(() => [...new Set((filaments ?? []).map((f) => f.type))], [filaments]);
  const catalogues = useQueries({
    queries: slotTypes.map((type) => ({
      queryKey: ['filament-series', type],
      queryFn: () => api.getFilamentSeries(type),
      staleTime: Infinity, // the catalogue ships with the app
    })),
  });

  if (!filaments || filaments.length === 0) {
    return null;
  }

  const hasNoSeries = (slotId: number) => {
    const req = filaments.find((f) => f.slot_id === slotId);
    const chosen = req && chosenFilament(req, overrides[slotId]);
    return !!chosen && !chosen.tray_info_idx;
  };

  const handleChange = (slotId: number, choice: FilamentChoice | null) => {
    // "Any series" saves Match Series off; a selection with a series starts with it on again.
    if (hasNoSeries(slotId) && (choice === null || choice.tray_info_idx)) {
      onSlotChecksChange(slotId, { series: true });
    }
    if (choice === null) {
      const next = { ...overrides };
      delete next[slotId];
      onChange(next);
    } else {
      onChange({ ...overrides, [slotId]: choice });
    }
  };

  return (
    <div className={embedded ? undefined : 'mb-4'}>
      {showHeader && (
        <div className="flex items-center gap-2 text-sm text-bambu-gray mb-2">
          <span>{t('printModal.filamentOverride')}</span>
        </div>
      )}
      <p className="text-xs text-bambu-gray mb-2">{t('printModal.filamentOverrideHint')}</p>
      <div className={embedded ? 'space-y-2' : 'bg-bambu-dark rounded-lg p-3 space-y-2'}>
        <FilamentSlotsTable
          reqs={filaments}
          slotChecks={slotChecks}
          onSlotChecksChange={onSlotChecksChange}
          hasNoSeries={hasNoSeries}
          renderChoice={(req) => {
            // The backend decides which loaded filaments a slot may be offered (the matcher's own rule).
            const compatible = availableFilaments.filter((f) => f.eligible_slot_ids.includes(req.slot_id));
            const catalogue = catalogues[slotTypes.indexOf(req.type)];
            return (
              <FilamentPicker
                value={chosenFilament(req, overrides[req.slot_id])}
                slotType={req.type}
                ariaLabel={t('printModal.filamentToUseFor', { name: req.label || req.type })}
                loaded={compatible}
                series={catalogue?.data}
                seriesError={catalogue?.isError}
                onChange={(choice) => handleChange(req.slot_id, choice)}
              />
            );
          }}
        />
        {currencySymbol !== undefined && defaultCostPerKg !== undefined && (
          <div className="border-t border-bambu-dark-tertiary pt-2 text-xs text-bambu-gray">
            {t('printModal.totalCost')}{' '}
            <span className="text-white">
              {hasCostEstimate ? `${currencySymbol}${totalCost.toFixed(2)}` : 'N/A'}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
