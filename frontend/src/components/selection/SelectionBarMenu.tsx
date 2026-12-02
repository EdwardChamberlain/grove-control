import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChevronDown, type LucideIcon } from 'lucide-react';
import { TILE_CLASS } from './SelectionBarAction';

export interface SelectionBarMenuItem {
  key: string;
  label: ReactNode;
  onSelect: () => void;
  icon?: LucideIcon;
  /** Class for a small status dot shown before the label, such as `bg-bambu-green`. */
  dotClass?: string;
  /** Trailing figure, such as how many items the choice would select. */
  count?: number;
  disabled?: boolean;
  title?: string;
}

export interface SelectionBarMenuSection {
  heading?: string;
  items: SelectionBarMenuItem[];
}

interface SelectionBarMenuProps {
  icon: LucideIcon;
  label: ReactNode;
  sections: SelectionBarMenuSection[];
  /** Mark the tile as a chevron menu (selection helpers) rather than an overflow ("More") menu. */
  chevron?: boolean;
  disabled?: boolean;
}

interface Position {
  left: number;
  bottom: number;
}

const MENU_WIDTH = 224;

/**
 * A tile in the selection bar that opens a menu above it. Pages use it for
 * selection helpers (select all, by state) and to fold away less-used actions.
 * The menu is positioned from the tile so it is not clipped when the bar scrolls.
 */
export function SelectionBarMenu({ icon: Icon, label, sections, chevron = false, disabled }: SelectionBarMenuProps) {
  const [position, setPosition] = useState<Position | null>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const open = position !== null;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPosition(null);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open]);

  const toggle = () => {
    if (open) {
      setPosition(null);
      return;
    }
    const rect = buttonRef.current?.getBoundingClientRect();
    if (!rect) return;
    const left = Math.min(Math.max(8, rect.left), window.innerWidth - MENU_WIDTH - 8);
    setPosition({ left, bottom: window.innerHeight - rect.top + 8 });
  };

  const visible = sections.filter((section) => section.items.length > 0);

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        onClick={toggle}
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        className={`${TILE_CLASS} ${open ? 'bg-bambu-dark-tertiary text-white' : 'text-bambu-gray-light hover:text-white hover:bg-bambu-dark-tertiary'}`}
      >
        <Icon className="w-5 h-5" />
        <span className="inline-flex items-center gap-0.5">
          {label}
          {chevron && <ChevronDown className={`w-3 h-3 transition-transform ${open ? 'rotate-180' : ''}`} />}
        </span>
      </button>
      {open && position && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setPosition(null)} />
          <div
            role="menu"
            style={{ left: position.left, bottom: position.bottom, width: MENU_WIDTH }}
            className="fixed z-20 max-h-[60vh] overflow-y-auto bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-xl shadow-xl p-1.5 animate-fade-in"
          >
            {visible.map((section, index) => (
              <div key={section.heading ?? index} role="group" aria-label={section.heading}>
                {index > 0 && <div className="h-px my-1.5 bg-bambu-dark-tertiary" />}
                {section.heading && (
                  <div className="px-2.5 pt-1.5 pb-1 text-[11px] uppercase tracking-wider text-bambu-gray">{section.heading}</div>
                )}
                {section.items.map(({ key, label: itemLabel, onSelect, icon: ItemIcon, dotClass, count, disabled: itemDisabled, title }) => (
                  <button
                    key={key}
                    type="button"
                    role="menuitem"
                    disabled={itemDisabled}
                    title={title}
                    onClick={() => {
                      setPosition(null);
                      onSelect();
                    }}
                    className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-sm text-left text-bambu-gray-light hover:bg-bambu-dark-tertiary hover:text-white transition-colors disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-transparent disabled:hover:text-bambu-gray-light"
                  >
                    {dotClass && <span className={`w-2 h-2 rounded-full shrink-0 ${dotClass}`} />}
                    {ItemIcon && <ItemIcon className="w-4 h-4 shrink-0" />}
                    <span className="truncate">{itemLabel}</span>
                    {count !== undefined && <span className="ml-auto text-xs text-bambu-gray">{count}</span>}
                  </button>
                ))}
              </div>
            ))}
          </div>
        </>
      )}
    </>
  );
}
