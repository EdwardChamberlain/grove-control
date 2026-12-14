import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { getColorName } from '../../utils/colors';
import { canonicalFilamentType } from '../../utils/amsHelpers';
import { ReactSelect } from '../ToolbarControls';
import type { SlotChecksValue } from '../../hooks/useFilamentMatch';
import { FilamentSlotsTable } from './FilamentSlotsTable';
import type { FilamentReqsData } from './types';

interface FilamentOverrideProps {
  filamentReqs: FilamentReqsData | undefined;
  availableFilaments: Array<{ type: string; color: string; tray_info_idx: string; tray_sub_brands: string; extruder_id: number | null }>;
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

  // Index available filaments by canonical type for per-slot filtering.
  // Types in the same equivalence group (e.g. PA-CF / PA12-CF / PAHT-CF) share one bucket.
  const filamentsByType = useMemo(() => {
    const map: Record<string, Array<{ type: string; color: string; tray_info_idx: string; tray_sub_brands: string; extruder_id: number | null }>> = {};
    for (const f of availableFilaments) {
      const key = canonicalFilamentType(f.type);
      if (!map[key]) map[key] = [];
      map[key].push(f);
    }
    return map;
  }, [availableFilaments]);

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
            // Only show filaments of the same type AND compatible nozzle/extruder
            const sameType = filamentsByType[canonicalFilamentType(req.type)] || [];
            // On dual-nozzle printers (H2D), filter to filaments on the correct extruder.
            // nozzle_id from 3MF maps to extruder_id from AMS. If nozzle_id is undefined
            // (single-nozzle) or extruder_id is null, no nozzle filtering is needed.
            const compatible = req.nozzle_id != null
              ? sameType.filter((f) => f.extruder_id == null || f.extruder_id === req.nozzle_id)
              : sameType;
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
                    {`${filament.tray_sub_brands || filament.type} (${getColorName(filament.color)})`}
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
