import type { Printer, PrinterStatus } from '../api/client';
import { isBusy, isPlateClearPending } from './printerStatus';

/**
 * A printer waits in the Queue and on the kiosk, in service and not printing, until its plate is marked cleared.
 * With plate-clear tracking off nothing waits; the default is on.
 */
export function needsPlateClear(printer: Printer, status: PrinterStatus | undefined, requirePlateClear = true): boolean {
  return printer.is_active !== false && isPlateClearPending(status, requirePlateClear) && !isBusy(status);
}
