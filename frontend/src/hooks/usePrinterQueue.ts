import { useQuery } from '@tanstack/react-query';
import { api, type PrinterStatus } from '../api/client';
import { buildLoadedFilaments } from './useFilamentMapping';
import { loadedTraysKey } from './useMultiPrinterFilamentMapping';

/**
 * The pending queue jobs this printer can run now. The backend decides (the same fit check as
 * dispatch, on the printer's live trays); the loaded trays only key the query, so a spool swap
 * asks again instead of waiting for the next poll.
 */
export function usePrinterQueue(printerId: number, printerModel?: string | null, status?: PrinterStatus) {
  const traysKey = loadedTraysKey(buildLoadedFilaments(status));
  return useQuery({
    queryKey: ['queue', printerId, 'pending', 'compatible', printerModel, traysKey],
    queryFn: () => api.getQueue(printerId, 'pending', printerModel || undefined, { compatible: true }),
    refetchInterval: 30000,
  });
}
