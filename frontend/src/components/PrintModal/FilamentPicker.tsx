import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, FormEvent, KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, ChevronLeft, ChevronRight, Search } from 'lucide-react';
import type { AvailableFilament, FilamentSeries, FilamentSeriesColour } from '../../api/client';

/** A filament chosen for a slot. `tray_info_idx` is the series ID; a custom colour has none. */
export interface FilamentChoice {
  type: string;
  color: string;
  tray_info_idx?: string;
}

interface FilamentPickerProps {
  value: FilamentChoice | undefined;
  /** The slot's material: a custom colour is always this material. */
  slotType: string;
  ariaLabel: string;
  /** Filaments loaded on printers of the job's model that the backend offers for this slot. */
  loaded: AvailableFilament[];
  /** The catalogue for the slot's material. `undefined` while it loads. */
  series: FilamentSeries[] | undefined;
  seriesError?: boolean;
  onChange: (choice: FilamentChoice | null) => void;
}

type Path = string[]; // [brand, family, series ID]; shorter while browsing a higher level

type Row =
  | { kind: 'clear' }
  | { kind: 'heading'; text: string }
  | { kind: 'crumb' }
  | { kind: 'branch'; text: string; path: Path }
  | { kind: 'loaded'; filament: AvailableFilament }
  | { kind: 'colour'; series: FilamentSeries; colour: FilamentSeriesColour; showPath: boolean }
  | { kind: 'more'; count: number }
  | { kind: 'status'; text: string };

const SEARCH_LIMIT = 40;
const POPOVER_WIDTH = 340;
const HEX = /^#?([0-9a-fA-F]{6})$/;

const rgb = (hex: string) => hex.slice(0, 7).toLowerCase();
const swatch = (colour: { hex: string; hex2?: string | null }): CSSProperties => ({
  background: colour.hex2
    ? `linear-gradient(135deg, ${colour.hex} 50%, ${colour.hex2} 50%)`
    : colour.hex,
});

function tokens(query: string): string[] {
  return query.trim().toLowerCase().split(/\s+/).filter(Boolean);
}

function matches(haystack: string, words: string[]): boolean {
  const lower = haystack.toLowerCase();
  return words.every((word) => lower.includes(word));
}

/**
 * The "Filament to use" choice of one queue slot: a search field over a cascading catalogue.
 *
 * Not searching, the list is Loaded now followed by Brand > Family > Series > Colour, one level at a time.
 * Searching, it is one flat list of loaded and catalogue matches. A custom colour (the slot's material and
 * a hex) is always available. The component only displays what the backend sent and reports a choice.
 */
