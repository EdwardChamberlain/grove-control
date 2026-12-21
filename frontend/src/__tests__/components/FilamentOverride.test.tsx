/**
 * Tests for the FilamentOverride component.
 *
 * FilamentOverride allows users to override the 3MF's original filament
 * choices with filaments available across printers of the selected model.
 */

import type { ComponentProps } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { screen, fireEvent, cleanup, within } from '@testing-library/react';
import { render } from '../utils';
import { FilamentOverride } from '../../components/PrintModal/FilamentOverride';
import type { FilamentReqsData } from '../../components/PrintModal/types';
import type { AvailableFilament } from '../../api/client';

const defaultFilamentReqs: FilamentReqsData = {
  filaments: [
    { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5 },
  ],
};

/**
 * An available filament as the backend sends it: named (label, series, colour_name) and with the job
 * slots it may be offered for. The component renders these and decides nothing itself.
 */
function filament(
  type: string,
  color: string,
  extra: Partial<AvailableFilament> = {},
): AvailableFilament {
  return {
    type,
    color,
    tray_info_idx: 'GFA00',
    tray_sub_brands: '',
    extruder_id: null,
    series: `Series ${type}`,
    colour_name: color,
    colour_name_reason: null,
    label: `Series ${type} ${color}`,
    eligible_slot_ids: [1],
    ...extra,
  };
}

// Slot 1 is PLA: the backend marks the two PLA filaments eligible for it, and not the PETG one.
const defaultAvailable = [
  filament('PLA', '#FF0000'),
  filament('PLA', '#00FF00'),
  filament('PETG', '#0000FF', { eligible_slot_ids: [] }),
];

const mockOnChange = vi.fn();

/** The picker button of a slot, named as the table names it. */
const picker = (name = 'PLA') => screen.getByRole('button', { name: `Filament to use for ${name}` });

/** Open a slot's picker and return the texts of its options. */
const optionsOf = (name = 'PLA') => {
  fireEvent.click(picker(name));
  return within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent);
};

