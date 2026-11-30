import { describe, it, expect } from 'vitest';
import { effectiveState, isPlateClearPending, isPlateClearTracked } from '../../utils/printerStatus';

describe('isPlateClearPending', () => {
  it('is pending only when tracking is on and the flag is raised', () => {
    expect(isPlateClearPending({ awaiting_plate_clear: true }, true)).toBe(true);
    expect(isPlateClearPending({ awaiting_plate_clear: false }, true)).toBe(false);
    expect(isPlateClearPending({ awaiting_plate_clear: true }, false)).toBe(false);
    expect(isPlateClearPending({ awaiting_plate_clear: true }, undefined)).toBe(false);
    expect(isPlateClearPending(undefined, true)).toBe(false);
  });
});

describe('effectiveState', () => {
  it.each(['FINISH', 'FAILED'])('keeps %s while the plate is waiting to be cleared', (state) => {
    expect(effectiveState({ state, awaiting_plate_clear: true }, true)).toBe(state);
  });

  it.each(['FINISH', 'FAILED'])('returns %s to IDLE once the plate is cleared', (state) => {
    expect(effectiveState({ state, awaiting_plate_clear: false }, true)).toBe('IDLE');
  });

  it.each(['FINISH', 'FAILED'])('goes straight to IDLE for %s when plate-clear is not tracked', (state) => {
    expect(effectiveState({ state, awaiting_plate_clear: true }, false)).toBe('IDLE');
    expect(effectiveState({ state }, false)).toBe('IDLE');
  });

  it('keeps FAILED with an active HMS error so it still surfaces as a problem', () => {
    expect(effectiveState({ state: 'FAILED', awaiting_plate_clear: false }, true, true)).toBe('FAILED');
  });

  it('leaves other states alone', () => {
    expect(effectiveState({ state: 'RUNNING', awaiting_plate_clear: true }, true)).toBe('RUNNING');
    expect(effectiveState({ state: 'PAUSE' }, false)).toBe('PAUSE');
    expect(effectiveState({ state: 'IDLE', awaiting_plate_clear: true }, true)).toBe('IDLE');
    expect(effectiveState({ state: null }, true)).toBeNull();
    expect(effectiveState(undefined, true)).toBeNull();
  });
});

describe('isPlateClearTracked', () => {
  it('counts an unloaded setting as on, matching the backend default', () => {
    expect(isPlateClearTracked(undefined)).toBe(true);
    expect(isPlateClearTracked(null)).toBe(true);
    expect(isPlateClearTracked(true)).toBe(true);
    expect(isPlateClearTracked(false)).toBe(false);
  });
});
