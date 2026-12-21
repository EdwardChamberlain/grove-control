/**
 * Tests for the FilamentHoverCard component.
 * Focuses on fill level display and Spoolman source indicator.
 */

import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';

const navigateMock = vi.hoisted(() => vi.fn());
vi.mock('react-router-dom', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router-dom')>()),
  useNavigate: () => navigateMock,
}));
import userEvent from '@testing-library/user-event';
import { render, screen, fireEvent, waitFor } from '../utils';
import { FilamentHoverCard, EmptySlotHoverCard } from '../../components/FilamentHoverCard';
import { AmsSlotActions } from '../../components/printer/AmsCardParts';
import { resolveAmsSlotModel } from '../../components/printer/amsSlotModel';
import type { AMSTray } from '../../api/client';

const baseFilamentData = {
  profile: 'PLA Basic',
  colorName: 'Red' as string | null,
  colorHex: 'FF0000',
  family: 'PLA',
  series: 'Bambu PLA Basic',
  seriesId: 'GFA00',
  kFactor: '0.030',
  fillLevel: 75,
  trayUuid: 'A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4',
};

afterEach(() => {
  navigateMock.mockClear();
  vi.useRealTimers();
});

function renderWithHover(ui: React.ReactElement) {
  const result = render(ui);
  // Trigger hover to show the card
  const trigger = result.container.firstElementChild as HTMLElement;
  fireEvent.mouseEnter(trigger);
  return result;
}

