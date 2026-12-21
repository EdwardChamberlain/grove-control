import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Palette, RefreshCw, ChevronDown, ChevronUp } from 'lucide-react';
import { api } from '../../api/client';
import { buildLoadedFilaments } from '../../hooks/useFilamentMapping';
import { getGlobalTrayId } from '../../utils/amsHelpers';
import { ReactSelect } from '../ToolbarControls';
import { FilamentSlotsTable } from './FilamentSlotsTable';
import type { FilamentMappingProps } from './types';

/**
 * Filament mapping table: one row per sliced filament, with the tray to use
 * and the per-slot Match Series / Match Colour checks. Which tray a slot
 * would get is decided by the backend matcher and passed in as `trayBySlot`,
 * and the trays a hand pick may offer as `eligibleBySlot`; picking a tray by
 * hand skips both checks for that slot.
 */
export function FilamentMapping({
  printerId,
  filamentReqs,
  manualMappings,
  onManualMappingChange,
  slotChecks,
  onSlotChecksChange,
  trayBySlot,
  eligibleBySlot,
  matchError = false,
  currencySymbol,
  defaultCostPerKg,
  defaultExpanded = false,
}: FilamentMappingProps & { defaultExpanded?: boolean }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isExpanded, setIsExpanded] = useState(defaultExpanded);

  // Fetch printer status
  const { data: printerStatus } = useQuery({
    queryKey: ['printer-status', printerId],
    queryFn: () => api.getPrinterStatus(printerId),
    enabled: !!printerId,
  });

  const { data: assignments } = useQuery({
    queryKey: ['spool-assignments', printerId],
    queryFn: () => api.getAssignments(printerId),
    enabled: !!printerId,
  });

  const loadedFilaments = useMemo(() => buildLoadedFilaments(printerStatus), [printerStatus]);

  const trayCostMap = useMemo(() => {
    const map = new Map<number, number | null>();
    for (const assignment of assignments || []) {
      const isExternal = assignment.ams_id === 255;
      const globalTrayId = getGlobalTrayId(assignment.ams_id, assignment.tray_id, isExternal);
      map.set(globalTrayId, assignment.spool?.cost_per_kg ?? null);
    }
    return map;
  }, [assignments]);

  const trayRemainingWeightMap = useMemo(() => {
    const map = new Map<number, number | null>();
    for (const assignment of assignments || []) {
      const isExternal = assignment.ams_id === 255;
      const globalTrayId = getGlobalTrayId(assignment.ams_id, assignment.tray_id, isExternal);
      const spool = assignment.spool;
      if (!spool) {
        map.set(globalTrayId, null);
        continue;
      }
      map.set(globalTrayId, Math.max(0, Math.round((spool.label_weight ?? 0) - (spool.weight_used ?? 0))));
    }
    return map;
  }, [assignments]);

  const reqs = useMemo(() => filamentReqs?.filaments ?? [], [filamentReqs]);

  // The tray a slot will use is its manual pick, else what the matcher chose.
  const totalCost = useMemo(() => {
    let total = 0;
    for (const req of reqs) {
      const trayId = manualMappings[req.slot_id] ?? trayBySlot.get(req.slot_id)?.global_tray_id;
      if (trayId == null) continue;
      const assignedCost = trayCostMap.get(trayId) ?? null;
      const costPerKg = assignedCost ?? defaultCostPerKg;
      if (costPerKg > 0) {
        total += (req.used_grams / 1000) * costPerKg;
      }
    }
    return total;
  }, [reqs, manualMappings, trayBySlot, trayCostMap, defaultCostPerKg]);

  const hasAnyCost = useMemo(
    () => Array.from(trayCostMap.values()).some((v) => v != null && v > 0),
    [trayCostMap]
  );
  const hasFilamentReqs = reqs.length > 0;

  // Filament Track Switch: when installed, AMS-to-extruder mapping is dynamic
  // (any slot can be routed to either extruder), so no nozzle is required and
  // the L/R badge is not shown on the sliced filament. fila_switch.in_slots[track]
  // = currently fed slot, fila_switch.out_extruders[track] = extruder that track
  // terminates at. See #1162.
  const ftsInstalled = printerStatus?.fila_switch?.installed === true;
  const ftsExtruderForSlot = (globalTrayId: number): number | null => {
    const fs = printerStatus?.fila_switch;
    if (!fs?.installed) return null;
    const track = fs.in_slots.indexOf(globalTrayId);
    if (track < 0) return null;
    return fs.out_extruders[track] ?? null;
  };

  // Don't render if no filament requirements
  if (!hasFilamentReqs) {
    return null;
  }

  // Don't render until we have printer status to do the comparison
  if (!printerStatus) {
    return null;
  }

  const handleSlotChange = (slotId: number, value: string) => {
    if (slotId > 0) {
      if (value === '') {
        // Clear manual override
        const next = { ...manualMappings };
        delete next[slotId];
        onManualMappingChange(next);
      } else {
        onManualMappingChange({
          ...manualMappings,
          [slotId]: parseInt(value, 10),
        });
      }
    }
  };

  const handleRefresh = async () => {
    setIsRefreshing(true);
    try {
      // Request fresh data from printer via MQTT pushall command
      await api.refreshPrinterStatus(printerId);
      // Wait a moment for printer to respond, then refetch
      await new Promise((r) => setTimeout(r, 500));
      await queryClient.refetchQueries({ queryKey: ['printer-status', printerId] });
    } finally {
      setIsRefreshing(false);
    }
  };

  return (
    <div className="mb-4">
      <button
        type="button"
        onClick={() => setIsExpanded(!isExpanded)}
        aria-expanded={isExpanded}
        className="flex items-center gap-2 text-sm text-bambu-gray hover:text-white transition-colors w-full"
      >
        <Palette className="w-4 h-4" />
        <span>{t('printModal.filamentMapping')}</span>
        {isExpanded ? (
          <ChevronUp className="w-4 h-4 ml-auto" />
        ) : (
          <ChevronDown className="w-4 h-4 ml-auto" />
        )}
      </button>

      {isExpanded && (
        <div className="mt-2 bg-bambu-dark rounded-lg p-3 space-y-2">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs text-bambu-gray">{t('printModal.mappingHint')}</span>
            <button
              type="button"
              onClick={handleRefresh}
              className="flex items-center gap-1 px-2 py-0.5 text-xs rounded border border-bambu-gray/30 hover:border-bambu-gray hover:bg-bambu-dark-tertiary transition-colors text-bambu-gray hover:text-white"
              disabled={isRefreshing}
            >
              <RefreshCw className={`w-3 h-3 ${isRefreshing ? 'animate-spin' : ''}`} />
              <span>Re-read</span>
            </button>
          </div>
          {matchError && (
            <p role="status" className="text-xs text-orange-400">{t('printModal.matchUnavailable')}</p>
          )}
          <FilamentSlotsTable
            reqs={reqs}
            slotChecks={slotChecks}
            onSlotChecksChange={onSlotChecksChange}
            hideNozzleBadge={ftsInstalled}
            isPinned={(slotId) => manualMappings[slotId] !== undefined}
            renderChoice={(req) => {
              const slotId = req.slot_id ?? 0;
              const name = req.label || req.type;
              const isManual = manualMappings[slotId] !== undefined;
              const eligibleTrays = eligibleBySlot.get(slotId) ?? [];
              const pinnedTrayId = manualMappings[slotId];
              const options = eligibleTrays
                .map((tray) => {
                  const filament = loadedFilaments.find((f) => f.globalTrayId === tray.global_tray_id);
                  const globalTrayId = tray.global_tray_id;
                  const remainingWeight = trayRemainingWeightMap.get(globalTrayId);
                  const remainingLabel = remainingWeight != null
                    ? t('printModal.slotRemainingShort', {
                        grams: remainingWeight,
                        defaultValue: ` - ${remainingWeight}g left`,
                      })
                    : '';
                  const ftsTargetExtruder = ftsInstalled ? ftsExtruderForSlot(globalTrayId) : null;
                  const ftsBadge = ftsTargetExtruder == null
                    ? ''
                    : ` [${ftsTargetExtruder === 1 ? t('printModal.leftNozzle') : t('printModal.rightNozzle')}]`;
                  return {
                    value: String(globalTrayId),
                    label: `${filament ? `${filament.label}: ` : ''}${tray.label}${remainingLabel}${ftsBadge}`,
                  };
                });
              // The pick stays an option when the eligible list is cleared (new plate, error), so the select
              // keeps showing it instead of reverting to "Use Sliced Filament" while the pin is still held.
              if (isManual && !eligibleTrays.some((tray) => tray.global_tray_id === pinnedTrayId)) {
                const pinned = loadedFilaments.find((f) => f.globalTrayId === pinnedTrayId);
                options.unshift({
                  value: String(pinnedTrayId),
                  label: pinned ? `${pinned.label}: ${pinned.trayLabel || pinned.type}` : `#${pinnedTrayId}`,
                });
              }
              return (
                <ReactSelect
                  value={isManual ? String(manualMappings[slotId]) : ''}
                  onChange={(event) => handleSlotChange(slotId, event.target.value)}
                  // Nothing to pick: the backend offers no tray for this slot (a manual pick can still be cleared).
                  disabled={options.length === 0}
                  aria-label={t('printModal.filamentToUseFor', { name })}
                  className={`w-full min-w-0 px-2 py-1 rounded border text-xs bg-bambu-dark-secondary focus:outline-none focus:ring-1 focus:ring-bambu-green ${
                    isManual
                      ? 'border-blue-400/50 !text-blue-400 ring-1 ring-blue-400/50'
                      : 'border-bambu-gray/30 text-bambu-gray'
                  }`}
                  title={isManual ? t('printModal.manuallySelected') : undefined}
                >
                  <option value="" className="bg-bambu-dark text-bambu-gray">
                    {t('printModal.useOriginalFilament')}
                  </option>
                  {options.map((option) => (
                    <option key={option.value} value={option.value} className="bg-bambu-dark text-white">
                      {option.label}
                    </option>
                  ))}
                </ReactSelect>
              );
            }}
          />
          <div className="border-t border-bambu-dark-tertiary pt-2 text-xs text-bambu-gray">
            {t('printModal.totalCost')}{' '}
            <span className="text-white">
              {totalCost > 0 || hasAnyCost ? `${currencySymbol}${totalCost.toFixed(2)}` : 'N/A'}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
