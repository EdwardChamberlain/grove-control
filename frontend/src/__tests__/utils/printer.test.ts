/**
 * Tests for getPrinterImage — model → printer card image resolver.
 *
 * X2D support (#988): both the display name "X2D" and the internal SSDP
 * code "N6" must resolve to /img/printers/x2d.png so the Printers page
 * and PrinterInfoModal show the correct artwork instead of falling back
 * to default.png.
 */

import { describe, it, expect } from 'vitest';
import { filterCompatibleQueueItems, getPrinterImage, isGcodeCompatible, requiredFilamentTypes } from '../../utils/printer';
import type { PrintQueueItem } from '../../api/client';

const preferenceOnlyJob = {
  filament_overrides: [
    { slot_id: 1, type: 'PLA', color: '#000000', force_color_match: false },
  ],
} as unknown as PrintQueueItem;

describe('requiredFilamentTypes', () => {
  it('lists each slot type once, sorted', () => {
    const item = {
      filament_overrides: [
        { slot_id: 1, type: 'PLA', color: '#000000' },
        { slot_id: 2, type: 'PETG', color: '#FFFFFF' },
        { slot_id: 3, type: 'PLA', color: '#FF0000' },
      ],
    };
    expect(requiredFilamentTypes(item)).toEqual(['PETG', 'PLA']);
  });

  it('is empty without slots', () => {
    expect(requiredFilamentTypes({ filament_overrides: null })).toEqual([]);
    expect(requiredFilamentTypes({ filament_overrides: [] })).toEqual([]);
  });
});

describe('filterCompatibleQueueItems', () => {
  it('allows a different colour when matching is disabled', () => {
    const result = filterCompatibleQueueItems(
      [preferenceOnlyJob],
      new Set(['PLA']),
      new Set(['PLA:ffffff']),
    );

    expect(result).toEqual([preferenceOnlyJob]);
  });

  it('needs every slot material loaded, checked against the loaded types alone', () => {
    const twoMaterials = {
      filament_overrides: [
        { slot_id: 1, type: 'PLA', color: '#000000', force_color_match: false },
        { slot_id: 2, type: 'PETG', color: '#000000', force_color_match: false },
      ],
    } as unknown as PrintQueueItem;

    expect(filterCompatibleQueueItems([twoMaterials], new Set(['PLA', 'PETG']))).toEqual([twoMaterials]);
    expect(filterCompatibleQueueItems([twoMaterials], new Set(['PLA']))).toEqual([]);
  });

  it('never allows a different material when matching is disabled', () => {
    const result = filterCompatibleQueueItems(
      [preferenceOnlyJob],
      new Set(['ABS']),
      new Set(['ABS:000000']),
    );

    expect(result).toEqual([]);
  });
});

describe('isGcodeCompatible', () => {
  const cases = [
    ['C11', 'P1P', true], // slicer C11 means X1 Carbon; printer C11 means P1P
    ['C12', 'P1S', true], // slicer C12 means X1; printer C12 means P1S
    ['C13', 'X1E', true],
    ['C13', 'P2S', false],
    ['P2S', 'N7', true],
    ['N7', 'P2S', true],
    ['X1E', 'N7', false],
    ['BL-P001', 'Bambu Lab X1 Carbon', true],
    ['Bambu Lab X1 Carbon', 'X1C', true],
    ['O1E', 'H2D Pro', true],
    ['H2D', 'A1', false],
    ['X1C', 'A1', false],
  ] as const;

  it.each(cases)('normalizes sliced model %s against printer model %s', (slicedFor, target, expected) => {
    expect(isGcodeCompatible(slicedFor, target)).toBe(expected);
  });
});

describe('getPrinterImage', () => {
  describe('X2D (#988)', () => {
    it('resolves display name "X2D" to x2d.png', () => {
      expect(getPrinterImage('X2D')).toBe('/img/printers/x2d.png');
    });

    it('resolves case-insensitive variants', () => {
      expect(getPrinterImage('x2d')).toBe('/img/printers/x2d.png');
      expect(getPrinterImage(' X2D ')).toBe('/img/printers/x2d.png');
    });

    it('resolves the internal SSDP code "N6" to x2d.png', () => {
      expect(getPrinterImage('N6')).toBe('/img/printers/x2d.png');
    });

    it('does not match X2D on unrelated model strings', () => {
      // Regression guard: a hypothetical future "X2" model must not
      // silently pick up x2d.png until it's explicitly mapped.
      expect(getPrinterImage('X2E')).toBe('/img/printers/default.png');
    });
  });

  describe('A2L (#1684)', () => {
    it('resolves display name "A2L" to a2l.png', () => {
      expect(getPrinterImage('A2L')).toBe('/img/printers/a2l.png');
    });

    it('resolves case-insensitive variants', () => {
      expect(getPrinterImage('a2l')).toBe('/img/printers/a2l.png');
      expect(getPrinterImage(' A2L ')).toBe('/img/printers/a2l.png');
    });

    it('resolves the internal SSDP code "N9" to a2l.png', () => {
      expect(getPrinterImage('N9')).toBe('/img/printers/a2l.png');
    });

    it('does not match A2L on unrelated A-series strings', () => {
      // Regression guard: a hypothetical future "A2M" or similar must not
      // silently pick up a2l.png until it's explicitly mapped, and "A1" /
      // "A1 Mini" must still resolve to their own artwork.
      expect(getPrinterImage('A2M')).toBe('/img/printers/default.png');
      expect(getPrinterImage('A1')).toBe('/img/printers/a1.png');
      expect(getPrinterImage('A1 Mini')).toBe('/img/printers/a1mini.png');
    });
  });

  describe('regression: existing families unchanged', () => {
    it('X1C → x1c.png', () => {
      expect(getPrinterImage('X1C')).toBe('/img/printers/x1c.png');
    });

    it('X1E → x1e.png', () => {
      expect(getPrinterImage('X1E')).toBe('/img/printers/x1e.png');
    });

    it('H2D → h2d.png', () => {
      expect(getPrinterImage('H2D')).toBe('/img/printers/h2d.png');
    });

    it('H2D Pro → h2dpro.png', () => {
      expect(getPrinterImage('H2D Pro')).toBe('/img/printers/h2dpro.png');
    });

    it('P2S → p1s.png (shared with P1S)', () => {
      // Pre-existing behaviour: P2S currently reuses the P1S artwork. Not
      // changed by the X2D diff; asserted to catch accidental regressions.
      expect(getPrinterImage('P2S')).toBe('/img/printers/p1s.png');
    });

    it('A1 Mini → a1mini.png (not a1.png)', () => {
      // The "a1mini" branch must run before the generic "a1" branch —
      // the X2D branch was inserted above both and must not break order.
      expect(getPrinterImage('A1 Mini')).toBe('/img/printers/a1mini.png');
    });

    it('null / undefined → default.png', () => {
      expect(getPrinterImage(null)).toBe('/img/printers/default.png');
      expect(getPrinterImage(undefined)).toBe('/img/printers/default.png');
    });

    it('unknown model → default.png', () => {
      expect(getPrinterImage('SomeFuturePrinter')).toBe(
        '/img/printers/default.png',
      );
    });
  });
});