describe('FilamentHoverCard', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  describe('fill level display', () => {
    it('shows fill percentage when fillLevel is set', async () => {
      renderWithHover(
        <FilamentHoverCard data={{ ...baseFilamentData, fillLevel: 75 }}>
          <div>trigger</div>
        </FilamentHoverCard>
      );

      vi.advanceTimersByTime(100);

      await waitFor(() => {
        expect(screen.getByText('75%')).toBeInTheDocument();
      });
    });

    it('shows dash when fillLevel is null', async () => {
      renderWithHover(
        <FilamentHoverCard data={{ ...baseFilamentData, fillLevel: null }}>
          <div>trigger</div>
        </FilamentHoverCard>
      );

      vi.advanceTimersByTime(100);

      await waitFor(() => {
        expect(screen.getByText('—')).toBeInTheDocument();
      });
    });

    it('shows 0% when fillLevel is zero', async () => {
      renderWithHover(
        <FilamentHoverCard data={{ ...baseFilamentData, fillLevel: 0 }}>
          <div>trigger</div>
        </FilamentHoverCard>
      );

      vi.advanceTimersByTime(100);

      await waitFor(() => {
        expect(screen.getByText('0%')).toBeInTheDocument();
      });
    });
  });

  describe('fill source badge transparency (#11)', () => {
    it('never shows a Spoolman-source badge — UI stays mode-agnostic', async () => {
      renderWithHover(
        <FilamentHoverCard data={{ ...baseFilamentData, fillLevel: 80, fillSource: 'spoolman' }}>
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('80%')).toBeInTheDocument();
        expect(screen.queryByText('(Spoolman)')).not.toBeInTheDocument();
      });
    });

    it('never shows an inventory-source badge — UI stays mode-agnostic', async () => {
      renderWithHover(
        <FilamentHoverCard data={{ ...baseFilamentData, fillLevel: 80, fillSource: 'inventory' }}>
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('80%')).toBeInTheDocument();
        expect(screen.queryByText('(Inv)')).not.toBeInTheDocument();
      });
    });

    it('does not render an empty source-label span when fillLevel is null', async () => {
      renderWithHover(
        <FilamentHoverCard data={{ ...baseFilamentData, fillLevel: null, fillSource: 'spoolman' }}>
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('—')).toBeInTheDocument();
        expect(screen.queryByText('(Spoolman)')).not.toBeInTheDocument();
        expect(screen.queryByText('(Inv)')).not.toBeInTheDocument();
      });
    });
  });

  describe('hover behavior', () => {
    it('does not show card when disabled', () => {
      renderWithHover(
        <FilamentHoverCard data={baseFilamentData} disabled>
          <div>trigger</div>
        </FilamentHoverCard>
      );

      vi.advanceTimersByTime(100);

      // Card should not be visible
      expect(screen.queryByText('PLA Basic')).not.toBeInTheDocument();
    });

    it('shows filament details on hover', async () => {
      renderWithHover(
        <FilamentHoverCard data={baseFilamentData}>
          <div>trigger</div>
        </FilamentHoverCard>
      );

      vi.advanceTimersByTime(100);

      await waitFor(() => {
        expect(screen.getByText('Red')).toBeInTheDocument();
        expect(screen.getByText('PLA Basic')).toBeInTheDocument();
        expect(screen.getByText('0.030')).toBeInTheDocument();
      });
    });
  });

  // The inventory section was previously hidden for `vendor === 'Bambu Lab'`
  // because BL spools were assumed to be managed entirely via RFID. #1133
  // removed that gate so users who don't want to scan a tag
  // can still pick a BL spool from inventory the same way they pick a
  // third-party one.
  describe('inventory section vendor visibility (#1133)', () => {
    it('shows the assign-spool button on a Bambu Lab slot when the spool is unassigned', async () => {
      const onAssign = vi.fn();
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          inventory={{ assignedSpool: null, onAssignSpool: onAssign }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText(/assign/i)).toBeInTheDocument();
      });
    });

    it('shows the unassign button on a Bambu Lab slot when an inventory spool is already assigned', async () => {
      // Regression guard: the original gate hid BOTH the assign and unassign
      // buttons for BL slots. A user who'd already assigned an inventory
      // spool to a BL slot couldn't undo it without dropping into the
      // inventory page directly.
      const onUnassign = vi.fn();
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          inventory={{
            assignedSpool: {
              id: 1,
              material: 'PLA',
              brand: 'Devil Design',
              color_name: 'Black',
            },
            onUnassignSpool: onUnassign,
          }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText(/unassign/i)).toBeInTheDocument();
      });
    });

    it('still shows the assign-spool button for a non-Bambu vendor (no behaviour change)', async () => {
      const onAssign = vi.fn();
      renderWithHover(
        <FilamentHoverCard
          data={{ ...baseFilamentData, series: 'Polymaker PLA', seriesId: 'GFX99' }}
          inventory={{ assignedSpool: null, onAssignSpool: onAssign }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText(/assign/i)).toBeInTheDocument();
      });
    });

    it('shows the assign-spool button as disabled when isAssigned=true', async () => {
      const onAssign = vi.fn();
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          inventory={{ assignedSpool: null, onAssignSpool: onAssign, isAssigned: true }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText(/assign/i)).toBeInTheDocument();
        expect(screen.getByText(/assign/i).closest('button')).toBeDisabled();
      });
    });

    it('does not call onAssignSpool when the button is disabled via isAssigned', async () => {
      const onAssign = vi.fn();
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          inventory={{ assignedSpool: null, onAssignSpool: onAssign, isAssigned: true }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => expect(screen.getByText(/assign/i)).toBeInTheDocument());
      const btn = screen.getByText(/assign/i).closest('button')!;
      btn.click();
      expect(onAssign).not.toHaveBeenCalled();
    });
  });

  // For RFID-synced BL spools, both spoolman.linkedSpoolId and
  // inventory.assignedSpool.id point to the same Spoolman spool. Rendering
  // both branches gave two identical "Open in Inventory" buttons. The
  // inventory-side button is suppressed when it would duplicate the
  // spoolman-side link.
  describe('"Open in Inventory" deduplication', () => {
    const inventorySpool = {
      id: 42,
      material: 'PLA',
      brand: 'eSun',
      color_name: 'Black',
    };

    it('shows only one Open in Inventory button when spoolman linkedSpoolId matches assignedSpool id', async () => {
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          spoolman={{ enabled: true, linkedSpoolId: 42 }}
          inventory={{ assignedSpool: inventorySpool }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('#42')).toBeInTheDocument();
      });
      expect(screen.queryAllByTitle(/Open in Inventory/)).toHaveLength(1);
    });

    it('shows two Open in Inventory buttons when spoolman and inventory point to different spools', async () => {
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          spoolman={{ enabled: true, linkedSpoolId: 99 }}
          inventory={{ assignedSpool: inventorySpool }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('#42')).toBeInTheDocument();
      });
      expect(screen.queryAllByTitle(/Open in Inventory/)).toHaveLength(2);
    });

    it('shows one Open in Inventory button when spoolman is absent but inventory spool is assigned', async () => {
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          inventory={{ assignedSpool: inventorySpool }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('#42')).toBeInTheDocument();
      });
      expect(screen.queryAllByTitle(/Open in Inventory/)).toHaveLength(1);
    });

    it('shows the spool ID in the assigned-spool block', async () => {
      renderWithHover(
        <FilamentHoverCard
          data={baseFilamentData}
          inventory={{ assignedSpool: inventorySpool }}
        >
          <div>trigger</div>
        </FilamentHoverCard>
      );
      vi.advanceTimersByTime(100);
      await waitFor(() => {
        expect(screen.getByText('#42')).toBeInTheDocument();
      });
    });
  });
});