export function FilamentPicker({ value, slotType, ariaLabel, loaded, series, seriesError, onChange }: FilamentPickerProps) {
  const { t } = useTranslation();
  const listId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const hexRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [path, setPath] = useState<Path>([]);
  const [active, setActive] = useState(0);
  const [custom, setCustom] = useState(false);
  const [hex, setHex] = useState('');
  const [hexInvalid, setHexInvalid] = useState(false);
  const [position, setPosition] = useState<CSSProperties>({ visibility: 'hidden' });

  const labelOf = useCallback(
    (choice: FilamentChoice): string => {
      const sameColour = (hexValue: string) => rgb(hexValue) === rgb(choice.color);
      const fromLoaded = loaded.find(
        (f) => sameColour(f.color) && (!choice.tray_info_idx || f.tray_info_idx === choice.tray_info_idx),
      );
      if (fromLoaded) return fromLoaded.label;
      const fromCatalogue = series?.find((s) => s.series_id === choice.tray_info_idx);
      const colour = fromCatalogue?.colours.find((c) => sameColour(c.hex));
      if (fromCatalogue && colour) return `${fromCatalogue.series} ${colour.name}`;
      return `${choice.type} ${choice.color.toUpperCase()}`;
    },
    [loaded, series],
  );

  const isChosen = (choice: FilamentChoice) =>
    !!value &&
    rgb(value.color) === rgb(choice.color) &&
    (value.tray_info_idx ?? '') === (choice.tray_info_idx ?? '');

  const rows = useMemo<Row[]>(() => {
    const words = tokens(query);
    const out: Row[] = [];
    const catalogue = series ?? [];
    const loadedHeading: Row = { kind: 'heading', text: t('printModal.filamentPickerLoadedNow') };
    const catalogueHeading: Row = { kind: 'heading', text: t('printModal.filamentPickerCatalogue') };
    const catalogueStatus: Row[] = seriesError
      ? [{ kind: 'status', text: t('printModal.filamentPickerLoadError') }]
      : series === undefined
        ? [{ kind: 'status', text: t('printModal.filamentPickerLoading') }]
        : [];

    if (words.length > 0) {
      const loadedHits = loaded.filter((f) => matches(`${f.label} ${f.color} ${f.type}`, words));
      const catalogueHits = catalogue.flatMap((s) =>
        s.colours
          .filter((c) => matches(`${s.brand} ${s.family} ${s.series} ${c.name} ${c.hex}`, words))
          .map((colour) => ({ series: s, colour })),
      );
      if (loadedHits.length > 0) {
        out.push(loadedHeading, ...loadedHits.map((filament): Row => ({ kind: 'loaded', filament })));
      }
      if (catalogueHits.length > 0) {
        out.push(
          catalogueHeading,
          ...catalogueHits
            .slice(0, SEARCH_LIMIT)
            .map(({ series: s, colour }): Row => ({ kind: 'colour', series: s, colour, showPath: true })),
        );
        if (catalogueHits.length > SEARCH_LIMIT) {
          out.push({ kind: 'more', count: catalogueHits.length - SEARCH_LIMIT });
        }
      }
      if (loadedHits.length === 0 && catalogueHits.length === 0) {
        out.push({ kind: 'status', text: t('printModal.filamentPickerNoMatch', { query: query.trim() }) });
      }
      return out;
    }

    if (path.length === 0) {
      out.push({ kind: 'clear' });
      if (loaded.length > 0) {
        out.push(loadedHeading, ...loaded.map((filament): Row => ({ kind: 'loaded', filament })));
      }
      out.push(catalogueHeading, ...catalogueStatus);
      for (const brand of [...new Set(catalogue.map((s) => s.brand))]) {
        out.push({ kind: 'branch', text: brand, path: [brand] });
      }
      return out;
    }

    out.push({ kind: 'crumb' });
    const [brand, family, seriesId] = path;
    const inBrand = catalogue.filter((s) => s.brand === brand);
    if (path.length === 1) {
      for (const f of [...new Set(inBrand.map((s) => s.family))]) {
        out.push({ kind: 'branch', text: f, path: [brand, f] });
      }
    } else if (path.length === 2) {
      for (const s of inBrand.filter((x) => x.family === family)) {
        out.push({ kind: 'branch', text: s.short_name, path: [brand, family, s.series_id] });
      }
    } else {
      const chosen = inBrand.find((s) => s.series_id === seriesId);
      for (const colour of chosen?.colours ?? []) {
        out.push({ kind: 'colour', series: chosen!, colour, showPath: false });
      }
    }
    return out;
  }, [query, path, loaded, series, seriesError, t]);

  const optionRows = rows.filter((r) => r.kind === 'clear' || r.kind === 'branch' || r.kind === 'loaded' || r.kind === 'colour');
  const lastActive = Math.max(0, optionRows.length - 1);
  const activeIndex = Math.min(active, lastActive);

  const choiceOf = (row: Row): FilamentChoice | null => {
    if (row.kind === 'loaded') {
      return { type: row.filament.type, color: row.filament.color, tray_info_idx: row.filament.tray_info_idx || undefined };
    }
    if (row.kind === 'colour') {
      return { type: slotType, color: row.colour.hex, tray_info_idx: row.series.series_id };
    }
    return null;
  };

  const rowSelected = (row: Row): boolean => {
    if (row.kind === 'clear') return !value;
    const choice = choiceOf(row);
    return choice != null && isChosen(choice);
  };

  const openPicker = () => {
    // Reopening on a catalogue choice starts at its series, otherwise at the top.
    const known = value?.tray_info_idx ? series?.find((s) => s.series_id === value.tray_info_idx) : undefined;
    setPath(known ? [known.brand, known.family, known.series_id] : []);
    setQuery('');
    setActive(0);
    setCustom(false);
    setHex('');
    setHexInvalid(false);
    setOpen(true);
  };

  const closePicker = useCallback((returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) triggerRef.current?.focus();
  }, []);

  const select = (row: Row) => {
    if (row.kind === 'branch') {
      setPath(row.path);
      setActive(0);
      return;
    }
    if (row.kind === 'clear') {
      onChange(null);
    } else {
      const choice = choiceOf(row);
      if (!choice) return;
      onChange(choice);
    }
    closePicker(true);
  };

  const submitCustom = (event: FormEvent) => {
    event.preventDefault();
    // The portal keeps React's tree: without this the Print dialog's own form is submitted too.
    event.stopPropagation();
    const match = HEX.exec(hex.trim());
    if (!match) {
      setHexInvalid(true);
      return;
    }
    onChange({ type: slotType, color: `#${match[1].toUpperCase()}` });
    closePicker(true);
  };

  // Place the popover under the trigger, or above it when there is no room below.
  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const place = () => {
      const trigger = triggerRef.current!.getBoundingClientRect();
      const height = popoverRef.current?.offsetHeight ?? 0;
      const width = Math.min(POPOVER_WIDTH, window.innerWidth - 16);
      const left = Math.max(8, Math.min(trigger.left, window.innerWidth - width - 8));
      const below = trigger.bottom + 4;
      const top = below + height > window.innerHeight - 8 && trigger.top - height - 4 >= 8 ? trigger.top - height - 4 : below;
      setPosition({ left, top, width });
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [open, rows.length, custom, path]);

  useEffect(() => {
    if (!open) return;
    (custom ? hexRef.current : searchRef.current)?.focus();
  }, [open, custom]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (popoverRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onScroll = (event: Event) => {
      if (!popoverRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    document.getElementById(`${listId}-${activeIndex}`)?.scrollIntoView?.({ block: 'nearest' });
  }, [open, activeIndex, listId, rows]);

  const onSearchKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    const count = optionRows.length;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActive((activeIndex + 1) % Math.max(1, count));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((activeIndex - 1 + count) % Math.max(1, count));
    } else if (event.key === 'Home') {
      event.preventDefault();
      setActive(0);
    } else if (event.key === 'End') {
      event.preventDefault();
      setActive(lastActive);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const row = optionRows[activeIndex];
      if (row) select(row);
    } else if (event.key === 'Backspace' && query === '' && path.length > 0) {
      event.preventDefault();
      setPath(path.slice(0, -1));
      setActive(0);
    }
  };

  const onPopoverKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closePicker(true);
    } else if (event.key === 'Tab') {
      // Tab moves between the popover's own controls; leaving either end closes it.
      const controls = Array.from(
        event.currentTarget.querySelectorAll<HTMLElement>('input, button:not([tabindex="-1"])'),
      );
      const edge = event.shiftKey ? controls[0] : controls[controls.length - 1];
      if (document.activeElement === edge) {
        event.preventDefault();
        closePicker(true);
      }
    }
  };

  const crumbs = (() => {
    const names = path.map((segment, index) =>
      index === 2 ? (series?.find((s) => s.series_id === segment)?.short_name ?? segment) : segment,
    );
    return names;
  })();

  let optionIndex = -1;
  const renderRow = (row: Row, key: number) => {
    switch (row.kind) {
      case 'heading':
        return (
          <div key={key} role="presentation" className="px-2.5 pb-0.5 pt-1.5 text-[10px] uppercase tracking-wide text-bambu-gray">
            {row.text}
          </div>
        );
      case 'status':
        return (
          <div key={key} className="px-2.5 py-3 text-center text-xs text-bambu-gray">
            {row.text}
          </div>
        );
      case 'more':
        return (
          <div key={key} className="px-2.5 py-1.5 text-center text-[11px] text-bambu-gray">
            {t('printModal.filamentPickerMore', { count: row.count })}
          </div>
        );
      case 'crumb':
        return (
          <div key={key} role="presentation" className="sticky top-0 z-10 mb-0.5 flex flex-wrap items-center gap-1 border-b border-bambu-dark-tertiary bg-bambu-dark px-2.5 py-1.5 text-[11px] text-bambu-gray">
            <button
              type="button"
              tabIndex={-1}
              aria-label={t('printModal.filamentPickerBack')}
              onClick={() => { setPath(path.slice(0, -1)); setActive(0); searchRef.current?.focus(); }}
              className="px-0.5 text-bambu-gray-light hover:text-white"
            >
              <ChevronLeft className="h-3 w-3" />
            </button>
            <button
              type="button"
              tabIndex={-1}
              onClick={() => { setPath([]); setActive(0); searchRef.current?.focus(); }}
              className="px-0.5 text-bambu-gray-light hover:text-white hover:underline"
            >
              {t('printModal.filamentPickerCatalogue')}
            </button>
            {crumbs.map((name, index) => (
              <span key={index} className="flex items-center gap-1">
                <ChevronRight className="h-3 w-3" />
                {index === crumbs.length - 1 ? (
                  <span className="text-white">{name}</span>
                ) : (
                  <button
                    type="button"
                    tabIndex={-1}
                    onClick={() => { setPath(path.slice(0, index + 1)); setActive(0); searchRef.current?.focus(); }}
                    className="text-bambu-gray-light hover:text-white hover:underline"
                  >
                    {name}
                  </button>
                )}
              </span>
            ))}
          </div>
        );
      default: {
        optionIndex += 1;
        const index = optionIndex;
        const selected = rowSelected(row);
        const base = `flex min-h-7 cursor-pointer items-center gap-2 px-2.5 py-1.5 text-xs ${index === activeIndex ? 'bg-bambu-dark-tertiary' : ''}`;
        const props = {
          id: `${listId}-${index}`,
          role: 'option' as const,
          'aria-selected': selected,
          onMouseMove: () => setActive(index),
          onClick: () => select(row),
        };
        if (row.kind === 'clear') {
          return (
            <div key={key} {...props} className={base}>
              <span className="text-bambu-gray-light">{t('printModal.useOriginalFilament')}</span>
              {selected && <Check className="ml-auto h-3 w-3 text-bambu-green" />}
            </div>
          );
        }
        if (row.kind === 'branch') {
          return (
            <div key={key} {...props} className={base}>
              <span className="min-w-0 truncate text-white">{row.text}</span>
              <ChevronRight className="ml-auto h-3.5 w-3.5 shrink-0 text-bambu-gray" />
            </div>
          );
        }
        const colour =
          row.kind === 'loaded'
            ? { hex: row.filament.color, hex2: null as string | null }
            : row.colour;
        const primary = row.kind === 'loaded' ? row.filament.label : row.showPath ? `${row.series.series} ${row.colour.name}` : row.colour.name;
        const secondary =
          row.kind === 'colour' && row.showPath
            ? `${row.series.brand} › ${row.series.short_name} › ${row.colour.name}`
            : row.kind === 'colour' && loaded.some((f) => f.tray_info_idx === row.series.series_id && rgb(f.color) === rgb(row.colour.hex))
              ? t('printModal.filamentPickerLoadedNow')
              : null;
        return (
          <div key={key} {...props} className={base}>
            <span className="h-3 w-3 shrink-0 rounded-full border border-white/15" style={swatch(colour)} />
            <span className="min-w-0">
              <span className="block truncate text-white">{primary}</span>
              {secondary && <span className="block truncate text-[10px] text-bambu-gray">{secondary}</span>}
            </span>
            {selected && <Check className="ml-auto h-3 w-3 shrink-0 text-bambu-green" />}
          </div>
        );
      }
    }
  };

  const triggerLabel = value ? labelOf(value) : t('printModal.useOriginalFilament');

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        title={value ? triggerLabel : undefined}
        onClick={() => (open ? closePicker(false) : openPicker())}
        className={`flex w-full min-w-0 items-center gap-1.5 rounded border px-2 py-1 text-left text-xs bg-bambu-dark-secondary focus:outline-none focus:ring-1 focus:ring-bambu-green ${
          value ? 'border-blue-400/50 !text-blue-400 ring-1 ring-blue-400/50' : 'border-bambu-gray/30 text-bambu-gray'
        }`}
      >
        {value && (
          <span className="h-3 w-3 shrink-0 rounded-full border border-white/15" style={{ background: value.color }} />
        )}
        <span className="min-w-0 flex-1 truncate">{triggerLabel}</span>
        <ChevronDown className="h-3 w-3 shrink-0" />
      </button>
      {open &&
        createPortal(
          <div
            ref={popoverRef}
            style={{ position: 'fixed', ...position }}
            onKeyDown={onPopoverKeyDown}
            // A click must not take focus from the popover's inputs, or Escape reaches the dialog behind.
            onMouseDown={(event) => {
              if (!(event.target instanceof HTMLInputElement)) event.preventDefault();
            }}
            className="z-[100] flex flex-col overflow-hidden rounded-lg border border-bambu-dark-tertiary bg-bambu-dark shadow-xl"
          >
            <div className="flex items-center gap-1.5 border-b border-bambu-dark-tertiary p-2">
              <Search className="h-3 w-3 shrink-0 text-bambu-gray" />
              <input
                ref={searchRef}
                role="combobox"
                aria-expanded
                aria-controls={listId}
                aria-autocomplete="list"
                aria-activedescendant={optionRows.length > 0 ? `${listId}-${activeIndex}` : undefined}
                aria-label={t('printModal.filamentPickerSearch')}
                placeholder={t('printModal.filamentPickerSearch')}
                value={query}
                autoComplete="off"
                onChange={(event) => { setQuery(event.target.value); setActive(0); }}
                onKeyDown={onSearchKeyDown}
                className="min-w-0 flex-1 rounded border border-bambu-dark-tertiary bg-bambu-dark-secondary px-2 py-1 text-xs text-white focus:border-bambu-green focus:outline-none"
              />
            </div>
            <div id={listId} role="listbox" aria-label={ariaLabel} className="max-h-72 overflow-auto py-1">
              {rows.map(renderRow)}
            </div>
            <div className="border-t border-bambu-dark-tertiary p-2">
              <button
                type="button"
                aria-expanded={custom}
                onClick={() => { setCustom((current) => !current); searchRef.current?.focus(); }}
                className="w-full text-left text-xs text-bambu-gray-light hover:text-white focus-visible:text-white focus-visible:outline-none"
              >
                {custom ? '▾' : '▸'} {t('printModal.filamentPickerCustom', { type: slotType })}
              </button>
              {custom && (
                <form onSubmit={submitCustom} noValidate className="mt-2 space-y-1.5">
                  <label htmlFor={`${listId}-hex`} className="block text-[10px] text-bambu-gray">
                    {t('printModal.filamentPickerHex')}
                  </label>
                  <div className="flex items-center gap-2">
                    <span
                      className="h-3 w-3 shrink-0 rounded-full border border-white/15"
                      style={{ background: HEX.test(hex.trim()) ? `#${hex.trim().replace('#', '')}` : '#808080' }}
                    />
                    <input
                      id={`${listId}-hex`}
                      ref={hexRef}
                      value={hex}
                      maxLength={7}
                      placeholder="#C0392B"
                      autoComplete="off"
                      aria-invalid={hexInvalid}
                      onChange={(event) => { setHex(event.target.value); setHexInvalid(false); }}
                      className="min-w-0 flex-1 rounded border border-bambu-dark-tertiary bg-bambu-dark-secondary px-2 py-1 text-xs text-white aria-[invalid=true]:border-red-400 focus:outline-none"
                    />
                    <button type="submit" className="rounded bg-bambu-green px-2 py-1 text-xs text-white hover:bg-bambu-green-light">
                      {t('printModal.filamentPickerUseCustom')}
                    </button>
                  </div>
                  {hexInvalid && (
                    <p role="alert" className="text-[11px] text-red-400">
                      {t('printModal.filamentPickerHexInvalid')}
                    </p>
                  )}
                </form>
              )}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
