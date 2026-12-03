import type { ButtonHTMLAttributes, ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

interface SelectionBarActionProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children'> {
  icon: LucideIcon;
  label: ReactNode;
  /** `danger` tints destructive actions; `primary` marks the page's main action. */
  tone?: 'default' | 'danger' | 'primary';
  /** Swap the icon for this (for example a spinner) while an action runs. */
  iconOverride?: ReactNode;
}

const TONES = {
  default: 'text-bambu-gray-light hover:text-white hover:bg-bambu-dark-tertiary',
  danger: 'text-red-400 hover:text-red-300 hover:bg-red-500/15',
  primary: 'text-bambu-green-light hover:bg-bambu-green/15',
};

/** Shared look for the tiles in the selection bar: a button with the icon above its label. */
export const TILE_CLASS =
  'inline-flex flex-col items-center justify-center gap-1 min-w-[4.25rem] max-w-[7.5rem] shrink-0 px-2.5 py-2 rounded-xl text-center text-[11.5px] font-medium leading-tight transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-bambu-green disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-transparent disabled:hover:text-bambu-gray-light';

/** One action in the selection bar. Pass `disabled` and `title` as for any button. */
export function SelectionBarAction({
  icon: Icon,
  label,
  tone = 'default',
  iconOverride,
  className = '',
  type = 'button',
  ...props
}: SelectionBarActionProps) {
  return (
    <button type={type} className={`${TILE_CLASS} ${TONES[tone]} ${className}`} {...props}>
      {iconOverride ?? <Icon className="w-5 h-5" />}
      <span>{label}</span>
    </button>
  );
}