describe('FilamentHoverCard layout A (#457)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  async function open(ui: React.ReactElement) {
    renderWithHover(ui);
    vi.advanceTimersByTime(100);
    await waitFor(() => expect(screen.getByTestId('filament-card-header')).toBeInTheDocument());
  }

  const matte = {
    ...baseFilamentData,
    colorName: 'Ivory White',
    colorHex: 'FFFFFFFF',
    series: 'Bambu PLA Matte',
    seriesId: 'GFA01',
  };

  it('names a known series colour in the header with the hex underneath, family and series in rows', async () => {
    await open(<FilamentHoverCard data={matte}><div>trigger</div></FilamentHoverCard>);

    const header = screen.getByTestId('filament-card-header');
    expect(header).toHaveTextContent('Ivory White');
    expect(header).toHaveTextContent('#FFFFFF');
    expect(screen.getByText('Family')).toBeInTheDocument();
    expect(screen.getByText('PLA')).toBeInTheDocument();
    expect(screen.getByText('Series')).toBeInTheDocument();
    expect(screen.getByText('Bambu PLA Matte')).toBeInTheDocument();
    expect(screen.getByText('GFA01')).toBeInTheDocument();
    expect(screen.queryByText('BBL')).not.toBeInTheDocument();
    expect(screen.queryByText('GEN')).not.toBeInTheDocument();
  });

  it('shows the hex as the title and a reason for a generic series', async () => {
    await open(
      <FilamentHoverCard data={{ ...baseFilamentData, colorName: null, colorReason: 'generic', series: 'Generic PLA', seriesId: 'GFL99' }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const header = screen.getByTestId('filament-card-header');
    expect(header).toHaveTextContent('#FF0000');
    expect(header).toHaveTextContent('No colour name for generic series');
  });

  it('shows the hex as the title and a reason for a series ID not in our table', async () => {
    await open(
      <FilamentHoverCard data={{ ...baseFilamentData, colorName: null, colorReason: 'unknown_series', series: 'PETG GFX99', seriesId: 'GFX99' }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByTestId('filament-card-header')).toHaveTextContent('Series ID not in our table');
    // The bold series text is "Unknown series" with the raw ID muted beside it, so the ID is not shown twice.
    expect(screen.getByText('Unknown series')).toBeInTheDocument();
    expect(screen.queryByText('PETG GFX99')).not.toBeInTheDocument();
    expect(screen.getAllByText('GFX99')).toHaveLength(1);
  });

  // Pins that the card renders the names from a shallow-merged status when the push carries them. That the push
  // carries them is guarded by the backend parity test, test_rest_and_websocket_carry_identical_tray_names.
  it('renders the colour name and series from a status merged with a push that carries the naming fields', async () => {
    const tray = (remain: number): AMSTray => ({
      id: 0, tray_color: 'F7F3F0FF', tray_type: 'PLA', tray_sub_brands: null, tray_id_name: null,
      tray_info_idx: 'GFA07', remain, k: null, cali_idx: null, tag_uid: null, tray_uuid: null,
      nozzle_temp_min: null, nozzle_temp_max: null, drying_temp: null, drying_time: null, state: 11,
      label: 'Bambu PLA Marble White Marble', series: 'Bambu PLA Marble',
      colour_name: 'White Marble', colour_name_reason: null,
    });
    const rest = { state: 'IDLE', ams: [{ id: 0, tray: [tray(80)] }] };
    const push = { state: 'RUNNING', ams: [{ id: 0, tray: [tray(79)] }] }; // the push replaces the whole ams array
    const merged = { ...rest, ...push };
    const model = resolveAmsSlotModel({
      tray: merged.ams[0].tray[0], printerId: 1, printerSerial: 'S', amsId: 0, trayId: 0,
      spoolmanEnabled: false, spoolmanLoading: false,
    });
    await open(<FilamentHoverCard data={model.filamentData!}><div>trigger</div></FilamentHoverCard>);
    expect(screen.getByTestId('filament-card-header')).toHaveTextContent('White Marble');
    expect(screen.getByText('Bambu PLA Marble')).toBeInTheDocument();
    expect(screen.getByText('GFA07')).toBeInTheDocument();
  });

  it('shows Unknown series once with the muted ID for an unknown ID on a tray with no colour', async () => {
    await open(
      <FilamentHoverCard data={{ ...baseFilamentData, colorName: null, colorHex: null, colorReason: 'unknown_series', series: 'PETG GFX99', seriesId: 'GFX99' }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getAllByText('Unknown series')).toHaveLength(1);
    expect(screen.queryByText('PETG GFX99')).not.toBeInTheDocument();
    const id = screen.getByText('GFX99');
    expect(id).toHaveClass('font-mono');
    expect(id.className).toMatch(/text-bambu-gray/);
  });

  it('keeps the definition: header bottom border, row dividers and a vertically centred header block', async () => {
    await open(<FilamentHoverCard data={{ ...matte, profile: 'PLA Matte' }} spoolman={{ enabled: true }} inventory={{ assignedSpool: null }} configureSlot={{ enabled: true, onConfigure: vi.fn() }}><div>trigger</div></FilamentHoverCard>);
    const header = screen.getByTestId('filament-card-header');
    expect(header).toHaveClass('border-b', 'border-bambu-dark-tertiary');
    expect(header).toHaveClass('flex', 'flex-col', 'justify-center');
    expect(header.className).toMatch(/\bpy-3\b/);
    const body = screen.getByTestId('filament-card-body');
    expect(body).toHaveClass('divide-y', 'divide-bambu-dark-tertiary');
    // every row is a direct child of the divided body, so each gets a divider above it
    for (const el of [
      screen.getByText('Family'),
      screen.getByText('Series'),
      screen.getByText('Remaining'),
      screen.getByTestId('filament-card-spool'),
      screen.getByTestId('filament-card-profile'),
      screen.getByTestId('filament-card-controls'),
    ]) {
      let row: HTMLElement = el;
      while (row.parentElement !== body) row = row.parentElement!;
      expect(row.parentElement).toBe(body);
    }
    expect(body.children.length).toBeGreaterThanOrEqual(6);
  });

  it('shows a reason when the series does not list the colour', async () => {
    await open(
      <FilamentHoverCard data={{ ...baseFilamentData, colorName: null, colorReason: 'not_listed' }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByTestId('filament-card-header')).toHaveTextContent('This series does not list this colour');
  });

  it('labels the fill row Remaining, not Fill, with percentage and grams', async () => {
    await open(
      <FilamentHoverCard
        data={matte}
        inventory={{ assignedSpool: { id: 7, material: 'PLA', brand: 'Bambu', color_name: null, remainingWeightGrams: 600 } }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByText('Remaining')).toBeInTheDocument();
    expect(screen.queryByText('Fill')).not.toBeInTheDocument();
    expect(screen.getByText('75%')).toBeInTheDocument();
    const value = screen.getByTestId('filament-card-remaining-value');
    expect(value.textContent).toBe('600g•75%'); // weight, dot, percentage, in that order
    const weight = screen.getByTestId('filament-card-remaining-weight');
    const percent = screen.getByTestId('filament-card-remaining-percent');
    expect(weight.compareDocumentPosition(percent) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // weight, dot and percentage carry no styling of their own: all three inherit the percentage's style
    for (const el of [weight, percent, value.children[1]]) expect(el.getAttribute('class')).toBeNull();
    expect(value).toHaveClass('text-xs', 'text-white', 'font-semibold');
    expect(value.querySelector('.text-bambu-gray')).toBeNull();
  });

  it('makes the assigned spool name the link that opens it in Inventory (no separate button)', async () => {
    await open(
      <FilamentHoverCard data={matte} inventory={{ assignedSpool: { id: 7, material: 'PLA', brand: 'Bambu', color_name: 'White' } }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByText('Spool')).toBeInTheDocument();
    expect(screen.getByText('Bambu PLA - White')).toBeInTheDocument();
    expect(screen.getByText('#7')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /assign spool/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Open in Inventory' })).not.toBeInTheDocument();
    const link = screen.getByRole('button', { name: 'Open in Inventory: Bambu PLA - White' });
    expect(link).toHaveTextContent('Bambu PLA - White');
    expect(link).toHaveAttribute('title', 'Bambu PLA - White — Open in Inventory');
    expect(link).toHaveClass('cursor-pointer', 'hover:underline');
    expect(link.querySelector('svg')).toBeNull();
    fireEvent.click(link);
    expect(navigateMock).toHaveBeenCalledWith('/inventory?spool=7');
  });

  it('the spool name link is a focusable button that activates from the keyboard', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await open(
      <FilamentHoverCard data={matte} inventory={{ assignedSpool: { id: 7, material: 'PLA', brand: 'Bambu', color_name: 'White' } }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const link = screen.getByRole('button', { name: 'Open in Inventory: Bambu PLA - White' });
    expect(link.tagName).toBe('BUTTON');
    await user.tab();
    link.focus();
    expect(link).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(navigateMock).toHaveBeenCalledTimes(1);
    await user.keyboard(' ');
    expect(navigateMock).toHaveBeenCalledTimes(2);
    expect(navigateMock).toHaveBeenLastCalledWith('/inventory?spool=7');
  });

  it('shows Assign spool inline when no spool is assigned and fires it', async () => {
    const onAssign = vi.fn();
    await open(
      <FilamentHoverCard data={matte} inventory={{ assignedSpool: null, onAssignSpool: onAssign }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.queryByRole('button', { name: /Open in Inventory/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /assign spool/i }));
    expect(onAssign).toHaveBeenCalledOnce();
  });

  it('renders Configure, Re-read RFID, Load and Unload as labelled buttons that fire', async () => {
    const onConfigure = vi.fn();
    const onRefresh = vi.fn();
    const onLoad = vi.fn();
    const onUnload = vi.fn();
    await open(
      <FilamentHoverCard
        data={matte}
        configureSlot={{ enabled: true, onConfigure }}
        actions={<AmsSlotActions isPrinting={false} canReadRfid canControl onRefresh={onRefresh} onLoad={onLoad} onUnload={onUnload} />}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const controls = screen.getByTestId('filament-card-controls');
    expect(controls.querySelectorAll('button')).toHaveLength(4);
    fireEvent.click(screen.getByRole('button', { name: 'Configure' }));
    fireEvent.click(screen.getByRole('button', { name: 'Re-read RFID' }));
    fireEvent.click(screen.getByRole('button', { name: 'Load' }));
    fireEvent.click(screen.getByRole('button', { name: 'Unload' }));
    expect(onConfigure).toHaveBeenCalledOnce();
    expect(onRefresh).toHaveBeenCalledOnce();
    expect(onLoad).toHaveBeenCalledOnce();
    expect(onUnload).toHaveBeenCalledOnce();
  });

  it('lays the four controls out as a 2x2 grid', async () => {
    await open(
      <FilamentHoverCard
        data={matte}
        configureSlot={{ enabled: true, onConfigure: vi.fn() }}
        actions={<AmsSlotActions isPrinting={false} canReadRfid canControl onRefresh={vi.fn()} onLoad={vi.fn()} onUnload={vi.fn()} />}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const controls = screen.getByTestId('filament-card-controls');
    expect(controls).toHaveClass('grid', 'grid-cols-2');
    expect(controls.querySelectorAll('button')).toHaveLength(4);
  });

  it('keeps the printing and permission gates on the card controls', async () => {
    await open(
      <FilamentHoverCard
        data={matte}
        actions={<AmsSlotActions isPrinting canReadRfid={false} canControl onRefresh={vi.fn()} onLoad={vi.fn()} onUnload={vi.fn()} />}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByRole('button', { name: 'Re-read RFID' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Load' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Unload' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Load' })).toHaveAttribute('title');
  });

  it('footer: opens the second inventory link when Spoolman and inventory point to different spools', async () => {
    await open(
      <FilamentHoverCard
        data={matte}
        spoolman={{ enabled: true, linkedSpoolId: 99 }}
        inventory={{ assignedSpool: { id: 7, material: 'PLA', brand: null, color_name: null } }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const links = screen.getAllByRole('button', { name: /^Open in Inventory/ });
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveAccessibleName('Open in Inventory: PLA');
    expect(links[1]).toHaveTextContent('Open in Inventory: #99');
    fireEvent.click(links[0]);
    expect(navigateMock).toHaveBeenLastCalledWith('/inventory?spool=7');
    fireEvent.click(links[1]);
    expect(navigateMock).toHaveBeenLastCalledWith('/inventory?spool=99');
  });

  it('footer: keeps Assign spool reachable when a Spoolman link holds the Spool row button', async () => {
    const onAssign = vi.fn();
    await open(
      <FilamentHoverCard
        data={matte}
        spoolman={{ enabled: true, linkedSpoolId: 99 }}
        inventory={{ assignedSpool: null, onAssignSpool: onAssign }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    fireEvent.click(screen.getByRole('button', { name: /assign spool/i }));
    expect(onAssign).toHaveBeenCalledOnce();
    expect(screen.getAllByRole('button', { name: /^Open in Inventory/ })).toHaveLength(1);
  });

  it('footer: Assign spool stays disabled when the slot is already assigned (isAssigned)', async () => {
    await open(
      <FilamentHoverCard
        data={matte}
        spoolman={{ enabled: true, linkedSpoolId: 99 }}
        inventory={{ assignedSpool: null, onAssignSpool: vi.fn(), isAssigned: true }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByRole('button', { name: /assign spool/i })).toBeDisabled();
  });

  it('Spool row: a Spoolman-only link shows its id and opens it', async () => {
    await open(
      <FilamentHoverCard data={matte} spoolman={{ enabled: true, linkedSpoolId: 99 }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const link = screen.getByRole('button', { name: 'Open in Inventory: #99' });
    expect(link).toHaveTextContent('#99');
    expect(screen.queryByRole('button', { name: 'Open in Inventory' })).not.toBeInTheDocument();
    fireEvent.click(link);
    expect(navigateMock).toHaveBeenCalledWith('/inventory?spool=99');
  });

  it('Spool row: inventory without an assign handler shows a dash and no button', async () => {
    await open(
      <FilamentHoverCard data={matte} inventory={{ assignedSpool: null }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const row = screen.getByTestId('filament-card-spool');
    expect(row).toHaveTextContent('—');
    expect(row.querySelectorAll('button')).toHaveLength(0);
  });

  it('footer: shows the profile name it was given (sub-brand, not just the material)', async () => {
    await open(
      <FilamentHoverCard data={{ ...matte, profile: 'PLA Matte' }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByText('Slicer profile')).toBeInTheDocument();
    expect(screen.queryByText('Profile')).not.toBeInTheDocument();
    expect(screen.getByText('PLA Matte')).toBeInTheDocument();
  });

  it('shows only the percentage, with no dot, when the remaining weight is unknown', async () => {
    await open(<FilamentHoverCard data={matte} inventory={{ assignedSpool: null }}><div>trigger</div></FilamentHoverCard>);
    expect(screen.getByTestId('filament-card-remaining-value').textContent).toBe('75%');
  });

  it('stacks the Slicer profile like the Spool row: label above the value, value left-aligned below', async () => {
    await open(
      <FilamentHoverCard data={{ ...matte, profile: 'PLA Matte' }} inventory={{ assignedSpool: null }}>
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const row = screen.getByTestId('filament-card-profile');
    const spool = screen.getByTestId('filament-card-spool');
    expect(row.className).toBe(spool.className); // same padding as the Spool row
    expect(row).not.toHaveClass('justify-between', 'flex');
    const label = screen.getByText('Slicer profile');
    const value = screen.getByText('PLA Matte');
    expect(label.className).toBe(spool.querySelector('div')!.className); // same key style
    expect(label.parentElement).toBe(row);
    expect(value.parentElement).toBe(row);
    expect(label.compareDocumentPosition(value) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(value).toHaveClass('truncate', 'text-xs', 'text-white');
    expect(value).toHaveAttribute('title', 'PLA Matte');
  });

  it('orders the card: header, family, series, remaining, spool, profile, controls, then footer extras', async () => {
    await open(
      <FilamentHoverCard
        data={{ ...matte, profile: 'PLA Matte' }}
        spoolman={{ enabled: true }}
        configureSlot={{ enabled: true, onConfigure: vi.fn() }}
        inventory={{ assignedSpool: { id: 7, material: 'PLA', brand: null, color_name: null }, onUnassignSpool: vi.fn() }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    const order = [
      screen.getByText('Family'),
      screen.getByText('Series'),
      screen.getByText('Remaining'),
      screen.getByTestId('filament-card-spool'),
      screen.getByTestId('filament-card-profile'),
      screen.getByTestId('filament-card-controls'),
      screen.getByTitle('Copy spool UUID'),
    ];
    for (let i = 0; i < order.length - 1; i++) {
      expect(order[i].compareDocumentPosition(order[i + 1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it('gives the action buttons and the inline spool button a visible border', async () => {
    await open(
      <FilamentHoverCard
        data={matte}
        configureSlot={{ enabled: true, onConfigure: vi.fn() }}
        inventory={{ assignedSpool: null, onAssignSpool: vi.fn() }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByRole('button', { name: 'Configure' })).toHaveClass('border');
    expect(screen.getByRole('button', { name: /assign spool/i })).toHaveClass('border');
  });

  it('keeps profile, copy spool UUID and unassign reachable in the low-key footer', async () => {
    const onUnassign = vi.fn();
    await open(
      <FilamentHoverCard
        data={matte}
        spoolman={{ enabled: true }}
        inventory={{ assignedSpool: { id: 7, material: 'PLA', brand: null, color_name: null }, onUnassignSpool: onUnassign }}
      >
        <div>trigger</div>
      </FilamentHoverCard>
    );
    expect(screen.getByText('PLA Basic')).toBeInTheDocument();
    expect(screen.getByTitle('Copy spool UUID')).toBeInTheDocument();
    fireEvent.click(screen.getByText(/unassign/i));
    expect(onUnassign).toHaveBeenCalledOnce();
  });
});

// EmptySlotHoverCard is the hover wrapper rendered for a physically empty
// AMS slot. #1133 removed its inventory affordance: a slot with nothing
// loaded has no spool to attach an inventory record to, and offering the
// action there only led to users assigning the wrong spool to a slot the
// printer hadn't actually loaded yet. The configure-slot affordance is
// kept, since "preset for the next spool to land here" is still a sensible
// thing to do on an empty slot.
describe('EmptySlotHoverCard (#1133)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  it('does not render an assign-spool button when onAssignSpool is not provided', async () => {
    const result = render(
      <EmptySlotHoverCard configureSlot={{ enabled: true, onConfigure: vi.fn() }}>
        <div>trigger</div>
      </EmptySlotHoverCard>
    );
    fireEvent.mouseEnter(result.container.firstElementChild as HTMLElement);
    vi.advanceTimersByTime(100);
    await waitFor(() => {
      // The card itself is showing — guard the negative assertion against
      // a card that simply never opened.
      expect(screen.getByText(/empty/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/assign spool/i)).not.toBeInTheDocument();
  });

  it('still shows the configure button on an empty slot', async () => {
    const onConfigure = vi.fn();
    const result = render(
      <EmptySlotHoverCard configureSlot={{ enabled: true, onConfigure }}>
        <div>trigger</div>
      </EmptySlotHoverCard>
    );
    fireEvent.mouseEnter(result.container.firstElementChild as HTMLElement);
    vi.advanceTimersByTime(100);
    await waitFor(() => {
      expect(screen.getByText(/configure/i)).toBeInTheDocument();
    });
  });

  it('shows Assign Spool button when onAssignSpool is provided', async () => {
    const onAssign = vi.fn();
    const result = render(
      <EmptySlotHoverCard onAssignSpool={onAssign}>
        <div>trigger</div>
      </EmptySlotHoverCard>
    );
    fireEvent.mouseEnter(result.container.firstElementChild as HTMLElement);
    vi.advanceTimersByTime(100);
    await waitFor(() => {
      expect(screen.getByText(/assign spool/i)).toBeInTheDocument();
    });
  });

  it('calls onAssignSpool when Assign Spool button is clicked', async () => {
    const onAssign = vi.fn();
    const result = render(
      <EmptySlotHoverCard onAssignSpool={onAssign}>
        <div>trigger</div>
      </EmptySlotHoverCard>
    );
    fireEvent.mouseEnter(result.container.firstElementChild as HTMLElement);
    vi.advanceTimersByTime(100);
    await waitFor(() => expect(screen.getByText(/assign spool/i)).toBeInTheDocument());
    fireEvent.click(screen.getByText(/assign spool/i));
    expect(onAssign).toHaveBeenCalledTimes(1);
  });
});
