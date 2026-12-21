import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { ReactSelect } from '../ToolbarControls';
import type { AvailableFilament } from '../../api/client';
import type { SlotChecksValue } from '../../hooks/useFilamentMatch';
import { FilamentSlotsTable } from './FilamentSlotsTable';
import type { FilamentReqsData } from './types';

interface FilamentOverrideProps {
  filamentReqs: FilamentReqsData | undefined;
  /** Loaded filaments, named by the backend, each with the job slots it may be offered for. */
  availableFilaments: AvailableFilament[];
  overrides: Record<number, { type: string; color: string }>;
  onChange: (overrides: Record<number, { type: string; color: string }>) => void;
  slotChecks: (slotId: number) => SlotChecksValue;
  onSlotChecksChange: (slotId: number, change: Partial<SlotChecksValue>) => void;
  showHeader?: boolean;
  embedded?: boolean;
  currencySymbol?: string;
  defaultCostPerKg?: number;
}

/**
 * Filament override UI for model-based queue assignment.
 * Allows users to override the 3MF's original filament choices with
 * filaments available across printers of the selected model.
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

  if (!filaments || filaments.length === 0) {
    return null;
  }

  const handleChange = (slotId: number, value: string) => {
    if (value === '') {
      // Reset to original
      const next = { ...overrides };
      delete next[slotId];
      onChange(next);
    } else {
      // Parse "TYPE|COLOR" value
      const [type, color] = value.split('|');
      onChange({ ...overrides, [slotId]: { type, color } });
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
          renderChoice={(req) => {
            const override = overrides[req.slot_id];
            const isOverridden = !!override;
            // The backend decides which filaments a slot may be offered (the matcher's own rule).
            const compatible = availableFilaments.filter((f) => f.eligible_slot_ids.includes(req.slot_id));
            return (
              <ReactSelect
                value={isOverridden ? `${override.type}|${override.color}` : ''}
                onChange={(event) => handleChange(req.slot_id, event.target.value)}
                disabled={compatible.length === 0}
                aria-label={t('printModal.filamentToUseFor', { name: req.label || req.type })}
                className={`w-full min-w-0 px-2 py-1 rounded border text-xs bg-bambu-dark-secondary focus:outline-none focus:ring-1 focus:ring-bambu-green ${
                  isOverridden
                    ? 'border-blue-400/50 !text-blue-400 ring-1 ring-blue-400/50'
                    : 'border-bambu-gray/30 text-bambu-gray'
                }`}
              >
                <option value="" className="bg-bambu-dark text-bambu-gray">
                  {t('printModal.useOriginalFilament')}
                </option>
                {compatible.map((filament) => (
                  <option
                    key={`${filament.type}|${filament.color}`}
                    value={`${filament.type}|${filament.color}`}
                    className="bg-bambu-dark text-white"
                  >
                    {filament.label}
                  </option>
                ))}
              </ReactSelect>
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
