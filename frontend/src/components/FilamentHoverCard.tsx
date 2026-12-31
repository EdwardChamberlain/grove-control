import { useState, useRef, useEffect, useLayoutEffect, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Droplets, Copy, Check, Settings2, Package, Unlink } from 'lucide-react';
import { isLightColor } from '../utils/colors';

/** Why the backend has no name for a colour (`colour_name_reason` on a tray). */
export type ColourNameReason = 'generic' | 'unknown_series' | 'not_listed';

/** Shared look of the slot action tiles (Configure, Re-read RFID, Load, Unload). */
export const slotActionTileClass =
  'flex min-w-0 items-center justify-center gap-1 rounded-md px-1 py-1.5 text-center text-xs leading-tight font-medium break-words text-white border border-bambu-dark-tertiary bg-bambu-dark/50 transition-colors hover:bg-bambu-dark-tertiary disabled:cursor-not-allowed disabled:text-bambu-gray/50 disabled:hover:bg-bambu-dark/50';

export interface FilamentData {
  profile: string;
  /** The series' own name for the colour, from the backend; null when it has none. */
  colorName: string | null;
  /** Why `colorName` is null; the card shows the hex and this reason instead of a name. */
  colorReason?: ColourNameReason | null;
  colorHex: string | null;
  /** Material family, from the tray ("PLA"). */
  family: string;
  /** Series name from the backend ("Bambu PLA Matte"). */
  series: string;
  /** Series (filament preset) ID, shown small beside the series name ("GFA01"). */
  seriesId?: string | null;
  kFactor: string;
  fillLevel: number | null; // null = unknown
  trayUuid?: string | null; // Bambu Lab spool UUID for Spoolman linking
  tagUid?: string | null; // Generic NFC tag UID fallback for linking
  fillSource?: 'ams' | 'spoolman' | 'inventory'; // Source of fill level data
}

export interface SpoolmanConfig {
  enabled: boolean;
  onLinkSpool?: () => void;
  onUnlinkSpool?: () => void;
  linkedSpoolId?: number | null; // Spoolman spool ID if this tray is already linked
  spoolmanUrl?: string | null; // Base URL for Spoolman (for "Open in Spoolman" link)
  syncMode?: string | null; // If auto-sync is enabled, we may want to hide the unlink option for Bambu spools
}

export interface InventoryConfig {
  onAssignSpool?: () => void;
  onUnassignSpool?: () => void;
  assignedSpool?: { id: number; material: string; brand: string | null; color_name: string | null; remainingWeightGrams?: number | null } | null;
  isAssigned?: boolean;
}

export interface ConfigureSlotConfig {
  enabled: boolean;
  onConfigure?: () => void;
}

interface FilamentHoverCardProps {
  data: FilamentData;
  children: ReactNode;
  disabled?: boolean;
  className?: string;
  spoolman?: SpoolmanConfig;
  inventory?: InventoryConfig;
  configureSlot?: ConfigureSlotConfig;
  actions?: ReactNode;
}

/**
 * A hover card that displays filament details when hovering over AMS slots.
 * Replaces the basic browser tooltip with a styled popover.
 */
