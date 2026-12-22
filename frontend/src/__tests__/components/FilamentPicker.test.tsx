/**
 * Tests for FilamentPicker: the "Filament to use" choice of one queue slot.
 *
 * Not searching it is Loaded now plus a Brand > Family > Series > Colour cascade; searching it is one flat
 * list. It displays what the backend sent and reports a choice.
 */

import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { screen, fireEvent, cleanup, within } from '@testing-library/react';
import { render } from '../utils';
import { FilamentPicker } from '../../components/PrintModal/FilamentPicker';
import type { FilamentChoice } from '../../components/PrintModal/FilamentPicker';
import type { AvailableFilament, FilamentSeries } from '../../api/client';

const series: FilamentSeries[] = [
  {
    brand: 'Bambu Lab', family: 'PLA', series_id: 'GFA00', series: 'Bambu PLA Basic', short_name: 'Basic',
    colours: [
      { name: 'Red', hex: '#C12E1F', hex2: null },
      { name: 'Arctic Whisper', hex: '#9CDBD9', hex2: '#FFFFFF' },
    ],
  },
  {
    brand: 'Bambu Lab', family: 'PLA', series_id: 'GFA01', series: 'Bambu PLA Matte', short_name: 'Matte',
    colours: [
      { name: 'Scarlet Red', hex: '#BB3D43', hex2: null },
      { name: 'Charcoal', hex: '#000000', hex2: null },
    ],
  },
  {
    brand: 'Bambu Lab', family: 'PLA-CF', series_id: 'GFA50', series: 'Bambu PLA-CF', short_name: 'PLA-CF',
    colours: [{ name: 'Black', hex: '#000000', hex2: null }],
  },
  {
    brand: 'eSUN', family: 'PLA', series_id: 'GFL03', series: 'eSUN PLA+', short_name: 'PLA+',
    colours: [{ name: 'Cyan', hex: '#00FFFF', hex2: null }],
  },
];

const loadedCharcoal: AvailableFilament = {
  type: 'PLA', color: '#000000', tray_info_idx: 'GFA01', tray_sub_brands: '', extruder_id: null,
  label: 'Bambu PLA Matte Charcoal', series: 'Bambu PLA Matte', colour_name: 'Charcoal', colour_name_reason: null,
  eligible_slot_ids: [1],
};

const onChange = vi.fn();

function Picker(
  props: { value?: FilamentChoice; series?: FilamentSeries[]; seriesError?: boolean; loaded?: AvailableFilament[] } = {},
) {
  return (
    <FilamentPicker
      value={props.value}
      slotType="PLA"
      ariaLabel="Filament to use for PLA"
      loaded={props.loaded ?? [loadedCharcoal]}
      series={'series' in props ? props.series : series}
      seriesError={props.seriesError}
      onChange={onChange}
    />
  );
}

