import { describe, it, expect, vi } from 'vitest';
import { act, fireEvent, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { X } from 'lucide-react';
import { render } from '../../utils';
import {
  SelectModeToggle,
  SelectionBar,
  SelectionBarAction,
  SelectionBarMenu,
  SelectionCheckbox,
  useSelection,
} from '../../../components/selection';

describe('useSelection', () => {
  it('starts inactive and empty', () => {
    const { result } = renderHook(() => useSelection<number>());
    expect(result.current.active).toBe(false);
    expect(result.current.count).toBe(0);
  });

  it('toggles ids and stays active while something is selected', () => {
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.toggle(1));
    expect(result.current.isSelected(1)).toBe(true);
    expect(result.current.active).toBe(true);
    act(() => result.current.toggle(1));
    expect(result.current.isSelected(1)).toBe(false);
    expect(result.current.active).toBe(false);
  });

  it('enters and leaves select mode with toggleMode, clearing the selection on exit', () => {
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.toggleMode());
    expect(result.current.active).toBe(true);
    expect(result.current.count).toBe(0);
    act(() => result.current.add([1, 2]));
    act(() => result.current.toggleMode());
    expect(result.current.active).toBe(false);
    expect(result.current.count).toBe(0);
  });

  it('add, set and remove enter select mode and update the ids', () => {
    const { result } = renderHook(() => useSelection<string>());
    act(() => result.current.add(['a', 'b']));
    act(() => result.current.add(['c']));
    expect([...result.current.selected]).toEqual(['a', 'b', 'c']);
    act(() => result.current.remove(['b']));
    expect([...result.current.selected]).toEqual(['a', 'c']);
    act(() => result.current.set(['z']));
    expect([...result.current.selected]).toEqual(['z']);
    expect(result.current.active).toBe(true);
  });

  it('clear keeps select mode on', () => {
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.enter());
    act(() => result.current.add([1]));
    act(() => result.current.clear());
    expect(result.current.count).toBe(0);
    expect(result.current.active).toBe(true);
  });

  it('exits on Escape by default', () => {
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.add([1]));
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    });
    expect(result.current.active).toBe(false);
    expect(result.current.count).toBe(0);
  });

  it('ignores Escape when exitOnEscape is false', () => {
    const { result } = renderHook(() => useSelection<number>({ exitOnEscape: false }));
    act(() => result.current.add([1]));
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    });
    expect(result.current.active).toBe(true);
  });
});

describe('useSelection Escape handling', () => {
  const press = (target: EventTarget = window, init: KeyboardEventInit = {}) => {
    act(() => {
      target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true, ...init }));
    });
  };

  it('leaves the selection alone when Escape is pressed in a text field', () => {
    const input = document.createElement('input');
    document.body.appendChild(input);
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.add([1]));
    press(input);
    expect(result.current.active).toBe(true);
    input.remove();
  });

  it('leaves the selection alone while a dialog is open', () => {
    const overlay = document.createElement('div');
    overlay.className = 'fixed inset-0';
    document.body.appendChild(overlay);
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.add([1]));
    press();
    expect(result.current.active).toBe(true);
    overlay.remove();
    press();
    expect(result.current.active).toBe(false);
  });

  it('still exits when the only overlay is a hidden one, like the compact drawer backdrop', () => {
    const hidden = document.createElement('div');
    hidden.className = 'fixed inset-0 pointer-events-none opacity-0';
    hidden.setAttribute('aria-hidden', 'true');
    document.body.appendChild(hidden);
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.add([1]));
    press();
    expect(result.current.active).toBe(false);
    hidden.remove();
  });

  it('still exits when focus is on a checkbox rather than a text field', () => {
    const box = document.createElement('input');
    box.type = 'checkbox';
    document.body.appendChild(box);
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.add([1]));
    press(box);
    expect(result.current.active).toBe(false);
    box.remove();
  });

  it('ignores an Escape another handler already used', () => {
    const { result } = renderHook(() => useSelection<number>());
    act(() => result.current.add([1]));
    const handled = (e: Event) => e.preventDefault();
    document.addEventListener('keydown', handled);
    press(document.body);
    document.removeEventListener('keydown', handled);
    expect(result.current.active).toBe(true);
  });
});

