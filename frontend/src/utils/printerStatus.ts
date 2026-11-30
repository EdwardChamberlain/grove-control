/** The slice of a printer status the display state depends on. */
export interface StatusLike {
  state: string | null;
  awaiting_plate_clear?: boolean;
}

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
 * The printer's gcode_state as the UI should present it.
 *
 * Bambu printers stay in FINISH (or FAILED after a cancel) until something
 * else happens, which can be hours after the plate was cleared. "Finished"
 * therefore means the job has ended *and* the plate is waiting to be cleared;
 * once it is cleared (or when plate-clear isn't tracked) the printer is idle.
 *
 * FAILED with an active HMS error stays FAILED so it still surfaces as a problem.
 */
export function effectiveState(
  status: StatusLike | undefined,
  requirePlateClear: boolean | undefined,
  hasKnownHmsErrors = false,
): string | null {
  const state = status?.state ?? null;
  if (state === 'FINISH' && !isPlateClearPending(status, requirePlateClear)) return 'IDLE';
  if (state === 'FAILED' && !hasKnownHmsErrors && !isPlateClearPending(status, requirePlateClear)) return 'IDLE';
  return state;
}
