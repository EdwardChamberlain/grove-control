import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api, type PrinterStatus } from '../api/client';
import { buildLoadedFilaments } from './useFilamentMapping';
import { loadedTraysKey } from './useMultiPrinterFilamentMapping';

/** Changes when a nozzle is swapped (mounted hotends or H2C rack), which the backend's fit check reads. */
function nozzlesKey(status: PrinterStatus): string {
  const mounted = (status.nozzles ?? []).map((n) => n.nozzle_diameter).join(',');
  const rack = (status.nozzle_rack ?? []).map((n) => `${n.id}:${n.nozzle_diameter}:${n.serial_number}:${n.max_temp}`).join(',');
  return `${mounted}|${rack}`;
}

/**
 * The pending queue jobs this printer can run now. The backend decides (the same fit check as
 * dispatch, on the printer's live trays and nozzles); the loaded trays and nozzles only key the
 * query, so a spool or nozzle swap asks again instead of waiting for the next poll. The previous
 * answer stays on screen while that happens, and nothing is requested before the printer's status
 * is known, so the first load asks once.
 */
export function usePrinterQueue(printerId: number, printerModel?: string | null, status?: PrinterStatus) {
  const stateKey = status ? `${loadedTraysKey(buildLoadedFilaments(status))}#${nozzlesKey(status)}` : null;
  return useQuery({
    queryKey: ['queue', printerId, 'pending', 'compatible', printerModel, stateKey],
    queryFn: () => api.getQueue(printerId, 'pending', printerModel || undefined, { compatible: true }),
    enabled: status !== undefined,
    placeholderData: keepPreviousData,
    refetchInterval: 30000,
  });
}