describe('SelectModeToggle', () => {
  it('reports its pressed state and calls onToggle', async () => {
    const onToggle = vi.fn();
    const user = userEvent.setup();
    const { rerender } = render(<SelectModeToggle active={false} onToggle={onToggle} />);
    const button = screen.getByRole('button', { name: 'Select multiple' });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    await user.click(button);
    expect(onToggle).toHaveBeenCalledTimes(1);

    rerender(<SelectModeToggle active onToggle={onToggle} />);
    expect(screen.getByRole('button', { name: 'Select multiple' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('shows a label in the menu variant and can be disabled with a custom title', () => {
    render(<SelectModeToggle active={false} onToggle={() => {}} variant="menu" disabled title="No permission" />);
    const button = screen.getByRole('button', { name: 'Select multiple' });
    expect(button).toHaveTextContent('Select multiple');
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', 'No permission');
  });
});

describe('SelectionCheckbox', () => {
  it('toggles without letting the click reach the item behind it', async () => {
    const onToggle = vi.fn();
    const onParent = vi.fn();
    const user = userEvent.setup();
    render(
      <div onClick={onParent}>
        <SelectionCheckbox checked={false} onToggle={onToggle} />
      </div>,
    );
    const box = screen.getByRole('checkbox', { name: 'Select item' });
    expect(box).toHaveAttribute('aria-checked', 'false');
    await user.click(box);
    expect(onToggle).toHaveBeenCalledTimes(1);
    expect(onParent).not.toHaveBeenCalled();
  });

  it('is labelled by the item name when given, and reflects the checked state', () => {
    render(<SelectionCheckbox checked onToggle={() => {}} label="Benchy" variant="overlay" />);
    expect(screen.getByRole('checkbox', { name: 'Benchy' })).toHaveAttribute('aria-checked', 'true');
  });

  it('defaults to a deselect label when checked', () => {
    render(<SelectionCheckbox checked onToggle={() => {}} />);
    expect(screen.getByRole('checkbox', { name: 'Deselect item' })).toBeInTheDocument();
  });
});

describe('SelectionBar', () => {
  it('shows the count, hosts actions and closes', async () => {
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(
      <SelectionBar count={3} onClose={onClose}>
        <button>Do it</button>
      </SelectionBar>,
    );
    expect(screen.getByRole('toolbar', { name: 'Selection actions' })).toBeInTheDocument();
    expect(screen.getByText('3 selected')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Do it' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Exit selection' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('keeps clicks on the bar from reaching a clickable parent such as a dialog backdrop', async () => {
    const onBackdrop = vi.fn();
    const onAction = vi.fn();
    const user = userEvent.setup();
    render(
      <div onClick={onBackdrop}>
        <SelectionBar count={1} onClose={() => {}}>
          <button onClick={onAction}>Do it</button>
        </SelectionBar>
      </div>,
    );
    await user.click(screen.getByRole('button', { name: 'Do it' }));
    await user.click(screen.getByRole('button', { name: 'Exit selection' }));
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onBackdrop).not.toHaveBeenCalled();
  });

  it('reserves bottom space on the page scroll container while shown and restores it', () => {
    const { unmount } = render(
      <main data-testid="page">
        <SelectionBar count={1} onClose={() => {}} />
      </main>,
    );
    expect(screen.getByTestId('page').style.paddingBottom).toBe('7rem');
    unmount();
  });

  it('reserves more space on a phone, where the bar is two rows tall', () => {
    const original = window.matchMedia;
    window.matchMedia = ((query: string) => ({ ...original(query), matches: true })) as typeof window.matchMedia;
    try {
      render(
        <main data-testid="page">
          <SelectionBar count={1} onClose={() => {}} />
        </main>,
      );
      expect(screen.getByTestId('page').style.paddingBottom).toBe('9rem');
    } finally {
      window.matchMedia = original;
    }
  });

  it('updates the reserved space when the screen size crosses the phone breakpoint', () => {
    const original = window.matchMedia;
    let matches = false;
    const listeners = new Set<() => void>();
    window.matchMedia = ((query: string) => {
      // Only the bar's phone query is live; other consumers (the theme) get the stock mock.
      if (!query.includes('max-width: 767px')) return original(query);
      return {
        get matches() { return matches; },
        addEventListener: (_: string, fn: () => void) => listeners.add(fn),
        removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
      };
    }) as unknown as typeof window.matchMedia;
    try {
      const { unmount } = render(
        <main data-testid="page">
          <SelectionBar count={1} onClose={() => {}} />
        </main>,
      );
      expect(screen.getByTestId('page').style.paddingBottom).toBe('7rem');
      matches = true;
      act(() => listeners.forEach((fn) => fn()));
      expect(screen.getByTestId('page').style.paddingBottom).toBe('9rem');
      unmount();
      expect(listeners.size).toBe(0);
    } finally {
      window.matchMedia = original;
    }
  });

  it('keeps the padding until the last of several bars is gone', () => {
    const view = render(
      <main data-testid="page" style={{ paddingBottom: '1rem' }}>
        <SelectionBar count={1} onClose={() => {}} />
        <SelectionBar count={2} onClose={() => {}} />
      </main>,
    );
    expect(screen.getByTestId('page').style.paddingBottom).toBe('7rem');

    view.rerender(
      <main data-testid="page" style={{ paddingBottom: '1rem' }}>
        <SelectionBar count={2} onClose={() => {}} />
      </main>,
    );
    expect(screen.getByTestId('page').style.paddingBottom).toBe('7rem');

    view.rerender(<main data-testid="page" style={{ paddingBottom: '1rem' }} />);
    expect(screen.getByTestId('page').style.paddingBottom).toBe('1rem');
  });

  it('does not reserve space when told not to', () => {
    render(
      <main data-testid="page">
        <SelectionBar count={1} onClose={() => {}} reserveSpace={false} />
      </main>,
    );
    expect(screen.getByTestId('page').style.paddingBottom).toBe('');
  });

  it('accepts a custom count label and renders without actions', () => {
    render(<SelectionBar count={1} onClose={() => {}} countLabel="One thing" />);
    expect(screen.getByTestId('selection-count')).toHaveTextContent('One thing');
  });
});

describe('useSelection exclusive groups', () => {
  it('turns the other selection in the group off when one turns on', () => {
    const a = renderHook(() => useSelection<number>({ exclusiveGroup: 'cards' }));
    const b = renderHook(() => useSelection<number>({ exclusiveGroup: 'cards' }));
    const other = renderHook(() => useSelection<number>({ exclusiveGroup: 'elsewhere' }));
    act(() => other.result.current.add([9]));
    act(() => a.result.current.add([1]));
    expect(a.result.current.active).toBe(true);

    act(() => b.result.current.add([2]));
    expect(b.result.current.active).toBe(true);
    expect(a.result.current.active).toBe(false);
    expect(a.result.current.count).toBe(0);
    expect(other.result.current.active).toBe(true);
  });
});

describe('SelectionBarAction', () => {
  it('renders a labelled button that runs its handler', async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(<SelectionBarAction icon={X} label="Tags" onClick={onClick} />);
    await user.click(screen.getByRole('button', { name: 'Tags' }));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('does not run its handler when disabled and keeps its tooltip', async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(<SelectionBarAction icon={X} label="Delete" tone="danger" disabled title="No permission" onClick={onClick} />);
    const button = screen.getByRole('button', { name: 'Delete' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', 'No permission');
    await user.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe('SelectionBarMenu', () => {
  const sections = (onSelect: () => void) => [
    { items: [{ key: 'all', label: 'Select all', onSelect }] },
    { heading: 'By state', items: [{ key: 'idle', label: 'Idle', count: 2, dotClass: 'bg-gray-500', onSelect: () => {} }] },
    { heading: 'Empty section', items: [] },
  ];

  it('opens a menu, runs the chosen item and closes', async () => {
    const onSelect = vi.fn();
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="Select" chevron sections={sections(onSelect)} />);
    const trigger = screen.getByRole('button', { name: 'Select' });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');

    await user.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('By state')).toBeInTheDocument();
    expect(screen.queryByText('Empty section')).not.toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Idle\s*2/ })).toBeInTheDocument();

    await user.click(screen.getByRole('menuitem', { name: 'Select all' }));
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes on Escape and on a click outside', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="More" sections={sections(() => {})} />);
    await user.click(screen.getByRole('button', { name: 'More' }));
    expect(screen.getByRole('menu')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'More' }));
    await user.click(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('does not run a disabled item', async () => {
    const onSelect = vi.fn();
    const user = userEvent.setup();
    render(
      <SelectionBarMenu
        icon={X}
        label="More"
        sections={[{ items: [{ key: 'x', label: 'Clear plate', disabled: true, title: 'Nothing to clear', onSelect }] }]}
      />,
    );
    await user.click(screen.getByRole('button', { name: 'More' }));
    const item = screen.getByRole('menuitem', { name: 'Clear plate' });
    expect(item).toBeDisabled();
    await user.click(item);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('lets a click on another tile through while closing the menu', async () => {
    const onOther = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <SelectionBarMenu icon={X} label="Select" sections={sections(() => {})} />
        <SelectionBarAction icon={X} label="Pause" onClick={onOther} />
      </>,
    );
    await user.click(screen.getByRole('button', { name: 'Select' }));
    await user.click(screen.getByRole('button', { name: 'Pause' }));
    expect(onOther).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes when the window narrows or the page scrolls instead of drifting from its tile', async () => {
    const user = userEvent.setup();
    const originalWidth = window.innerWidth;
    render(<SelectionBarMenu icon={X} label="More" sections={sections(() => {})} />);
    await user.click(screen.getByRole('button', { name: 'More' }));
    try {
      window.innerWidth = originalWidth - 100;
      act(() => {
        window.dispatchEvent(new Event('resize'));
      });
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    } finally {
      window.innerWidth = originalWidth;
    }

    await user.click(screen.getByRole('button', { name: 'More' }));
    act(() => {
      document.body.dispatchEvent(new Event('scroll'));
    });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('stays open when only the height changes, as when a phone address bar hides', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="More" sections={sections(() => {})} />);
    await user.click(screen.getByRole('button', { name: 'More' }));
    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('stays open while its own list scrolls', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="More" sections={sections(() => {})} />);
    await user.click(screen.getByRole('button', { name: 'More' }));
    act(() => {
      screen.getByRole('menuitem', { name: 'Select all' }).dispatchEvent(new Event('scroll'));
    });
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('puts focus back on the tile when Tab leaves the menu', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="More" sections={sections(() => {})} />);
    const trigger = screen.getByRole('button', { name: 'More' });
    await user.click(trigger);
    expect(screen.getByRole('menuitem', { name: 'Select all' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menuitem', { name: 'Select all' }), { key: 'Tab' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('moves focus into the menu and around it with the keyboard, and Escape returns to the tile', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="Select" chevron sections={sections(() => {})} />);
    const trigger = screen.getByRole('button', { name: 'Select' });
    await user.click(trigger);

    const all = screen.getByRole('menuitem', { name: 'Select all' });
    const idle = screen.getByRole('menuitem', { name: /Idle/ });
    expect(all).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(idle).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(all).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(idle).toHaveFocus();
    await user.keyboard('{Home}');
    expect(all).toHaveFocus();
    await user.keyboard('{End}');
    expect(idle).toHaveFocus();

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('returns focus to the tile after choosing an item', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="Select" sections={sections(() => {})} />);
    await user.click(screen.getByRole('button', { name: 'Select' }));
    await user.keyboard('{Enter}');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Select' })).toHaveFocus();
  });

  it('keeps the menu inside the viewport when its tile is near the edge', async () => {
    const user = userEvent.setup();
    render(<SelectionBarMenu icon={X} label="More" sections={sections(() => {})} />);
    const trigger = screen.getByRole('button', { name: 'More' });
    trigger.getBoundingClientRect = () => ({ left: window.innerWidth - 10, top: 600, right: window.innerWidth, bottom: 640, width: 10, height: 40, x: 0, y: 0, toJSON: () => ({}) });
    await user.click(trigger);
    const menu = screen.getByRole('menu');
    expect(parseInt(menu.style.left, 10)).toBe(window.innerWidth - 224 - 8);
    expect(parseInt(menu.style.bottom, 10)).toBe(window.innerHeight - 600 + 8);
  });
});
