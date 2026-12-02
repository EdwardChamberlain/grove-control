import { isBusy, isPlateClearPending, type StatusLike } from './printerStatus';

/**
 * A printer waits in the Queue and on the kiosk, in service and not printing, until its plate is marked cleared.
 * With plate-clear tracking off nothing waits; the default is on.
 */
export function needsPlateClear(
  printer: { is_active?: boolean },
  status: StatusLike | undefined,
  requirePlateClear = true,
): boolean {
  return printer.is_active !== false && isPlateClearPending(status, requirePlateClear) && !isBusy(status);
}