/** FilamentOverride with both checks on, unless a test says otherwise. */
function Override(props: Partial<ComponentProps<typeof FilamentOverride>> & Pick<ComponentProps<typeof FilamentOverride>, 'filamentReqs' | 'availableFilaments' | 'overrides' | 'onChange'>) {
  return (
    <FilamentOverride
      slotChecks={() => ({ series: true, color: true })}
      onSlotChecksChange={vi.fn()}
      {...props}
    />
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('FilamentOverride', () => {
  describe('rendering', () => {
    it('returns null when filamentReqs is undefined', () => {
      render(<Override filamentReqs={undefined} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      expect(screen.queryByText('Filament Requirements')).not.toBeInTheDocument();
    });

    it('returns null when filaments array is empty', () => {
      render(<Override filamentReqs={{ filaments: [] }} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      expect(screen.queryByText('Filament Requirements')).not.toBeInTheDocument();
    });

    it('shows the sliced profile as the default and offers it as the first option', () => {
      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={[]} overrides={{}} onChange={mockOnChange} />);

      expect(screen.getByText('Filament Requirements')).toBeInTheDocument();
      expect(picker()).toHaveTextContent('Use Sliced Filament');
      expect(optionsOf()[0]).toBe('Use Sliced Filament');
    });

    it('shows the configured default filament cost estimate', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
          currencySymbol="$"
          defaultCostPerKg={20}
        />
      );

      expect(screen.getByText('$0.50')).toBeInTheDocument();
    });

    it('renders filament slot with type and grams', () => {
      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      // The grams text "25g" is on the small line under the type label
      expect(screen.getByText(/#FF0000 · 25g$/)).toBeInTheDocument();
      // The requirements heading confirms the section renders
      expect(screen.getByText('Filament Requirements')).toBeInTheDocument();
    });

    it('renders a picker for each slot', () => {
      const twoSlotReqs: FilamentReqsData = {
        filaments: [
          { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5 },
          { slot_id: 2, type: 'PLA', color: '#00FF00', used_grams: 10, used_meters: 3.2 },
        ],
      };

      render(<Override filamentReqs={twoSlotReqs} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      expect(screen.getAllByRole('button', { name: /^Filament to use for/ })).toHaveLength(2);
    });
  });

  describe('loaded filaments', () => {
    it('only lists the filaments the backend marks eligible for the slot', () => {
      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      // The default option, then the two PLA filaments but not the PETG one.
      expect(optionsOf()).toEqual(['Use Sliced Filament', 'Series PLA #FF0000', 'Series PLA #00FF00']);
    });

    it('names each option by the label the backend sent', () => {
      const named = [
        filament('PLA', '#FFFFFF', { label: 'Bambu PLA Matte Ivory White', series: 'Bambu PLA Matte', colour_name: 'Ivory White' }),
        filament('PLA', '#FFFFFE', { label: 'Bambu PLA Basic Jade White', series: 'Bambu PLA Basic', colour_name: 'Jade White' }),
      ];

      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={named} overrides={{}} onChange={mockOnChange} />);

      expect(optionsOf()).toEqual(['Use Sliced Filament', 'Bambu PLA Matte Ivory White', 'Bambu PLA Basic Jade White']);
    });

    it('does not name a colour or a series itself, whatever tray_sub_brands says', () => {
      const named = [filament('PLA', '#FFFFFF', { tray_sub_brands: 'PLA Matte', label: 'Backend Label' })];

      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={named} overrides={{}} onChange={mockOnChange} />);

      expect(optionsOf()).toContain('Backend Label');
      expect(screen.queryByText(/PLA Matte/)).not.toBeInTheDocument();
    });

    it('lists exactly what the backend marks eligible, with no nozzle or material rule of its own', () => {
      const nozzleReqs: FilamentReqsData = {
        filaments: [{ slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5, nozzle_id: 0 }],
      };

      // The backend left the left-nozzle filament out, and offered a right-nozzle one and one with no extruder.
      const available = [
        filament('PLA', '#FF0000', { extruder_id: 0 }),
        filament('PLA', '#00FF00', { extruder_id: 1, eligible_slot_ids: [] }),
        filament('PLA', '#FFFFFF', { extruder_id: null }),
      ];

      render(<Override filamentReqs={nozzleReqs} availableFilaments={available} overrides={{}} onChange={mockOnChange} />);

      expect(optionsOf()).toEqual(['Use Sliced Filament', 'Series PLA #FF0000', 'Series PLA #FFFFFF']);
    });

    it('offers a filament the backend marked eligible even when its type differs from the slot', () => {
      // The PA-CF family is one material to the matcher; the component does not compare types.
      const reqs: FilamentReqsData = {
        filaments: [{ slot_id: 1, type: 'PAHT-CF', color: '#000000', used_grams: 5, used_meters: 1 }],
      };

      render(<Override filamentReqs={reqs} availableFilaments={[filament('PA12-CF', '#000000')]} overrides={{}} onChange={mockOnChange} />);

      expect(optionsOf('PAHT-CF')).toHaveLength(2);
    });

    it('rates each slot on its own eligible filaments', () => {
      const reqs: FilamentReqsData = {
        filaments: [
          { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5, label: 'First' },
          { slot_id: 2, type: 'PETG', color: '#0000FF', used_grams: 10, used_meters: 3.2, label: 'Second' },
        ],
      };
      const available = defaultAvailable.map((f) => (f.type === 'PETG' ? { ...f, eligible_slot_ids: [2] } : f));

      render(<Override filamentReqs={reqs} availableFilaments={available} overrides={{}} onChange={mockOnChange} />);

      expect(optionsOf('First')).toHaveLength(3);
      fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Escape' });
      expect(optionsOf('Second')).toHaveLength(2);
    });
  });

  describe('interactions', () => {
    it('keeps the series ID of a loaded filament when it is chosen', () => {
      const available = [filament('PLA', '#00FF00', { tray_info_idx: 'GFA01', label: 'Bambu PLA Matte Grass Green' })];

      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={available} overrides={{}} onChange={mockOnChange} />);
      optionsOf();
      fireEvent.click(screen.getByRole('option', { name: 'Bambu PLA Matte Grass Green' }));

      expect(mockOnChange).toHaveBeenCalledWith({ 1: { type: 'PLA', color: '#00FF00', tray_info_idx: 'GFA01' } });
    });

    it('removes the override when the sliced filament is chosen again', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{ 1: { type: 'PLA', color: '#00FF00', tray_info_idx: 'GFA00' } }}
          onChange={mockOnChange}
        />
      );

      optionsOf();
      fireEvent.click(screen.getByRole('option', { name: 'Use Sliced Filament' }));

      expect(mockOnChange).toHaveBeenCalledWith({});
    });
  });

  describe('sliced filament names and checks', () => {
    it('names a slot by the label the backend resolved (replaces #1718 client-side SKU lookup)', () => {
      const reqs: FilamentReqsData = {
        filaments: [
          {
            slot_id: 1, type: 'PLA', color: '#1A1A1A', used_grams: 25, used_meters: 8.5,
            tray_info_idx: 'GFA01', label: 'PLA Matte Charcoal',
          },
        ],
      };

      render(<Override filamentReqs={reqs} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      expect(screen.getByText('PLA Matte Charcoal')).toBeInTheDocument();
      expect(picker('PLA Matte Charcoal')).toBeInTheDocument();
    });

    it('falls back to the material type when a slot has no label', () => {
      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      expect(picker('PLA')).toBeInTheDocument();
    });

    it('shows both checks on per slot and reports a change for that slot only', () => {
      const onSlotChecksChange = vi.fn();
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
          onSlotChecksChange={onSlotChecksChange}
        />,
      );

      const series = screen.getByRole('checkbox', { name: 'Match Series: PLA' });
      const colour = screen.getByRole('checkbox', { name: 'Match Colour: PLA' });
      expect(series).toBeChecked();
      expect(colour).toBeChecked();

      fireEvent.click(colour);
      expect(onSlotChecksChange).toHaveBeenCalledWith(1, { color: false });
      expect(onSlotChecksChange).not.toHaveBeenCalledWith(1, expect.objectContaining({ series: expect.anything() }));
    });

    it('keeps the checks usable when an override is picked (there is no pin in model mode)', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{ 1: { type: 'PLA', color: '#00FF00', tray_info_idx: 'GFA00' } }}
          onChange={mockOnChange}
        />,
      );

      expect(screen.getByRole('checkbox', { name: 'Match Series: PLA' })).toBeEnabled();
      expect(screen.getByRole('checkbox', { name: 'Match Colour: PLA' })).toBeEnabled();
    });

    it('shows a slot whose check is off as unchecked', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
          slotChecks={() => ({ series: false, color: true })}
        />,
      );

      expect(screen.getByRole('checkbox', { name: 'Match Series: PLA' })).not.toBeChecked();
      expect(screen.getByRole('checkbox', { name: 'Match Colour: PLA' })).toBeChecked();
    });
  });

  describe('a selection without a series', () => {
    const open = () => fireEvent.click(screen.getAllByRole('button', { name: /Filament to use for/i })[0]);
    const view = (override: { type: string; color: string; tray_info_idx?: string; storedSeriesOff?: boolean }) => {
      const onSlotChecksChange = vi.fn();
      render(
        <FilamentOverride
          filamentReqs={{ filaments: [{ slot_id: 1, type: 'PLA', color: '#FFFFFF', used_grams: 10, used_meters: 1 }] }}
          availableFilaments={[]}
          overrides={{ 1: override }}
          onChange={vi.fn()}
          slotChecks={() => ({ series: false, color: true })}
          onSlotChecksChange={onSlotChecksChange}
        />,
      );
      return onSlotChecksChange;
    };

    it('shows Any series instead of the Match Series check', () => {
      view({ type: 'PLA', color: '#123456', tray_info_idx: '' });

      expect(screen.getByText('Any series')).toBeInTheDocument();
      expect(screen.queryByRole('checkbox', { name: /Match Series/i })).not.toBeInTheDocument();
      expect(screen.getByRole('checkbox', { name: /Match Colour/i })).toBeChecked();
    });

    it('turns Match Series on again when the sliced filament is chosen', () => {
      const onSlotChecksChange = view({ type: 'PLA', color: '#123456', tray_info_idx: '' });

      open();
      fireEvent.click(screen.getByRole('option', { name: 'Use Sliced Filament' }));

      expect(onSlotChecksChange).toHaveBeenCalledWith(1, { series: true });
    });

    it('treats a stored setting equal to the sliced filament as the sliced one', () => {
      view({ type: 'PLA', color: '#FFFFFF' });

      expect(screen.getByRole('checkbox', { name: /Match Series/i })).not.toBeChecked();
      expect(screen.getByRole('button', { name: /Filament to use for/i })).toHaveTextContent('Use Sliced Filament');
    });
  });
});
