/**
 * Tests for the FilamentOverride component.
 *
 * FilamentOverride allows users to override the 3MF's original filament
 * choices with filaments available across printers of the selected model.
 */

import type { ComponentProps } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { screen, fireEvent, cleanup } from '@testing-library/react';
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
      render(
        <Override
          filamentReqs={undefined}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      expect(screen.queryByText('Filament Requirements')).not.toBeInTheDocument();
    });

    it('returns null when filaments array is empty', () => {
      render(
        <Override
          filamentReqs={{ filaments: [] }}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      expect(screen.queryByText('Filament Requirements')).not.toBeInTheDocument();
    });

    it('shows the sliced profile as the default when no alternatives are available', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={[]}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      expect(screen.getByText('Filament Requirements')).toBeInTheDocument();
      const select = screen.getByRole('combobox');
      expect(select).toBeDisabled();
      expect(select.querySelector('option[value=""]')?.textContent).toBe('Use Sliced Filament');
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
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      // The grams text "25g" is on the small line under the type label
      expect(screen.getByText(/#FF0000 · 25g$/)).toBeInTheDocument();
      // The requirements heading confirms the section renders
      expect(screen.getByText('Filament Requirements')).toBeInTheDocument();
    });

    it('renders override dropdown for each slot', () => {
      const twoSlotReqs: FilamentReqsData = {
        filaments: [
          { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5 },
          { slot_id: 2, type: 'PLA', color: '#00FF00', used_grams: 10, used_meters: 3.2 },
        ],
      };

      render(
        <Override
          filamentReqs={twoSlotReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      const selects = screen.getAllByRole('combobox');
      expect(selects).toHaveLength(2);
    });
  });

  describe('eligible filaments', () => {
    it('only lists the filaments the backend marks eligible for the slot', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      const select = screen.getByRole('combobox');
      const options = select.querySelectorAll('option');

      // 1 default "Original" option + 2 PLA options (not PETG)
      expect(options).toHaveLength(3);

      // Verify no PETG option values exist
      const optionValues = Array.from(options).map((o) => o.getAttribute('value'));
      expect(optionValues).not.toContain('PETG|#0000FF');
    });

    it('shows all same-type options regardless of color', () => {
      const threeColorAvailable = [filament('PLA', '#FF0000'), filament('PLA', '#00FF00'), filament('PLA', '#FFFFFF')];

      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={threeColorAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      const select = screen.getByRole('combobox');
      const options = select.querySelectorAll('option');

      // 1 default "Original" option + 3 PLA color options
      expect(options).toHaveLength(4);
    });
  });

  describe('names', () => {
    it('names each option by the label the backend sent', () => {
      const named = [
        filament('PLA', '#FFFFFF', { label: 'Bambu PLA Matte Ivory White', series: 'Bambu PLA Matte', colour_name: 'Ivory White' }),
        filament('PLA', '#FFFFFE', { label: 'Bambu PLA Basic Jade White', series: 'Bambu PLA Basic', colour_name: 'Jade White' }),
      ];

      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={named} overrides={{}} onChange={mockOnChange} />);

      const options = Array.from(screen.getByRole('combobox').querySelectorAll('option'));
      expect(options.map((o) => o.textContent)).toEqual([
        'Use Sliced Filament',
        'Bambu PLA Matte Ivory White',
        'Bambu PLA Basic Jade White',
      ]);
    });

    it('does not name a colour or a series itself, whatever tray_sub_brands says', () => {
      const named = [filament('PLA', '#FFFFFF', { tray_sub_brands: 'PLA Matte', label: 'Backend Label' })];

      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={named} overrides={{}} onChange={mockOnChange} />);

      const option = screen.getByText('Backend Label');
      expect(option).toHaveAttribute('value', 'PLA|#FFFFFF');
      expect(screen.queryByText(/PLA Matte/)).not.toBeInTheDocument();
    });
  });

  describe('nozzle and material', () => {
    it('lists exactly what the backend marks eligible, with no nozzle or material rule of its own', () => {
      const nozzleReqs: FilamentReqsData = {
        filaments: [
          { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5, nozzle_id: 0 },
        ],
      };

      // The backend left the left-nozzle filament out, and offered a right-nozzle one and one with no extruder.
      const available = [
        filament('PLA', '#FF0000', { extruder_id: 0 }),
        filament('PLA', '#00FF00', { extruder_id: 1, eligible_slot_ids: [] }),
        filament('PLA', '#FFFFFF', { extruder_id: null }),
      ];

      render(<Override filamentReqs={nozzleReqs} availableFilaments={available} overrides={{}} onChange={mockOnChange} />);

      const optionValues = Array.from(screen.getByRole('combobox').querySelectorAll('option')).map((o) => o.getAttribute('value'));
      expect(optionValues).toEqual(['', 'PLA|#FF0000', 'PLA|#FFFFFF']);
    });

    it('offers a filament the backend marked eligible even when its type differs from the slot', () => {
      // The PA-CF family is one material to the matcher; the component does not compare types.
      const reqs: FilamentReqsData = {
        filaments: [{ slot_id: 1, type: 'PAHT-CF', color: '#000000', used_grams: 5, used_meters: 1 }],
      };

      render(
        <Override
          filamentReqs={reqs}
          availableFilaments={[filament('PA12-CF', '#000000')]}
          overrides={{}}
          onChange={mockOnChange}
        />,
      );

      expect(screen.getByRole('combobox').querySelectorAll('option')).toHaveLength(2);
    });

    it('rates each slot on its own eligible filaments', () => {
      const reqs: FilamentReqsData = {
        filaments: [
          { slot_id: 1, type: 'PLA', color: '#FF0000', used_grams: 25, used_meters: 8.5 },
          { slot_id: 2, type: 'PETG', color: '#0000FF', used_grams: 10, used_meters: 3.2 },
        ],
      };

      render(<Override filamentReqs={reqs} availableFilaments={defaultAvailable.map((f) => (f.type === 'PETG' ? { ...f, eligible_slot_ids: [2] } : f))} overrides={{}} onChange={mockOnChange} />);

      const [first, second] = screen.getAllByRole('combobox');
      expect(first.querySelectorAll('option')).toHaveLength(3);
      expect(second.querySelectorAll('option')).toHaveLength(2);
    });
  });

  describe('interactions', () => {
    it('calls onChange when selecting an override', () => {
      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={{}}
          onChange={mockOnChange}
        />
      );

      const select = screen.getByRole('combobox');
      fireEvent.change(select, { target: { value: 'PLA|#00FF00' } });

      expect(mockOnChange).toHaveBeenCalledWith({
        1: { type: 'PLA', color: '#00FF00' },
      });
    });

    it('calls onChange to remove override when selecting original', () => {
      const activeOverrides = {
        1: { type: 'PLA', color: '#00FF00' },
      };

      render(
        <Override
          filamentReqs={defaultFilamentReqs}
          availableFilaments={defaultAvailable}
          overrides={activeOverrides}
          onChange={mockOnChange}
        />
      );

      const select = screen.getByRole('combobox');
      fireEvent.change(select, { target: { value: '' } });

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
      expect(screen.getByRole('combobox', { name: 'Filament to use for PLA Matte Charcoal' })).toBeInTheDocument();
    });

    it('falls back to the material type when a slot has no label', () => {
      render(<Override filamentReqs={defaultFilamentReqs} availableFilaments={defaultAvailable} overrides={{}} onChange={mockOnChange} />);

      expect(screen.getByRole('combobox', { name: 'Filament to use for PLA' })).toBeInTheDocument();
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
          overrides={{ 1: { type: 'PLA', color: '#00FF00' } }}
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
});
