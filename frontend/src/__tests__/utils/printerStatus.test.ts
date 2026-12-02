import { describe, it, expect } from 'vitest';
import { effectiveState, isBusy, isPlateClearPending, isPlateClearTracked, printerBucket } from '../../utils/printerStatus';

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
    expect(effectiveState({ state: 'IDLE', awaiting_plate_clear: false }, true)).toBe('IDLE');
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

describe('effectiveState for a printer waiting for its plate', () => {
  it('reads FINISH even when the printer power cycled into IDLE', () => {
    expect(effectiveState({ state: 'IDLE', awaiting_plate_clear: true }, true)).toBe('FINISH');
  });

  it('does not wait on a plate when tracking is off', () => {
    expect(effectiveState({ state: 'IDLE', awaiting_plate_clear: true }, false)).toBe('IDLE');
  });

  it('keeps PREPARE instead of reading Finished while a print starts with a stale plate flag', () => {
    expect(effectiveState({ state: 'PREPARE', awaiting_plate_clear: true }, true)).toBe('PREPARE');
  });

  it('never overrides a busy printer', () => {
    expect(effectiveState({ state: 'IDLE', preheating: true, awaiting_plate_clear: true }, true)).toBe('IDLE');
    expect(isBusy({ state: 'IDLE', preheating: true })).toBe(true);
  });
});

describe('isBusy', () => {
  it('is true for printing, paused and heat soaking only', () => {
    expect(isBusy({ state: 'RUNNING' })).toBe(true);
    expect(isBusy({ state: 'PAUSE' })).toBe(true);
    expect(isBusy({ state: 'IDLE', preheating: true })).toBe(true);
    expect(isBusy({ state: 'PREPARE' })).toBe(true);
    expect(isBusy({ state: 'SLICING' })).toBe(true);
    expect(isBusy({ state: 'FINISH' })).toBe(false);
    expect(isBusy({ state: null })).toBe(false);
    expect(isBusy(undefined)).toBe(false);
  });
});

describe('printerBucket (shared by the Printers page and the kiosk)', () => {
  const inService = { is_active: true };
  const base = { connected: true, awaiting_plate_clear: false };

  it.each([
    ['not connected', inService, { ...base, connected: false, state: 'IDLE' }, true, 'offline'],
    ['no status yet', inService, undefined, true, 'offline'],
    ['running', inService, { ...base, state: 'RUNNING' }, true, 'printing'],
    ['heat soaking while IDLE', inService, { ...base, state: 'IDLE', preheating: true }, true, 'printing'],
    ['preparing a print started on the printer, with a stale plate flag', inService, { ...base, state: 'PREPARE', awaiting_plate_clear: true }, true, 'printing'],
    ['slicing', inService, { ...base, state: 'SLICING' }, true, 'printing'],
    ['paused', inService, { ...base, state: 'PAUSE' }, true, 'paused'],
    ['FINISH with the plate waiting', inService, { ...base, state: 'FINISH', awaiting_plate_clear: true }, true, 'finished'],
    ['FAILED with the plate waiting', inService, { ...base, state: 'FAILED', awaiting_plate_clear: true }, true, 'finished'],
    ['power cycled into IDLE with the plate waiting', inService, { ...base, state: 'IDLE', awaiting_plate_clear: true }, true, 'finished'],
    ['FINISH once the plate is cleared', inService, { ...base, state: 'FINISH' }, true, 'idle'],
    ['FAILED once the plate is cleared', inService, { ...base, state: 'FAILED' }, true, 'idle'],
    ['plain IDLE', inService, { ...base, state: 'IDLE' }, true, 'idle'],
    ['a stale flag with tracking off', inService, { ...base, state: 'FINISH', awaiting_plate_clear: true }, false, 'idle'],
    ['a stale flag with tracking off while IDLE', inService, { ...base, state: 'IDLE', awaiting_plate_clear: true }, false, 'idle'],
    ['maintenance mode while IDLE', { is_active: false }, { ...base, state: 'IDLE' }, true, 'offline'],
    ['maintenance mode with the plate waiting', { is_active: false }, { ...base, state: 'FINISH', awaiting_plate_clear: true }, true, 'offline'],
    ['maintenance mode but still printing', { is_active: false }, { ...base, state: 'RUNNING' }, true, 'printing'],
    ['an unset is_active', {}, { ...base, state: 'IDLE' }, true, 'idle'],
  ] as const)('%s is %s', (_name, printer, status, tracked, expected) => {
    expect(printerBucket(printer, status, tracked)).toBe(expected);
  });
});
