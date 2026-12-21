/**
 * Tests for the FilamentMapping table: its columns, the per-slot Match Series
 * and Match Colour checkboxes, manual picks, the L/R nozzle badge, and the
 * Filament Track Switch (FTS) handling (#1162).
 *
 * Which tray a slot gets, and which trays a manual pick may offer, are decided
 * by the backend matcher; the component is handed both (`trayBySlot` and
 * `eligibleBySlot`), so these tests do not match or compare anything.
 *
 * The FTS accessory routes any AMS slot to either extruder dynamically. When
 * present (printer status `fila_switch.installed === true`), the per-extruder
 * dropdown filter must be suppressed — otherwise the print modal's filament
 * dropdown is empty since the printer reports info bits 8-11 = 0xE
 * (uninitialized) for every AMS unit.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { server } from '../mocks/server';
import { FilamentMapping } from '../../components/PrintModal/FilamentMapping';
import type { PrinterStatus } from '../../api/client';
import type { MatchedTray } from '../../hooks/useFilamentMatch';

const mockFilamentReqs = {
  filaments: [
    // Required filament asks for the LEFT extruder (nozzle_id=1).
    // Without FTS the dropdown filter would only allow slots with extruderId=1.
    { slot_id: 1, type: 'PETG', color: '#00FF00', used_grams: 25, used_meters: 8.5, nozzle_id: 1 },
  ],
};

function createStatus(overrides: Partial<PrinterStatus>): PrinterStatus {
  return {
    id: 1,
    name: 'X2D',
    connected: true,
    state: 'IDLE',
    ams: [
      {
        id: 0,
        // Realistic FTS-installed bundle: AMS reports extruder bits 8-11 = 0xE,
        // so ams_extruder_map ends up empty.
        tray: [
          { id: 0, tray_type: 'PLA', tray_color: 'FF0000', tray_info_idx: 'GFA00', tray_sub_brands: 'Bambu PLA' },
          { id: 1, tray_type: 'PETG', tray_color: '00FF00', tray_info_idx: 'GFG00', tray_sub_brands: 'Bambu PETG' },
        ],
      },
    ],
    vt_tray: [],
    ams_extruder_map: {},
    ...overrides,
  } as PrinterStatus;
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});


const petgTray: MatchedTray = {
  global_tray_id: 1,
  label: 'Bambu PETG Basic Lime',
  series: 'Bambu PETG Basic',
  colour_name: 'Lime',
  colour_name_reason: null,
  color: '#00FF00',
  tray_info_idx: 'GFG00',
  extruder_id: null,
};

type Props = React.ComponentProps<typeof FilamentMapping>;

function renderMapping(overrides: Partial<Props> = {}) {
  const onManualMappingChange = vi.fn();
  const onSlotChecksChange = vi.fn();
  const props: Props = {
    printerId: 1,
    filamentReqs: mockFilamentReqs,
    manualMappings: {},
    onManualMappingChange,
    slotChecks: () => ({ series: true, color: true }),
    onSlotChecksChange,
    trayBySlot: new Map(),
    // What the backend offers for a pin: the PETG tray, not the PLA one also loaded.
    eligibleBySlot: new Map([[1, [petgTray]]]),
    currencySymbol: '$',
    defaultCostPerKg: 0,
    defaultExpanded: true,
    ...overrides,
  };
  render(<FilamentMapping {...props} />);
  return { onManualMappingChange, onSlotChecksChange };
}

function useStatus(overrides: Partial<PrinterStatus> = {}) {
  server.use(
    http.get('/api/v1/printers/:id/status', () => HttpResponse.json(createStatus(overrides))),
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

beforeEach(() => {
  server.use(
    http.get('/api/v1/inventory/assignments', () => HttpResponse.json([])),
  );
});

describe('FilamentMapping — table', () => {
  it('has the four columns and no status, select-all or reset controls', async () => {
    useStatus({ fila_switch: null });
    renderMapping();

    const headers = await screen.findAllByRole('columnheader');
    expect(headers.map((h) => h.textContent)).toEqual([
      'Sliced Filament',
      'Filament to use',
      'Match Series',
      'Match Colour',
    ]);
    // Two checkboxes per slot, none for "all"; no reset button, no status text.
    expect(screen.getAllByRole('checkbox')).toHaveLength(2);
    expect(screen.queryByRole('checkbox', { name: /all/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /reset/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Filament Available|Type not found|Color mismatch/)).not.toBeInTheDocument();
  });

  it('shows the label, grams, sliced ID and hex of each slot, and offers "Use Sliced Filament"', async () => {
    useStatus({ fila_switch: null });
    renderMapping({
      filamentReqs: {
        filaments: [{
          slot_id: 1, type: 'PETG', color: '#00FF00', used_grams: 25, used_meters: 8.5,
          tray_info_idx: 'GFG00', label: 'PETG Basic Green',
        }],
      },
    });

    const cell = (await screen.findByText(/PETG Basic Green/)).closest('td')!;
    expect(cell).toHaveTextContent('PETG Basic Green');
    expect(cell).toHaveTextContent('GFG00 · #00FF00 · 25g');
    expect(screen.getByRole('combobox')).toHaveTextContent('Use Sliced Filament');
  });

  it('checks both boxes for each slot by default and reports a change for that slot only', async () => {
    useStatus({ fila_switch: null });
    const { onSlotChecksChange } = renderMapping();

    const series = await screen.findByRole('checkbox', { name: 'Match Series: PETG' });
    const colour = screen.getByRole('checkbox', { name: 'Match Colour: PETG' });
    expect(series).toBeChecked();
    expect(colour).toBeChecked();

    fireEvent.click(series);
    expect(onSlotChecksChange).toHaveBeenCalledWith(1, { series: false });
    fireEvent.click(colour);
    expect(onSlotChecksChange).toHaveBeenCalledWith(1, { color: false });
  });

  it('names the column Match Series and explains it with an example', async () => {
    useStatus({ fila_switch: null });
    renderMapping();

    const tooltip = 'Same series, such as Bambu PLA Matte. Turn off to accept another brand of the same material.';
    const header = await screen.findByRole('columnheader', { name: 'Match Series' });
    expect(header).toHaveAttribute('title', tooltip);
    expect(screen.getByRole('checkbox', { name: 'Match Series: PETG' })).toHaveAttribute('title', tooltip);
    expect(screen.queryByText(/Match Finish/)).not.toBeInTheDocument();
  });

  it('explains Match Colour on its column and checkbox', async () => {
    useStatus({ fila_switch: null });
    renderMapping();

    const tooltip = 'Same colour: the first six hex digits (RRGGBB) must be identical, and transparent filament only matches transparent. Turn off to accept any colour.';
    const header = await screen.findByRole('columnheader', { name: 'Match Colour' });
    expect(header).toHaveAttribute('title', tooltip);
    expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG' })).toHaveAttribute('title', tooltip);
  });

  it('shows a long series and colour name whole, beside the nozzle badge', async () => {
    useStatus({ fila_switch: null });
    renderMapping({
      filamentReqs: {
        ...mockFilamentReqs,
        filaments: [{
          slot_id: 1, type: 'PLA', color: '#FFFFFF', used_grams: 25, used_meters: 8, nozzle_id: 1,
          tray_info_idx: 'GFL05', label: 'Overture Matte PLA Ivory White Deluxe Edition',
        }],
      },
    });

    const cell = (await screen.findByText(/Overture Matte PLA Ivory White Deluxe Edition/)).closest('td')!;
    expect(cell).toHaveTextContent('Overture Matte PLA Ivory White Deluxe Edition [L]');
  });

  it('turns the select blue and greys out both checkboxes for a manually picked tray', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ manualMappings: { 1: 1 } });

    const combobox = await screen.findByRole('combobox');
    await waitFor(() => expect(combobox).toHaveTextContent(/Bambu PETG/));
    expect(combobox.className).toMatch(/text-blue-400/);
    for (const name of ['Match Series: PETG', 'Match Colour: PETG']) {
      const box = screen.getByRole('checkbox', { name });
      expect(box).toBeDisabled();
      expect(box).not.toBeChecked();
    }
  });

  it('keeps the select neutral and the checkboxes enabled with no manual pick', async () => {
    useStatus({ fila_switch: null });
    renderMapping();

    const combobox = await screen.findByRole('combobox');
    expect(combobox.className).not.toMatch(/text-blue-400/);
    expect(screen.getByRole('checkbox', { name: 'Match Series: PETG' })).toBeEnabled();
    expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG' })).toBeEnabled();
  });

  it('picks a tray, and clears the pick when "Use Sliced Filament" is chosen', async () => {
    useStatus({ fila_switch: null });
    const { onManualMappingChange } = renderMapping();

    fireEvent.click(await screen.findByRole('combobox'));
    fireEvent.click(await screen.findByRole('option', { name: /Bambu PETG/ }));
    expect(onManualMappingChange).toHaveBeenCalledWith({ 1: 1 });

    cleanup();
    const second = renderMapping({ manualMappings: { 1: 1 } });
    fireEvent.click(await screen.findByRole('combobox'));
    fireEvent.click(await screen.findByRole('option', { name: 'Use Sliced Filament' }));
    expect(second.onManualMappingChange).toHaveBeenCalledWith({});
  });

  it('lists the eligible trays by the position and the label the backend named', async () => {
    useStatus({ fila_switch: null });
    renderMapping();

    fireEvent.click(await screen.findByRole('combobox'));
    expect(await screen.findByRole('option', { name: 'A2: Bambu PETG Basic Lime' })).toBeInTheDocument();
  });

  it('lists nothing but the eligible trays, whatever else is loaded', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ eligibleBySlot: new Map([[1, []]]) });

    // Nothing to pick, so the picker is disabled (as the model-based override picker is) rather than silently empty.
    const combobox = await screen.findByRole('combobox');
    expect(combobox).toBeDisabled();
    expect(Array.from(combobox.querySelectorAll('option')).map((o) => o.textContent)).toEqual(['Use Sliced Filament']);
  });

  it('keeps a manual pick clearable when the backend later lists no tray', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ eligibleBySlot: new Map([[1, []]]), manualMappings: { 1: 1 } });

    expect(await screen.findByRole('combobox')).toBeEnabled();
  });

  it('keeps a pinned tray as the selected option when the eligible list is cleared', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ eligibleBySlot: new Map([[1, []]]), manualMappings: { 1: 1 } });

    const combobox = await screen.findByRole('combobox');
    const options = Array.from(combobox.querySelectorAll('option'));
    expect(options.map((o) => o.getAttribute('value'))).toEqual(['', '1']);
    expect((combobox as HTMLSelectElement).value).toBe('1');
  });

  it('does not list the pinned tray twice when it is eligible', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ manualMappings: { 1: 1 } });

    const combobox = await screen.findByRole('combobox');
    expect(Array.from(combobox.querySelectorAll('option')).map((o) => o.getAttribute('value'))).toEqual(['', '1']);
    expect((combobox as HTMLSelectElement).value).toBe('1');
  });

  it('keeps the pin picker to the eligible list of its own slot', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ eligibleBySlot: new Map([[2, [petgTray]]]) });

    fireEvent.click(await screen.findByRole('combobox'));
    expect(screen.queryByRole('option', { name: /Bambu PETG/ })).not.toBeInTheDocument();
  });

  it('prices the tray the matcher chose', async () => {
    useStatus({ fila_switch: null });
    server.use(
      http.get('/api/v1/inventory/assignments', () => HttpResponse.json([
        { id: 1, printer_id: 1, ams_id: 0, tray_id: 1, spool_id: 1, spool: { id: 1, cost_per_kg: 20, label_weight: 1000, weight_used: 0 } },
      ])),
    );
    renderMapping({
      defaultCostPerKg: 10,
      trayBySlot: new Map([[1, petgTray]]),
    });

    // 25 g at 20 per kg from the matched tray's spool, not the 10 default.
    await waitFor(() => expect(screen.getByText('$0.50')).toBeInTheDocument());
  });
});

describe('FilamentMapping — matching unavailable', () => {
  it('says so when the preview failed, and keeps the rows as they are', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ matchError: true });

    expect(await screen.findByRole('status')).toHaveTextContent('Filament matching unavailable');
    expect(screen.getByRole('combobox')).toHaveTextContent('Use Sliced Filament');
    expect(screen.getByRole('checkbox', { name: 'Match Colour: PETG' })).toBeEnabled();
  });

  it('shows no notice when the preview worked', async () => {
    useStatus({ fila_switch: null });
    renderMapping();

    await screen.findByRole('combobox');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
  it('puts the weight on the small line after the series ID and colour, without brackets', async () => {
    useStatus({ fila_switch: null });
    renderMapping({
      filamentReqs: {
        filaments: [{
          slot_id: 1, type: 'PLA', color: '#BB3D43', used_grams: 36.5, used_meters: 12,
          tray_info_idx: 'GFA01', label: 'Bambu PLA Matte Red',
        }],
      },
    });

    const line = await screen.findByText('GFA01 · #BB3D43 · 36.5g');
    expect(line.textContent).not.toMatch(/[()]/);
    expect(screen.getByText('Bambu PLA Matte Red').textContent).not.toMatch(/36\.5|\(/);
  });

  it('shows just the weight on the small line when there is no series ID or colour', async () => {
    useStatus({ fila_switch: null });
    renderMapping({
      filamentReqs: {
        filaments: [{ slot_id: 1, type: 'PLA', color: '', used_grams: 7, used_meters: 2, label: 'Generic PLA' }],
      },
    });

    expect(await screen.findByText('7g')).toBeInTheDocument();
  });

});

describe('FilamentMapping — nozzle badge', () => {
  const dualReqs = (nozzleId?: number) => ({
    filaments: [{
      slot_id: 1, type: 'PETG', color: '#00FF00', used_grams: 12, used_meters: 4,
      label: 'PETG Basic Green', ...(nozzleId !== undefined ? { nozzle_id: nozzleId } : {}),
    }],
  });

  it('shows [L] after the name for the left nozzle', async () => {
    useStatus({ fila_switch: null, ams_extruder_map: { '0': 1 } });
    renderMapping({ filamentReqs: dualReqs(1) });

    const cell = (await screen.findByText(/PETG Basic Green/)).closest('td')!;
    expect(cell).toHaveTextContent('PETG Basic Green [L]');
  });

  it('shows [R] for the right nozzle', async () => {
    useStatus({ fila_switch: null, ams_extruder_map: { '0': 0 } });
    renderMapping({ filamentReqs: dualReqs(0) });

    const cell = (await screen.findByText(/PETG Basic Green/)).closest('td')!;
    expect(cell).toHaveTextContent('PETG Basic Green [R]');
  });

  it('shows no badge on a single-nozzle job', async () => {
    useStatus({ fila_switch: null });
    renderMapping({ filamentReqs: dualReqs() });

    const cell = (await screen.findByText(/PETG Basic Green/)).closest('td')!;
    expect(cell).toHaveTextContent('PETG Basic Green');
    expect(cell).not.toHaveTextContent(/\[[LR]\]/);
  });

  it('shows no badge with a filament switcher, where the nozzle is not a constraint', async () => {
    useStatus({
      fila_switch: { installed: true, in_slots: [-1, 1], out_extruders: [0, 1], stat: 0, info: 2 },
    });
    renderMapping({ filamentReqs: dualReqs(1) });

    const cell = (await screen.findByText(/PETG Basic Green/)).closest('td')!;
    expect(cell).toHaveTextContent('PETG Basic Green');
    expect(cell).not.toHaveTextContent(/\[[LR]\]/);
  });
});

describe('FilamentMapping — FTS routing', () => {
  it('shows same-material slots across FTS routes', async () => {
    useStatus({
      fila_switch: { installed: true, in_slots: [-1, 1], out_extruders: [0, 1], stat: 0, info: 2 },
    });
    renderMapping();

    // The tray the backend offers stays available despite the route, while the
    // PLA tray it left out is not offered as an unsafe manual override.
    const combobox = await screen.findByRole('combobox');
    await waitFor(() => expect(combobox).toHaveTextContent(/Use Sliced Filament/));
    fireEvent.click(combobox);
    expect(screen.getByRole('option', { name: /Bambu PETG/ })).toBeInTheDocument();
    expect(screen.queryByText(/Bambu PLA/)).not.toBeInTheDocument();

    // The slot currently fed into a track gets an [L]/[R] badge. AMS-0 slot 1
    // (global tray ID 1) is in fila_switch.in_slots[1], whose track terminates
    // at extruder 1 → the LEFT-nozzle short label appears in that option.
    expect(screen.getByRole('option', { name: /\[L\]/ })).toBeInTheDocument();
  });

  it('offers cross-extruder slots in the dropdown without FTS (#1722)', async () => {
    // The dropdown shows every tray the backend offers regardless of which
    // extruder it is wired to: the user may have loaded the filament on the
    // other side on purpose, and the printer accepts or rejects the mapping.
    useStatus({ fila_switch: null, ams_extruder_map: { '0': 0 } });  // AMS 0 → right nozzle
    renderMapping();  // the slot requires nozzle 1 (left)

    await waitFor(() => {
      expect(screen.getByText(/Bambu PETG/)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Bambu PLA/)).not.toBeInTheDocument();
  });
});
