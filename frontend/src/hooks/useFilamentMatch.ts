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

export interface FilamentMatchInput {
  /** Caller's key for this request (the printer ID), echoed in the result. */
  id: number;
  request: FilamentMatchRequest | null;
  /** Changes when the printer's loaded trays change, so the preview is asked again. */
  statusKey?: string;
}

export interface FilamentMatchResult {
  id: number;
  /** The tray each slot would use, or null when no tray passes its checks. */
  trayBySlot: Map<number, MatchedTray | null>;
  /**
   * The trays a manual pick may offer for each slot, by the matcher's own pin rule. The tray picker
   * lists exactly these. Kept while the next answer loads, so the picker does not empty on every pick.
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
  const lastEligible = useRef(new Map<number, Map<number, MatchedTray[]>>());
  const queries = useQueries({
    queries: debounced.map(({ request, statusKey }) => ({
      queryKey: ['filament-match', request, statusKey ?? ''],
      queryFn: () => api.previewFilamentMatch(request!),
      enabled: request !== null,
      retry: false,
    })),
  });

  return debounced.map((input, index) => {
    const query = queries[index];
    const data = input.request && query ? query.data : undefined;
    if (data) {
      lastEligible.current.set(input.id, new Map(data.slots.map((slot) => [slot.slot_id, slot.eligible_trays])));
    }
    return {
      id: input.id,
      trayBySlot: new Map((data?.slots ?? []).map((slot) => [slot.slot_id, slot.tray])),
      eligibleBySlot: lastEligible.current.get(input.id) ?? new Map<number, MatchedTray[]>(),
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
