import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { api } from '../api/client';
import type { PrinterStatus, Printer } from '../api/client';
import { buildLoadedFilaments, type LoadedFilament, type FilamentRequirement } from './useFilamentMapping';
import {
  buildMatchRequest,
  buildMatchSlots,
  matchResultFor,
  useFilamentMatches,
  type MatchedTray,
  type SlotChecks,
  type MatchSource,
} from './useFilamentMatch';

/**
 * Whether every slot has a tray on a printer.
 */
export type PrinterMatchStatus = 'full' | 'missing';

/**
 * Per-printer configuration for AMS mapping.
 */
export interface PerPrinterConfig {
  /** Whether this printer uses the default mapping or has custom config */
  useDefault: boolean;
  /** Manual slot overrides for this printer (slot_id -> globalTrayId) */
  manualMappings: Record<number, number>;
  /** Whether this mapping was auto-configured */
  autoConfigured: boolean;
}

/**
 * Result of filament mapping for a single printer.
 */
export interface PrinterMappingResult {
  printerId: number;
  printerName: string;
  /** Printer status data */
  status: PrinterStatus | undefined;
  /** Whether status or the match preview is still loading */
  isLoading: boolean;
  /** List of loaded filaments in this printer */
  loadedFilaments: LoadedFilament[];
  /** The tray the backend matcher picks for each slot, with manual picks applied */
  trayBySlot: Map<number, MatchedTray | null>;
  /** The trays a manual pick may offer for each slot, by the matcher's pin rule */
  eligibleBySlot: Map<number, MatchedTray[]>;
  /** Final AMS mapping (considering manual overrides) */
  /** The backend preview failed, so nothing is known about the match */
  matchError: boolean;
  /** full when every slot has a tray, missing otherwise */
  matchStatus: PrinterMatchStatus;
  /** Number of slots that have a tray */
  matchedSlots: number;
  /** Total required slots */
  totalSlots: number;
  /** Per-printer config */
  config: PerPrinterConfig;
}

/**
 * Default per-printer config (use default mapping).
 */
const DEFAULT_PRINTER_CONFIG: PerPrinterConfig = {
  useDefault: true,
  manualMappings: {},
  autoConfigured: false,
};

/** Changes when a printer's loaded trays change, so its preview is asked again. */
export function loadedTraysKey(loaded: LoadedFilament[]): string {
  return loaded
    .map((f) => `${f.globalTrayId}:${f.type}:${f.color}:${f.trayInfoIdx ?? ''}:${f.extruderId ?? ''}`)
    .join('|');
}

/**
 * Hook to manage filament mapping for multiple printers.
 * Fetches printer status for all selected printers and asks the backend matcher
 * what each printer would use.
 */
export function useMultiPrinterFilamentMapping(
  selectedPrinterIds: number[],
  printers: Printer[] | undefined,
  filamentReqs: { filaments: FilamentRequirement[] } | undefined,
  source: MatchSource,
  defaultMappings: Record<number, number>,
  perPrinterConfigs: Record<number, PerPrinterConfig>,
  setPerPrinterConfigs: React.Dispatch<React.SetStateAction<Record<number, PerPrinterConfig>>>,
  slotChecks: SlotChecks,
) {
  // Fetch printer status for all selected printers in parallel
  const statusQueries = useQueries({
    queries: selectedPrinterIds.map((printerId) => ({
      queryKey: ['printer-status', printerId],
      queryFn: () => api.getPrinterStatus(printerId),
      enabled: selectedPrinterIds.length > 0,
      staleTime: 5000, // Consider data fresh for 5 seconds
    })),
  });

  const reqs = useMemo(() => filamentReqs?.filaments ?? [], [filamentReqs]);

  const printerInputs = selectedPrinterIds.map((printerId, index) => {
    const printerStatus = statusQueries[index]?.data;
    const loadedFilaments = buildLoadedFilaments(printerStatus);
    const config = perPrinterConfigs[printerId] || DEFAULT_PRINTER_CONFIG;
    // A printer with its own mapping uses it; otherwise the shared one applies.
    const pins = config.useDefault ? defaultMappings : config.manualMappings;
    return {
      printerId,
      printerStatus,
      loadedFilaments,
      config,
      pins,
      request: printerStatus
        ? buildMatchRequest(printerId, source, buildMatchSlots(reqs, slotChecks, pins))
        : null,
    };
  });

  const matches = useFilamentMatches(
    printerInputs.map(({ printerId, request, loadedFilaments }) => ({
      id: printerId,
      request,
      statusKey: loadedTraysKey(loadedFilaments),
    })),
  );

  const printerResults: PrinterMappingResult[] = printerInputs.map((input, index) => {
    const match = matchResultFor(matches, input.printerId);
    const printer = printers?.find((p) => p.id === input.printerId);
    // Once the preview has answered it decides, so a pin whose tray is gone or
    // of another material reads as unmatched. Until then a pin counts as matched.
    const answered = match.trayBySlot.size > 0;
    const matchedSlots = reqs.filter((req) => (
      answered
        ? match.trayBySlot.get(req.slot_id) != null
        : input.pins[req.slot_id] !== undefined
    )).length;
    return {
      printerId: input.printerId,
      printerName: printer?.name || `Printer ${input.printerId}`,
      status: input.printerStatus,
      isLoading: (statusQueries[index]?.isLoading ?? false) || match.isLoading,
      loadedFilaments: input.loadedFilaments,
      trayBySlot: match.trayBySlot,
      eligibleBySlot: match.eligibleBySlot,
      matchError: match.isError,
      matchStatus: matchedSlots === reqs.length ? 'full' : 'missing',
      matchedSlots,
      totalSlots: reqs.length,
      config: input.config,
    };
  });

  // Update config for a specific printer
  const updatePrinterConfig = (printerId: number, updates: Partial<PerPrinterConfig>) => {
    setPerPrinterConfigs((prev) => ({
      ...prev,
      [printerId]: {
        ...(prev[printerId] || DEFAULT_PRINTER_CONFIG),
        ...updates,
      },
    }));
  };

  // Start a printer's own mapping from what the backend matcher would pick now,
  // so the user can change single slots. When the preview is not available the
  // mapping starts empty and the user picks the trays.
  const autoConfigurePrinter = async (printerId: number) => {
    const request = buildMatchRequest(printerId, source, buildMatchSlots(reqs, slotChecks, {}));
    let autoMapping: number[] | null = null;
    if (request) {
      try {
        autoMapping = (await api.previewFilamentMatch(request)).ams_mapping;
      } catch {
        autoMapping = null;
      }
    }

    const manualMappings: Record<number, number> = {};
    (autoMapping ?? []).forEach((globalTrayId, index) => {
      if (globalTrayId !== -1) {
        manualMappings[index + 1] = globalTrayId;
      }
    });

    updatePrinterConfig(printerId, {
      useDefault: false,
      manualMappings,
      autoConfigured: true,
    });
  };

  return {
    printerResults,
    updatePrinterConfig,
    autoConfigurePrinter,
  };
}
