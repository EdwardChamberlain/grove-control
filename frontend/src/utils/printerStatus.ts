/** The slice of a printer status the display state depends on. */
export interface StatusLike {
  state: string | null;
  awaiting_plate_clear?: boolean;
  connected?: boolean;
  preheating?: boolean;
}

/** The status groups shared by the Printers page and the kiosk. */
export type PrinterBucket = 'printing' | 'paused' | 'finished' | 'idle' | 'offline';

/**
 * Whether plate-clear tracking is on, given the `require_plate_clear` setting.
 * The backend default is on, so a setting that hasn't loaded yet (or failed to)
 * counts as on: otherwise every finished printer would flash "Idle" until it
 * arrives.
 */
export function isPlateClearTracked(setting: boolean | undefined | null): boolean {
  return setting !== false;
}

/**
 * Whether a printer is holding for its plate to be cleared. Only meaningful
 * when plate-clear tracking is enabled; with it off nothing ever clears the
 * flag, so a finished printer must not wait on it.
 */
export function isPlateClearPending(
  status: Pick<StatusLike, 'awaiting_plate_clear'> | undefined,
  requirePlateClear: boolean | undefined,
): boolean {
  return requirePlateClear === true && status?.awaiting_plate_clear === true;
}

/**
 * States in which the printer is working on a job. The backend treats the same
 * set as an active print (ACTIVE_PRINT_STATES), so a print started from the
 * printer's own screen counts as busy while it prepares, not only once it runs.
 */
const BUSY_STATES = ['RUNNING', 'PAUSE', 'PREPARE', 'SLICING'];

/** Printing, preparing, paused or heat soaking: the printer is busy with a job. */
export function isBusy(status: Pick<StatusLike, 'state' | 'preheating'> | undefined): boolean {
  return status?.preheating === true || (status?.state != null && BUSY_STATES.includes(status.state));
}

/**
 * The one rule for which group a printer belongs to. The Printers page (summary,
 * filter, grouping, bulk select) and the kiosk both use it, so they can't drift.
 *
 * - offline: not connected, or out of service (maintenance mode) and not busy.
 * - printing / paused: running, preparing, heat soaking or paused.
 * - finished: tracking is on, the plate is waiting to be cleared and the printer
 *   isn't busy. This follows the flag, not the printer's gcode_state, so a printer
 *   that power cycled into IDLE with a plate clear pending still waits.
 * - idle: everything else. Bambu printers hold FINISH/FAILED for hours after the
 *   bed is emptied, so those states on their own are idle.
 *
 * HMS errors are a separate overlay the Printers page applies on top.
 */
export function printerBucket(
  printer: { is_active?: boolean },
  status: StatusLike | undefined,
  requirePlateClear: boolean | undefined,
): PrinterBucket {
  if (!status?.connected) return 'offline';
  if (status.state === 'PAUSE' && status.preheating !== true) return 'paused';
  if (isBusy(status)) return 'printing';
  if (printer.is_active === false) return 'offline';
  if (isPlateClearPending(status, requirePlateClear)) return 'finished';
  return 'idle';
}

/**
 * The printer's gcode_state as the UI should present it, so a card's status text
 * agrees with the group the printer is counted in.
 *
 * A printer waiting for its plate reads FINISH (FAILED stays FAILED); once the
 * plate is cleared, or when plate-clear isn't tracked, FINISH and FAILED read as
 * IDLE. FAILED with an active HMS error stays FAILED so it still surfaces as a
 * problem. Busy states are untouched.
 */
export function effectiveState(
  status: StatusLike | undefined,
  requirePlateClear: boolean | undefined,
  hasKnownHmsErrors = false,
): string | null {
  const state = status?.state ?? null;
  if (isBusy(status)) return state;
  if (isPlateClearPending(status, requirePlateClear)) return state === 'FAILED' ? 'FAILED' : 'FINISH';
  if (state === 'FINISH') return 'IDLE';
  if (state === 'FAILED' && !hasKnownHmsErrors) return 'IDLE';
  return state;
}
