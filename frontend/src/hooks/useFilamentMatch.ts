import { useRef } from 'react';
import { useQueries } from '@tanstack/react-query';
import { api } from '../api/client';
import type { FilamentMatchRequest, FilamentMatchTray } from '../api/client';
import { useDebouncedValue } from './useDebouncedValue';

/** Wait this long after the last change before asking the backend again. */
const MATCH_DEBOUNCE_MS = 250;

export type MatchSlotInput = NonNullable<FilamentMatchRequest['slots']>[number];
export type MatchedTray = FilamentMatchTray;

/** The two per-slot checks a user can turn off. */
export interface SlotChecksValue {
  series: boolean;
  color: boolean;
}

/** Which checks a slot has on. */
export type SlotChecks = (slotId: number) => SlotChecksValue;

export interface MatchSource {
  archiveId?: number | null;
  libraryFileId?: number | null;
  plateId?: number | null;
}

/**
 * Build the preview request, or null when there is nothing to ask about (no
 * printer, no source file, or no filament slots).
 */
export function buildMatchRequest(
  printerId: number | null | undefined,
  source: MatchSource,
  slots: MatchSlotInput[],
): FilamentMatchRequest | null {
  if (printerId == null || slots.length === 0) return null;
  if (source.archiveId == null && source.libraryFileId == null) return null;
  return {
    printer_id: printerId,
    ...(source.archiveId != null ? { archive_id: source.archiveId } : { library_file_id: source.libraryFileId! }),
    ...(source.plateId != null ? { plate_id: source.plateId } : {}),
    slots,
  };
}

/**
 * One preview slot per sliced filament, with its two checks. A manual pick
 * (`pins`) is sent as the pinned tray; the backend always honours it.
 */
export function buildMatchSlots(
  reqs: Array<{ slot_id: number }>,
  checks: SlotChecks,
  pins: Record<number, number>,
): MatchSlotInput[] {
  return reqs.map((req) => {
    const pinned = pins[req.slot_id];
    const slotChecks = checks(req.slot_id);
    return {
      slot_id: req.slot_id,
      force_series_match: slotChecks.series,
      force_color_match: slotChecks.color,
      ...(pinned !== undefined ? { pinned_tray_id: pinned } : {}),
    };
  });
}

/** What the eligible trays depend on: printer, file, plate and slot IDs (not the picks or the checks). */
function eligibleSignature(request: FilamentMatchRequest | null): string {
  if (!request) return '';
  return JSON.stringify([
    request.printer_id,
    request.archive_id ?? null,
    request.library_file_id ?? null,
    request.plate_id ?? null,
    (request.slots ?? []).map((slot) => slot.slot_id).sort((a, b) => a - b),
  ]);
}

export interface FilamentMatchInput {
  /** Caller's key for this request (the printer ID), echoed in the result. */
  id: number;
  request: FilamentMatchRequest | null;
  /** Changes when the printer's loaded trays change, so the preview is asked again. */
  statusKey?: string;
}

export interface FilamentMatchResult {
  id: number;
  /**
   * The tray each slot would use, or null when no tray passes its checks. Kept (like `eligibleBySlot`)
   * while the next answer loads for the same printer, file, plate and slots; cleared on no request, an
   * error, or a change to any of those.
   */
  trayBySlot: Map<number, MatchedTray | null>;
  /**
   * The trays a manual pick may offer for each slot, by the matcher's own pin rule. The tray picker
   * lists exactly these. Kept while the next answer loads for the same printer, file, plate and slots, so
   * the picker does not empty on every pick; dropped as soon as any of those change or there is no request.
   */
  eligibleBySlot: Map<number, MatchedTray[]>;
  isLoading: boolean;
  isError: boolean;
}

/**
 * Ask the backend which loaded tray each slot would use, for one or more
 * printers. The matcher lives only in the backend; this is a thin, debounced
 * client for its preview endpoint. Results follow the debounced inputs, so
 * look them up by `id` rather than by position.
 */
export function useFilamentMatches(inputs: FilamentMatchInput[]): FilamentMatchResult[] {
  const debounced = useDebouncedValue(inputs, MATCH_DEBOUNCE_MS);
  const lastEligible = useRef(new Map<number, { signature: string; bySlot: Map<number, MatchedTray[]>; trays: Map<number, MatchedTray | null> }>());
  const queries = useQueries({
    queries: debounced.map(({ request, statusKey }) => ({
      queryKey: ['filament-match', request, statusKey ?? ''],
      queryFn: () => api.previewFilamentMatch(request!),
      enabled: request !== null,
      retry: false,
    })),
  });

  // A printer that has left the list keeps nothing, so it does not show an old answer if it comes back.
  const present = new Set(debounced.map((input) => input.id));
  for (const id of [...lastEligible.current.keys()]) {
    if (!present.has(id)) lastEligible.current.delete(id);
  }

  return debounced.map((input, index) => {
    const query = queries[index];
    const data = input.request && query ? query.data : undefined;
    // The eligible trays depend on the printer, the file, the plate and the slots, not on the picks or
    // checks, so they are only carried over a refetch of that same job and cleared when it changes.
    const signature = eligibleSignature(input.request);
    if (!input.request || query?.isError) {
      lastEligible.current.delete(input.id);
    } else if (data) {
      lastEligible.current.set(input.id, {
        signature,
        bySlot: new Map(data.slots.map((slot) => [slot.slot_id, slot.eligible_trays])),
        trays: new Map(data.slots.map((slot) => [slot.slot_id, slot.tray])),
      });
    }
    const stored = lastEligible.current.get(input.id);
    const kept = stored && stored.signature === signature ? stored : undefined;
    return {
      id: input.id,
      // The tray each slot would use is kept the same way while a toggle or pick refetches, so the
      // preview does not blank (and warnings keyed on it do not flicker) between answers.
      trayBySlot: kept ? kept.trays : new Map<number, MatchedTray | null>(),
      eligibleBySlot: kept ? kept.bySlot : new Map<number, MatchedTray[]>(),
      isLoading: query?.isFetching ?? false,
      isError: query?.isError ?? false,
    };
  });
}

export function useFilamentMatch(input: FilamentMatchInput): FilamentMatchResult {
  return useFilamentMatches([input])[0];
}

const NO_MATCH: Omit<FilamentMatchResult, 'id'> = {
  trayBySlot: new Map(),
  eligibleBySlot: new Map(),
  isLoading: false,
  isError: false,
};

/** The result for `id`, or an empty one while it is not in the list yet. */
export function matchResultFor(results: FilamentMatchResult[], id: number): FilamentMatchResult {
  return results.find((result) => result.id === id) ?? { id, ...NO_MATCH };
}
