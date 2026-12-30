import type { ButtonHTMLAttributes, ReactNode } from 'react';

// The action that ends a queue card's footer strip: it fills the strip top to bottom. A finger needs more than the
// strip's height and the card clips whatever hangs below it, so the hit area (the ::before) reaches upwards: 34px,
// which stays clear of the row's own buttons. Every action here gets a printer printing again, so all take the accent
// colour; the text is the accent darkened far enough to read on its tint in the light theme, and white in the dark.
const FOOTER_ACTION =
  'relative flex flex-none items-center justify-center gap-1.5 border-l border-bambu-green bg-bambu-green/25 px-4 text-xs font-semibold text-[color-mix(in_srgb,var(--accent)_55%,black)] hover:bg-bambu-green/35 dark:text-white transition-colors before:absolute before:inset-x-0 before:bottom-0 before:h-[max(100%,34px)] focus-visible:outline-2 focus-visible:-outline-offset-2 disabled:cursor-not-allowed disabled:opacity-50';

interface FooterActionProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'className' | 'type' | 'children'> {
  icon: ReactNode;
  label: string;
  /** Phones get this so the strip's own text keeps room to stay on one line. */
  shortLabel: string;
}

export function FooterAction({ icon, label, shortLabel, ...button }: FooterActionProps) {
  return (
    <button type="button" aria-label={label} {...button} className={FOOTER_ACTION}>
      {icon}
      {/* Dropped 1px, like the strip's alert lines, so the glyphs sit level with the middle of the icon. */}
      <span className="translate-y-px">
        <span className="sm:hidden">{shortLabel}</span>
        <span className="hidden sm:inline">{label}</span>
      </span>
    </button>
  );
}