const open = () => fireEvent.click(screen.getByRole('button', { name: 'Filament to use for PLA' }));
const options = () => within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent);
const choose = (name: string) => fireEvent.click(screen.getByRole('option', { name }));
const search = () => screen.getByRole('combobox');

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('FilamentPicker', () => {
  describe('browsing', () => {
    it('opens on the sliced filament, what is loaded now and the brands', () => {
      render(<Picker />);
      open();

      expect(options()).toEqual(['Use Sliced Filament', 'Bambu PLA Matte Charcoal', 'Bambu Lab', 'eSUN']);
      expect(screen.getByText('Loaded now')).toBeInTheDocument();
      expect(screen.getByText('Catalogue')).toBeInTheDocument();
    });

    it('drills down brand, family, series and colour, then reports the colour with its series', () => {
      render(<Picker />);
      open();

      choose('Bambu Lab');
      expect(options()).toEqual(['PLA', 'PLA-CF']);
      choose('PLA');
      expect(options()).toEqual(['Basic', 'Matte']);
      choose('Matte');
      expect(options()).toEqual(['Scarlet Red', 'CharcoalLoaded now']);
      choose('Scarlet Red');

      expect(onChange).toHaveBeenCalledWith({ type: 'PLA', color: '#BB3D43', tray_info_idx: 'GFA01' });
      expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    });

    it('shows where you are and goes back a level from the breadcrumb', () => {
      render(<Picker />);
      open();
      choose('Bambu Lab');
      choose('PLA');

      expect(screen.getByText('Bambu Lab')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Back' }));
      expect(options()).toEqual(['PLA', 'PLA-CF']);
      fireEvent.click(screen.getByRole('button', { name: 'Catalogue' }));
      expect(options()).toContain('eSUN');
    });

    it('goes up a level with Backspace in an empty search', () => {
      render(<Picker />);
      open();
      choose('Bambu Lab');
      choose('PLA');

      fireEvent.keyDown(search(), { key: 'Backspace' });

      expect(options()).toEqual(['PLA', 'PLA-CF']);
    });

    it('marks a colour that is loaded now', () => {
      render(<Picker />);
      open();
      choose('Bambu Lab');
      choose('PLA');
      choose('Matte');

      expect(screen.getByRole('option', { name: /Charcoal/ })).toHaveTextContent('Loaded now');
      expect(screen.getByRole('option', { name: /Scarlet Red/ })).not.toHaveTextContent('Loaded now');
    });

    it('reopens at the series of the catalogue filament already chosen, which is ticked', () => {
      render(<Picker value={{ type: 'PLA', color: '#BB3D43', tray_info_idx: 'GFA01' }} />);
      open();

      expect(options()).toEqual(['Scarlet Red', 'CharcoalLoaded now']);
      expect(screen.getByRole('option', { name: /Scarlet Red/ })).toHaveAttribute('aria-selected', 'true');
    });

    it('offers a loaded filament with its series, and clears the override with the sliced filament', () => {
      render(<Picker value={{ type: 'PLA', color: '#BB3D43', tray_info_idx: 'GFA01' }} />);
      open();
      fireEvent.click(screen.getByRole('button', { name: 'Catalogue' }));

      choose('Bambu PLA Matte Charcoal');
      expect(onChange).toHaveBeenLastCalledWith({ type: 'PLA', color: '#000000', tray_info_idx: 'GFA01' });

      open();
      fireEvent.click(screen.getByRole('button', { name: 'Catalogue' }));
      choose('Use Sliced Filament');
      expect(onChange).toHaveBeenLastCalledWith(null);
    });
  });

  describe('searching', () => {
    it('replaces the cascade with one flat list of loaded and catalogue matches', () => {
      render(<Picker />);
      open();

      fireEvent.change(search(), { target: { value: 'matte' } });

      expect(options()).toEqual([
        'Bambu PLA Matte Charcoal',
        'Bambu PLA Matte Scarlet RedBambu Lab › Matte › Scarlet Red',
        'Bambu PLA Matte CharcoalBambu Lab › Matte › Charcoal',
      ]);
    });

    it('needs every word to match, in any order, case-insensitively', () => {
      render(<Picker />);
      open();

      fireEvent.change(search(), { target: { value: 'RED matte' } });

      expect(options()).toEqual(['Bambu PLA Matte Scarlet RedBambu Lab › Matte › Scarlet Red']);
    });

    it('finds a colour by hex', () => {
      render(<Picker />);
      open();

      fireEvent.change(search(), { target: { value: '#00ffff' } });

      expect(options()).toEqual(['eSUN PLA+ CyaneSUN › PLA+ › Cyan']);
    });

    it('says when nothing matches', () => {
      render(<Picker />);
      open();

      fireEvent.change(search(), { target: { value: 'zzz' } });

      expect(screen.getByText(/No catalogue match for “zzz”/)).toBeInTheDocument();
      expect(screen.queryAllByRole('option')).toHaveLength(0);
    });

    it('returns to the level it was on when the search is cleared', () => {
      render(<Picker />);
      open();
      choose('Bambu Lab');

      fireEvent.change(search(), { target: { value: 'red' } });
      fireEvent.change(search(), { target: { value: '' } });

      expect(options()).toEqual(['PLA', 'PLA-CF']);
    });

    it('stops at 40 results and asks for a narrower search', () => {
      const many: FilamentSeries[] = [
        { ...series[0], colours: Array.from({ length: 45 }, (_, i) => ({ name: `Shade ${i}`, hex: '#112233', hex2: null })) },
      ];
      render(<Picker series={many} />);
      open();

      fireEvent.change(search(), { target: { value: 'shade' } });

      expect(screen.getAllByRole('option')).toHaveLength(40);
      expect(screen.getByText('5 more. Refine your search.')).toBeInTheDocument();
    });
  });

  describe('keyboard', () => {
    it('moves with the arrows, opens a branch and selects a colour with Enter', () => {
      render(<Picker />);
      open();

      fireEvent.keyDown(search(), { key: 'End' });
      fireEvent.keyDown(search(), { key: 'ArrowUp' });
      fireEvent.keyDown(search(), { key: 'Enter' }); // Bambu Lab
      expect(options()).toEqual(['PLA', 'PLA-CF']);

      fireEvent.keyDown(search(), { key: 'Enter' }); // PLA
      fireEvent.keyDown(search(), { key: 'ArrowDown' });
      fireEvent.keyDown(search(), { key: 'Enter' }); // Matte
      fireEvent.keyDown(search(), { key: 'ArrowDown' });
      fireEvent.keyDown(search(), { key: 'Enter' }); // Charcoal

      expect(onChange).toHaveBeenCalledWith({ type: 'PLA', color: '#000000', tray_info_idx: 'GFA01' });
    });

    it('wraps around at either end and names the active option', () => {
      render(<Picker />);
      open();

      fireEvent.keyDown(search(), { key: 'ArrowUp' });

      const active = search().getAttribute('aria-activedescendant');
      expect(document.getElementById(active!)).toHaveTextContent('eSUN');
    });

    it('keeps the focus in the search when a row is clicked, so Escape still closes only the picker', async () => {
      const user = userEvent.setup();
      const onWindowKeyDown = vi.fn();
      window.addEventListener('keydown', onWindowKeyDown);
      render(<Picker />);
      open();
      search().focus();

      await user.click(screen.getByRole('option', { name: 'Bambu Lab' }));
      expect(search()).toHaveFocus();
      await user.keyboard('{Escape}');

      expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
      expect(onWindowKeyDown).not.toHaveBeenCalled();
      window.removeEventListener('keydown', onWindowKeyDown);
    });

    it('closes on Tab and gives the focus back to the button, for Tab to carry on from', () => {
      render(<Picker />);
      open();

      expect(fireEvent.keyDown(search(), { key: 'Tab' })).toBe(true);

      expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Filament to use for PLA' })).toHaveFocus();
    });

    it('closes with Escape and gives the focus back to the button', () => {
      render(<Picker />);
      open();

      fireEvent.keyDown(search(), { key: 'Escape' });

      expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Filament to use for PLA' })).toHaveFocus();
    });
  });

  describe('a loaded filament without a series', () => {
    it('is listed and marked "No series", unlike one with a series', () => {
      const bare = { ...loadedCharcoal, color: '#1E90FF', tray_info_idx: '', label: 'PLA #1E90FF' };
      render(<Picker loaded={[loadedCharcoal, bare]} />);
      open();

      expect(screen.getByRole('option', { name: /PLA #1E90FF/ })).toHaveTextContent('No series');
      expect(screen.getByText('No series')).toHaveClass('text-red-400');
      expect(screen.getByRole('option', { name: /Charcoal/ })).not.toHaveTextContent('No series');
    });
  });

  describe('a clear filament', () => {
    const black = { ...loadedCharcoal, color: '#000000' };
    const clear = { ...loadedCharcoal, color: '#00000000', label: 'Bambu PLA Matte Clear' };

    it('is not the same choice as black', () => {
      render(<Picker loaded={[clear, black]} value={{ type: 'PLA', color: '#000000', tray_info_idx: 'GFA01' }} />);
      expect(screen.getByRole('button', { name: 'Filament to use for PLA' })).toHaveTextContent(black.label);

      fireEvent.click(screen.getByRole('button', { name: 'Filament to use for PLA' }));
      fireEvent.change(search(), { target: { value: 'matte' } });

      expect(screen.getByRole('option', { name: /Matte Clear/ })).toHaveAttribute('aria-selected', 'false');
    });

    it('does not mark the catalogue black as loaded', () => {
      render(<Picker loaded={[clear]} />);
      open();
      for (const name of ['Bambu Lab', 'PLA', 'Matte']) fireEvent.click(screen.getByRole('option', { name }));

      expect(screen.getByRole('option', { name: /Charcoal/ })).not.toHaveTextContent('Loaded now');
    });
  });

  it('is never hidden with visibility, which would stop the search taking the focus', () => {
    // jsdom focuses hidden elements and browsers do not, so this checks the style, not the focus.
    const seen: string[] = [];
    const focus = vi.spyOn(HTMLElement.prototype, 'focus').mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute('role') === 'combobox') seen.push(this.closest<HTMLElement>('[style]')!.style.visibility);
    });
    render(<Picker />);
    open();

    expect(seen).toEqual(['']);
    focus.mockRestore();
  });

  it('has no catalogue heading for a material with no catalogue colours', () => {
    render(<Picker series={[]} />);
    open();

    expect(screen.queryByText('Catalogue')).not.toBeInTheDocument();
  });

  describe('in a short window', () => {
    afterEach(() => vi.restoreAllMocks());

    it.each([
      ['below', 100, { top: '124px', maxHeight: '468px' }],
      ['below, limited', 280, { top: '304px', maxHeight: '288px' }],
      ['above, limited', 320, { top: '8px', maxHeight: '308px' }],
    ])('stays inside the window: %s', (_name, triggerTop, style) => {
      vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(600);
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(335);
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
        { top: triggerTop, bottom: triggerTop + 20, left: 10, right: 210, width: 200, height: 20 } as DOMRect,
      );
      render(<Picker />);
      open();

      expect(screen.getByRole('listbox').parentElement).toHaveStyle(style);
    });
  });

  describe('the catalogue', () => {
    it.each([
      ['loading', { series: undefined }, 'Loading the catalogue…'],
      ['failed', { series: undefined, seriesError: true }, 'Could not load the filament catalogue.'],
    ])('does not report no match while the catalogue is %s', (_name, props, message) => {
      render(<Picker {...props} />);
      open();

      fireEvent.change(search(), { target: { value: 'matte red' } });

      expect(screen.getByText(message)).toBeInTheDocument();
      expect(screen.queryByText(/No catalogue match/)).not.toBeInTheDocument();
    });

    it('says it is loading, while loaded filaments stay available', () => {
      render(<Picker series={undefined} />);
      open();

      expect(screen.getByText('Loading the catalogue…')).toBeInTheDocument();
      expect(options()).toEqual(['Use Sliced Filament', 'Bambu PLA Matte Charcoal']);
    });

    it('says when it could not be loaded', () => {
      render(<Picker series={undefined} seriesError />);
      open();

      expect(screen.getByText('Could not load the filament catalogue.')).toBeInTheDocument();
    });

    it('names a chosen catalogue filament by its series and colour', () => {
      render(<Picker value={{ type: 'PLA', color: '#BB3D43', tray_info_idx: 'GFA01' }} />);

      expect(screen.getByRole('button', { name: 'Filament to use for PLA' })).toHaveTextContent('Bambu PLA Matte Scarlet Red');
    });
  });
});
