/**
 * Tests for the multi-printer InlineMappingEditor inside PrinterSelector: the
 * tray list of a slot is exactly what the backend matcher offers for a manual
 * pick (`eligibleBySlot`), named by the backend. Which trays are eligible is
 * decided by the matcher (tests/unit/services/test_filament_matcher.py), not here.
 *
 * Replaces the tests of the client-side material and nozzle comparisons (#624,
 * `canonicalFilamentType`, `filterFilamentsByNozzle`), which no longer exist.
 */

import { describe, it, expect, vi, afterEach } from 'vitest';
import { screen, cleanup, fireEvent } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { server } from '../mocks/server';
import { PrinterSelector } from '../../components/PrintModal/PrinterSelector';
import type { Printer } from '../../api/client';
import type { LoadedFilament } from '../../hooks/useFilamentMapping';
import type { PrinterMappingResult } from '../../hooks/useMultiPrinterFilamentMapping';
import type { MatchedTray } from '../../hooks/useFilamentMatch';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function loaded(globalTrayId: number, type: string, label: string, extruderId?: number): LoadedFilament {
  return {
    type,
    color: '#FFFFFF',
    amsId: Math.floor(globalTrayId / 4),
    trayId: globalTrayId % 4,
    isHt: false,
    isExternal: false,
    label,
    globalTrayId,
    trayInfoIdx: '',
    extruderId,
    remain: -1,
  };
}

function eligible(globalTrayId: number, label: string): MatchedTray {
  return {
    global_tray_id: globalTrayId,
    label,
    series: label.split(' ').slice(0, -1).join(' '),
    colour_name: label.split(' ').slice(-1)[0],
    colour_name_reason: null,
    color: '#FFFFFF',
    tray_info_idx: '',
    extruder_id: null,
  };
}

const printers = [
  { id: 1, name: 'H2D', model: 'H2D', ip_address: '10.0.0.1', is_active: true },
  { id: 2, name: 'Other', model: 'H2D', ip_address: '10.0.0.2', is_active: true },
] as Printer[];

const reqs = [
  { slot_id: 1, type: 'PLA', color: '#FFFFFF', used_grams: 12, used_meters: 4, label: 'Bambu PLA Matte Ivory White', nozzle_id: 1 },
];

function result(overrides: Partial<PrinterMappingResult> = {}): PrinterMappingResult {
  return {
    printerId: 1,
    printerName: 'H2D',
    status: undefined,
    isLoading: false,
    // The printer holds PLA on both nozzles and a PETG tray; the backend decides which are offered.
    loadedFilaments: [
      loaded(0, 'PLA', 'AMS-A1', 1),
      loaded(1, 'PETG', 'AMS-A2', 1),
      loaded(4, 'PLA', 'AMS-B1', 0),
    ],
    trayBySlot: new Map(),
    eligibleBySlot: new Map([[1, [eligible(0, 'Bambu PLA Matte Ivory White'), eligible(4, 'Bambu PLA Basic Jade White')]]]),
    matchError: false,
    matchStatus: 'missing',
    matchedSlots: 0,
    totalSlots: 1,
    config: { useDefault: false, manualMappings: {}, autoConfigured: false },
    ...overrides,
  };
}

function renderSelector(printerResult: PrinterMappingResult, onUpdatePrinterConfig = vi.fn()) {
  server.use(http.get('/api/v1/printers/:id/status', () => HttpResponse.json({ connected: true, state: 'IDLE' })));
  render(
    <PrinterSelector
      printers={printers}
      selectedPrinterIds={[1, 2]}
      onMultiSelect={vi.fn()}
      allowMultiple
      printerMappingResults={[printerResult, { ...printerResult, printerId: 2, printerName: 'Other', config: { useDefault: true, manualMappings: {}, autoConfigured: false } }]}
      filamentReqs={{ filaments: reqs }}
      onAutoConfigurePrinter={vi.fn()}
      onUpdatePrinterConfig={onUpdatePrinterConfig}
    />,
  );
  return { onUpdatePrinterConfig };
}

describe('PrinterSelector inline mapping editor', () => {
  it('offers exactly the trays the backend names eligible, by position and backend label', async () => {
    renderSelector(result());

    const select = await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' });
    const options = Array.from(select.querySelectorAll('option')).map((o) => o.textContent);

    // The PETG tray is not offered, and neither side's nozzle is filtered by the client: the
    // right-nozzle tray (B1) is offered for a left-nozzle slot because the backend listed it.
    expect(options).toEqual([
      'Select a loaded slot',
      'AMS-A1: Bambu PLA Matte Ivory White',
      'AMS-B1: Bambu PLA Basic Jade White',
    ]);
  });

  it('offers nothing but the empty choice when the backend lists no tray', async () => {
    renderSelector(result({ eligibleBySlot: new Map([[1, []]]) }));

    const select = await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' });
    expect(Array.from(select.querySelectorAll('option')).map((o) => o.textContent)).toEqual(['Select a loaded slot']);
    // Nothing to pick, so the picker is disabled rather than silently empty.
    expect(select).toBeDisabled();
  });

  it('leaves a manual pick clearable when the backend lists no tray', async () => {
    renderSelector(result({
      eligibleBySlot: new Map([[1, []]]),
      config: { useDefault: false, manualMappings: { 1: 0 }, autoConfigured: false },
    }));

    expect(await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' })).toBeEnabled();
  });

  it('keeps a pinned tray as the selected option when the eligible list is cleared', async () => {
    renderSelector(result({
      eligibleBySlot: new Map([[1, []]]),
      config: { useDefault: false, manualMappings: { 1: 4 }, autoConfigured: false },
    }));

    const select = await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' });
    expect(Array.from(select.querySelectorAll('option')).map((o) => o.getAttribute('value'))).toEqual(['', '4']);
    expect((select as HTMLSelectElement).value).toBe('4');
  });

  it('labels a tray by its backend label alone until the printer status has loaded', async () => {
    renderSelector(result({ loadedFilaments: [] }));

    const select = await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' });
    expect(Array.from(select.querySelectorAll('option')).map((o) => o.textContent)).toEqual([
      'Select a loaded slot',
      'Bambu PLA Matte Ivory White',
      'Bambu PLA Basic Jade White',
    ]);
  });

  it('offers nothing while the backend has not answered', async () => {
    renderSelector(result({ eligibleBySlot: new Map() }));

    const select = await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' });
    expect(select.querySelectorAll('option')).toHaveLength(1);
  });

  it('pins the picked tray for the slot', async () => {
    const { onUpdatePrinterConfig } = renderSelector(result());

    const select = await screen.findByRole('combobox', { name: 'Bambu PLA Matte Ivory White filament profile' });
    fireEvent.change(select, { target: { value: '4' } });

    expect(onUpdatePrinterConfig).toHaveBeenCalledWith(1, {
      useDefault: false,
      manualMappings: { 1: 4 },
      autoConfigured: false,
    });
  });
});