export function FilamentHoverCard({ data, children, disabled, className = '', spoolman, inventory, configureSlot, actions }: FilamentHoverCardProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [isVisible, setIsVisible] = useState(false);
  const [position, setPosition] = useState<'top' | 'bottom'>('top');
  // Screen-space coordinates for the portaled card (#1336 follow-up). Using
  // a portal + position:fixed lets the popover escape sibling printer cards
  // that create their own stacking contexts on the dashboard — without this,
  // a card later in DOM order draws over the hover popover regardless of
  // z-index because z-index doesn't cross stacking-context boundaries.
  const [coords, setCoords] = useState<{ top: number; left: number } | null>(null);
  const [copied, setCopied] = useState(false);
  const [showUnlinkConfirm, setShowUnlinkConfirm] = useState(false);
  const triggerRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const handleCopyUuid = () => {
    const uuid = data.trayUuid;
    if (!uuid) return;

    // Try modern clipboard API first, fallback to execCommand
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(uuid).then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }).catch(() => {
        // Fallback on error
        fallbackCopy(uuid);
      });
    } else {
      fallbackCopy(uuid);
    }
  };

  const fallbackCopy = (text: string) => {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    try {
      document.execCommand('copy');
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      console.error('Failed to copy to clipboard');
    }
    document.body.removeChild(textarea);
  };

  // Compute placement (top/bottom) + screen coordinates for the portaled
  // card. Runs on visibility change, scroll, and resize so the popover
  // tracks the trigger when the viewport moves. useLayoutEffect rather
  // than useEffect so the first paint already has the correct coords —
  // avoids a one-frame flicker at (0, 0).
  useLayoutEffect(() => {
    if (!isVisible) {
      setCoords(null);
      return;
    }
    const compute = () => {
      if (!triggerRef.current || !cardRef.current) return;
      const triggerRect = triggerRef.current.getBoundingClientRect();
      const cardHeight = cardRef.current.offsetHeight;
      const cardWidth = cardRef.current.offsetWidth;
      const headerHeight = 56;
      const spaceAbove = triggerRect.top - headerHeight;
      const spaceBelow = window.innerHeight - triggerRect.bottom;
      const placement: 'top' | 'bottom' =
        spaceAbove < cardHeight + 12 && spaceBelow > spaceAbove ? 'bottom' : 'top';
      const centerX = triggerRect.left + triggerRect.width / 2;
      const left = Math.max(8, Math.min(centerX - cardWidth / 2, window.innerWidth - cardWidth - 8));
      const top = placement === 'top' ? triggerRect.top - cardHeight - 8 : triggerRect.bottom + 8;
      setPosition(placement);
      setCoords({ top, left });
    };
    // First compute is synchronous from the layout effect; a follow-up rAF
    // re-measures after the card actually has its rendered dimensions.
    compute();
    const rafId = requestAnimationFrame(compute);
    window.addEventListener('scroll', compute, true);
    window.addEventListener('resize', compute);
    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener('scroll', compute, true);
      window.removeEventListener('resize', compute);
    };
  }, [isVisible]);

  const handleMouseEnter = () => {
    if (disabled) return;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    // Small delay to prevent flicker on quick mouse movements
    timeoutRef.current = setTimeout(() => setIsVisible(true), 80);
  };

  const handleMouseLeave = () => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    timeoutRef.current = setTimeout(() => setIsVisible(false), 100);
  };

  // Cleanup timeout on unmount
  useEffect(() => {
    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, []);

  // Get fill bar color based on percentage
  const getFillColor = (fill: number): string => {
    if (fill <= 15) return '#ef4444'; // red
    if (fill <= 30) return '#f97316'; // orange
    if (fill <= 50) return '#eab308'; // yellow
    return '#22c55e'; // green
  };

  const colorHex = data.colorHex ? `#${data.colorHex.replace('#', '')}` : null;
  // #RRGGBB for display; the tray reports RRGGBBAA
  const displayHex = colorHex ? colorHex.slice(0, 7).toUpperCase() : null;
  const assignedRemainingWeight = inventory?.assignedSpool?.remainingWeightGrams ?? null;
  const reasonText = data.colorName ? null : data.colorReason === 'generic'
    ? t('ams.noColourGeneric')
    : data.colorReason === 'unknown_series'
      ? t('ams.noColourUnknownSeries')
      : data.colorReason === 'not_listed'
        ? t('ams.noColourNotListed')
        : null;
  // The spool row opens the assigned inventory spool, else the Spoolman-linked one. When both exist and
  // differ, the second link moves to the footer so neither is lost.
  const primarySpoolId = inventory?.assignedSpool?.id ?? spoolman?.linkedSpoolId ?? null;
  const secondarySpoolId = inventory?.assignedSpool && spoolman?.linkedSpoolId && inventory.assignedSpool.id !== spoolman.linkedSpoolId
    ? spoolman.linkedSpoolId
    : null;
  // A Spoolman-linked spool takes the spool row's button; assigning an inventory spool stays reachable here.
  const showFooterAssign = !inventory?.assignedSpool && !!spoolman?.linkedSpoolId && !!inventory?.onAssignSpool;
  const assignedSpoolName = inventory?.assignedSpool
    ? `${inventory.assignedSpool.brand ? `${inventory.assignedSpool.brand} ` : ''}${inventory.assignedSpool.material}${inventory.assignedSpool.color_name ? ` - ${inventory.assignedSpool.color_name}` : ''}`
    : '';
  const primarySpoolName = inventory?.assignedSpool ? assignedSpoolName : `#${primarySpoolId}`;
  const keyClass = 'text-[10px] uppercase tracking-wider text-bambu-gray font-medium';
  const inlineButtonClass = 'shrink-0 flex items-center gap-1 px-2 py-0.5 text-[10px] font-medium rounded-md transition-colors border border-bambu-green/40 bg-bambu-green/15 hover:bg-bambu-green/25 text-bambu-green';

  return (
    <div
      ref={triggerRef}
      data-testid="filament-slot"
      className={`relative ${className}`}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
    >
      {children}

      {/* Portaled hover card — rendered into document.body so it escapes
          any ancestor stacking context. Sibling printer cards on the
          dashboard create their own stacking contexts; without the portal
          the popover gets covered by the next card even at z-[60]
          (#1336 follow-up). */}
      {isVisible && createPortal(
        <div
          ref={cardRef}
          className="fixed z-[60]"
          style={{
            top: coords?.top ?? -9999,
            left: coords?.left ?? -9999,
            maxWidth: 'calc(100vw - 24px)',
            // Hide until coords are computed to avoid a (-9999,-9999) flash.
            visibility: coords ? 'visible' : 'hidden',
          }}
          onMouseEnter={handleMouseEnter}
          onMouseLeave={handleMouseLeave}
        >
          {/* Card container */}
          <div className="
            w-64 bg-bambu-dark-secondary border border-bambu-dark-tertiary
            rounded-lg shadow-xl overflow-hidden
            backdrop-blur-sm
          ">
            {/* Header strip in the tray colour: colour name (or hex plus a reason), hex underneath */}
            <div
              data-testid="filament-card-header"
              className="px-3.5 py-3 min-h-[3.75rem] flex flex-col justify-center border-b border-bambu-dark-tertiary"
              style={{ backgroundColor: colorHex || '#3d3d3d' }}
            >
              <div className={`text-left ${isLightColor(colorHex) ? 'text-black/80' : 'text-white/90'}`}>
                <div className="text-[17px] font-bold leading-tight break-words">
                  {data.colorName ?? displayHex ?? '—'}
                </div>
                {data.colorName ? (
                  displayHex && <div className="mt-0.5 text-[10px] leading-tight font-mono opacity-75">{displayHex}</div>
                ) : reasonText && (
                  <div className="mt-0.5 text-[10px] leading-tight opacity-75">{reasonText}</div>
                )}
              </div>
            </div>

            {/* Details section */}
            <div data-testid="filament-card-body" className="divide-y divide-bambu-dark-tertiary">
              <div className="grid grid-cols-2 gap-2 px-3 py-2.5">
                <div className="min-w-0">
                  <div className={keyClass}>{t('ams.family')}</div>
                  <div className="text-xs text-white font-semibold truncate">{data.family || '—'}</div>
                </div>
                <div className="min-w-0">
                  <div className={keyClass}>{t('ams.kFactor')}</div>
                  <div className="text-xs text-bambu-green font-mono font-bold">{data.kFactor}</div>
                </div>
              </div>

              <div className="px-3 py-2.5">
                <div className={keyClass}>{t('ams.series')}</div>
                <div className="flex items-baseline gap-1.5 min-w-0">
                  <span className="text-xs text-white font-bold truncate">
                    {data.colorReason === 'unknown_series' ? t('ams.unknownSeries') : data.series || '—'}
                  </span>
                  {data.seriesId && (
                    <span className="text-[10px] font-mono text-bambu-gray/70 shrink-0">{data.seriesId}</span>
                  )}
                </div>
              </div>

              {/* Remaining */}
              <div className="space-y-1 px-3 py-2.5">
                <div className="flex items-center justify-between">
                  <span className={`${keyClass} flex items-center gap-1`}>
                    <Droplets className="w-3 h-3" />
                    {t('ams.remaining')}
                  </span>
                  {/* weight, dot and percentage share one style, in that order: "590g • 59%" */}
                  <span data-testid="filament-card-remaining-value" className="text-xs text-white font-semibold flex items-center gap-1">
                    {assignedRemainingWeight !== null && data.fillLevel !== null && (
                      <>
                        <span data-testid="filament-card-remaining-weight">{assignedRemainingWeight}g</span>
                        <span aria-hidden="true">•</span>
                      </>
                    )}
                    <span data-testid="filament-card-remaining-percent">{data.fillLevel !== null ? `${data.fillLevel}%` : '—'}</span>
                  </span>
                </div>
                <div className="h-1.5 bg-black/40 rounded-full overflow-hidden">
                  {data.fillLevel !== null ? (
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{
                        width: `${data.fillLevel}%`,
                        backgroundColor: getFillColor(data.fillLevel),
                      }}
                    />
                  ) : (
                    <div className="h-full w-full bg-bambu-gray/30 rounded-full" />
                  )}
                </div>
              </div>

              {/* Spool: the assigned spool (its name opens it in Inventory) and an inline Assign spool button.
                  Shown for every vendor including Bambu Lab (#1133). */}
              {(inventory || spoolman?.linkedSpoolId) && (
                <div data-testid="filament-card-spool" className="px-3 py-2.5">
                  <div className={keyClass}>{t('ams.spool')}</div>
                  <div className="flex items-center justify-between gap-2 min-w-0">
                    <div className="flex items-baseline gap-1.5 min-w-0">
                      {primarySpoolId ? (
                        <>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigate(`/inventory?spool=${primarySpoolId}`);
                            }}
                            className="min-w-0 truncate text-left text-xs text-white cursor-pointer hover:text-bambu-green hover:underline focus-visible:underline focus-visible:outline-none"
                            title={t('inventory.openInInventoryTitle', { name: primarySpoolName })}
                            aria-label={t('inventory.openInInventoryNamed', { name: primarySpoolName })}
                          >
                            {inventory?.assignedSpool ? assignedSpoolName : `#${primarySpoolId}`}
                          </button>
                          {inventory?.assignedSpool && (
                            <span className="text-[10px] font-mono text-bambu-gray shrink-0">#{inventory.assignedSpool.id}</span>
                          )}
                        </>
                      ) : (
                        <span className="text-xs text-bambu-gray">—</span>
                      )}
                    </div>
                    {primarySpoolId ? null : inventory?.onAssignSpool ? (
                      <button
                        onClick={inventory.isAssigned ? undefined : (e) => {
                          e.stopPropagation();
                          inventory.onAssignSpool?.();
                        }}
                        disabled={!!inventory.isAssigned}
                        className={`${inlineButtonClass} ${inventory.isAssigned ? 'opacity-50 cursor-not-allowed' : ''}`}
                      >
                        <Package className="w-3 h-3" />
                        {t('inventory.assignSpool')}
                      </button>
                    ) : null}
                  </div>
                </div>
              )}

              {/* Profile (slot preset, spool profile or sub-brand), directly below the Spool row */}
              {data.profile && (
                <div data-testid="filament-card-profile" className="px-3 py-2.5">
                  <div className={keyClass}>{t('ams.slicerProfile')}</div>
                  <div className="text-xs text-white truncate" title={data.profile}>{data.profile}</div>
                </div>
              )}

              {/* Four labelled controls */}
              {(configureSlot?.enabled || actions) && (
                <div className="grid grid-cols-2 gap-1.5 p-3" data-testid="filament-card-controls">
                  {configureSlot?.enabled && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        configureSlot.onConfigure?.();
                      }}
                      className={slotActionTileClass}
                      title={t('ams.configureSlot')}
                    >
                      <Settings2 className="w-3 h-3" />
                      {t('ams.configure')}
                    </button>
                  )}
                  {actions}
                </div>
              )}

              {/* Low-key extras, re-homed from the old card: profile, Spoolman tag, a second
                  Open in Inventory link, and unassign. */}
              {(spoolman?.enabled || secondarySpoolId || showFooterAssign || inventory?.onUnassignSpool) && (
                <div className="px-3 py-2.5 space-y-1.5 text-[10px] text-bambu-gray">
                  {spoolman?.enabled && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="uppercase tracking-wider font-medium">{t('spoolman.spoolId')}</span>
                      {data.trayUuid ? (
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            handleCopyUuid();
                          }}
                          className="flex items-center gap-1 hover:text-white transition-colors"
                          title="Copy spool UUID"
                        >
                          <span className="font-mono truncate max-w-[80px]">{data.trayUuid.slice(0, 8)}...</span>
                          {copied ? <Check className="w-3 h-3 text-bambu-green" /> : <Copy className="w-3 h-3" />}
                        </button>
                      ) : (
                        <span>—</span>
                      )}
                    </div>
                  )}
                  {secondarySpoolId && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        navigate(`/inventory?spool=${secondarySpoolId}`);
                      }}
                      className="flex items-center gap-1 hover:text-white transition-colors"
                      title={t('inventory.openInInventoryTitle', { name: `#${secondarySpoolId}` })}
                    >
                      <Package className="w-3 h-3" />
                      {t('inventory.openInInventoryNamed', { name: `#${secondarySpoolId}` })}
                    </button>
                  )}
                  {showFooterAssign && (
                    <button
                      onClick={inventory!.isAssigned ? undefined : (e) => {
                        e.stopPropagation();
                        inventory!.onAssignSpool?.();
                      }}
                      disabled={!!inventory!.isAssigned}
                      className={`flex items-center gap-1 hover:text-white transition-colors ${inventory!.isAssigned ? 'opacity-50 cursor-not-allowed' : ''}`}
                    >
                      <Package className="w-3 h-3" />
                      {t('inventory.assignSpool')}
                    </button>
                  )}
                  {inventory?.assignedSpool && inventory.onUnassignSpool && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        inventory.onUnassignSpool?.();
                      }}
                      className="flex items-center gap-1 text-red-400 hover:text-red-300 transition-colors"
                    >
                      <Unlink className="w-3 h-3" />
                      {t('inventory.unassignSpool')}
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Arrow pointer */}
          <div
            className={`
              absolute left-1/2 -translate-x-1/2 w-0 h-0
              border-l-[6px] border-l-transparent
              border-r-[6px] border-r-transparent
              ${position === 'top'
                ? 'top-full border-t-[6px] border-t-bambu-dark-tertiary'
                : 'bottom-full border-b-[6px] border-b-bambu-dark-tertiary'}
            `}
          />
        </div>,
        document.body,
      )}

      {/* Unlink Confirmation Dialog */}
      {showUnlinkConfirm && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center" onClick={() => setShowUnlinkConfirm(false)}>
          <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" />
          <div
            className="relative bg-bambu-dark-secondary rounded-lg shadow-xl w-full max-w-sm mx-4 border border-bambu-dark-tertiary"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="p-4 space-y-4">
              <div className="space-y-2">
                <h3 className="text-base font-semibold text-white">
                  {t('spoolman.unlinkConfirmTitle')}
                </h3>
                <p className="text-sm text-bambu-gray">
                  {t('spoolman.unlinkConfirmMessage')}
                </p>
              </div>
              <div className="flex gap-2">
                <button
                  onClick={() => setShowUnlinkConfirm(false)}
                  className="flex-1 px-3 py-2 text-sm font-medium rounded transition-colors bg-bambu-dark hover:bg-bambu-dark-tertiary text-white"
                >
                  {t('common.cancel')}
                </button>
                <button
                  onClick={() => {
                    spoolman?.onUnlinkSpool?.();
                    setShowUnlinkConfirm(false);
                  }}
                  className="flex-1 px-3 py-2 text-sm font-medium rounded transition-colors bg-red-500/20 hover:bg-red-500/30 text-red-400"
                >
                  {t('inventory.unassignSpool')}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

interface EmptySlotHoverCardProps {
  children: ReactNode;
  className?: string;
  configureSlot?: ConfigureSlotConfig;
  onAssignSpool?: () => void;
  actions?: ReactNode;
  // #1322 follow-up: distinguish firmware-confirmed empty (state 9/10) from
  // a user reset where the firmware still has a spool registered. "reset"
  // surfaces the user-cleared label; undefined / "physical" keeps the
  // historical "Empty slot" wording.
  kind?: 'physical' | 'reset';
}

export function EmptySlotHoverCard({ children, className = '', configureSlot, onAssignSpool, actions, kind }: EmptySlotHoverCardProps) {
  const { t } = useTranslation();
  const [isVisible, setIsVisible] = useState(false);
  // Screen-space coords for the portaled card — same pattern as
  // FilamentHoverCard, see comment there (#1336 follow-up).
  const [coords, setCoords] = useState<{ top: number; left: number } | null>(null);
  const triggerRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const handleMouseEnter = () => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    timeoutRef.current = setTimeout(() => setIsVisible(true), 80);
  };

  const handleMouseLeave = () => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    timeoutRef.current = setTimeout(() => setIsVisible(false), 100);
  };

  useEffect(() => {
    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, []);

  useLayoutEffect(() => {
    if (!isVisible) {
      setCoords(null);
      return;
    }
    const compute = () => {
      if (!triggerRef.current || !cardRef.current) return;
      const triggerRect = triggerRef.current.getBoundingClientRect();
      const cardHeight = cardRef.current.offsetHeight;
      const cardWidth = cardRef.current.offsetWidth;
      const centerX = triggerRect.left + triggerRect.width / 2;
      const left = Math.max(8, Math.min(centerX - cardWidth / 2, window.innerWidth - cardWidth - 8));
      const top = triggerRect.top - cardHeight - 8;
      setCoords({ top, left });
    };
    compute();
    const rafId = requestAnimationFrame(compute);
    window.addEventListener('scroll', compute, true);
    window.addEventListener('resize', compute);
    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener('scroll', compute, true);
      window.removeEventListener('resize', compute);
    };
  }, [isVisible]);

  return (
    <div
      ref={triggerRef}
      className={`relative ${className}`}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
    >
      {children}

      {isVisible && createPortal(
        <div
          ref={cardRef}
          className="fixed z-[60]"
          style={{
            top: coords?.top ?? -9999,
            left: coords?.left ?? -9999,
            visibility: coords ? 'visible' : 'hidden',
          }}
          onMouseEnter={handleMouseEnter}
          onMouseLeave={handleMouseLeave}
        >
          <div className="
            bg-bambu-dark-secondary border border-bambu-dark-tertiary
            rounded-md shadow-lg overflow-hidden
          ">
            <div className="px-3 py-1.5 text-xs text-bambu-gray whitespace-nowrap">
              {kind === 'reset' ? t('ams.emptySlotReset') : t('ams.emptySlot')}
            </div>
            {/* Configure slot button */}
            {(configureSlot?.enabled || onAssignSpool || actions) && (
              <div className="px-2 pb-2 space-y-1">
                {configureSlot?.enabled && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      configureSlot.onConfigure?.();
                    }}
                    className="w-full flex items-center justify-center gap-1.5 px-2 py-1.5 text-xs font-medium rounded transition-colors bg-bambu-blue/20 hover:bg-bambu-blue/30 text-bambu-blue"
                    title={t('ams.configureSlot')}
                  >
                    <Settings2 className="w-3.5 h-3.5" />
                    {t('ams.configure')}
                  </button>
                )}
                {onAssignSpool && (
                  <button
                    onClick={(e) => { e.stopPropagation(); onAssignSpool(); }}
                    className="w-full flex items-center justify-center gap-1.5 px-2 py-1.5 text-xs font-medium rounded transition-colors bg-bambu-blue/20 hover:bg-bambu-blue/30 text-bambu-blue"
                  >
                    <Package className="w-3.5 h-3.5" />
                    {t('inventory.assignSpool')}
                  </button>
                )}
                {actions && (
                  <div className="pt-1 mt-1 border-t border-bambu-dark-tertiary grid grid-cols-2 gap-1">
                    {actions}
                  </div>
                )}
              </div>
            )}
          </div>
          <div className="
            absolute left-1/2 -translate-x-1/2 top-full w-0 h-0
            border-l-[5px] border-l-transparent
            border-r-[5px] border-r-transparent
            border-t-[5px] border-t-bambu-dark-tertiary
          " />
        </div>,
        document.body,
      )}
    </div>
  );
}
