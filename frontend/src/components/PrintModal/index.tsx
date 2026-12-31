import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, AlertTriangle, ChevronDown, ChevronUp, Palette, Pencil, Printer, X } from 'lucide-react';
import { Spinner } from '../Spinner';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { PrintQueueItem, PrintQueueItemCreate, PrintQueueItemCreateResponse, PrintQueueItemUpdate, SmartPlug, SpoolAssignment } from '../../api/client';
import { ApiError, api } from '../../api/client';
import { useAuth } from '../../contexts/AuthContext';
import { Card, CardContent } from '../Card';
import { Button } from '../Button';
import { ConfirmModal } from '../ConfirmModal';
import { useToast } from '../../contexts/ToastContext';
import { buildLoadedFilaments } from '../../hooks/useFilamentMapping';
import {
  buildMatchRequest,
  buildMatchSlots,
  useFilamentMatch,
  type SlotChecksValue,
} from '../../hooks/useFilamentMatch';
import { loadedTraysKey, useMultiPrinterFilamentMapping, type PerPrinterConfig } from '../../hooks/useMultiPrinterFilamentMapping';
import { getCurrencySymbol } from '../../utils/currency';
import { getBedTypeInfo } from '../../utils/bedType';
import { isGcodeCompatible } from '../../utils/printer';
import { toDateTimeLocalValue, parseUTCDate } from '../../utils/date';
import { getGlobalTrayId } from '../../utils/amsHelpers';
import { FilamentMapping } from './FilamentMapping';
import { FilamentOverride } from './FilamentOverride';
import type { FilamentChoice } from './FilamentPicker';
import { FilamentSlotsTable } from './FilamentSlotsTable';
import { PlateSelector } from './PlateSelector';
import { PrinterSelector } from './PrinterSelector';
import { getTargetLocations } from './locations';
import { PrintOptionsPanel } from './PrintOptions';
import { ScheduleOptionsPanel } from './ScheduleOptions';
import { VariantCandidates, type VariantCandidate } from './VariantCandidates';
import type {
  AssignmentMode,
  PrintModalProps,
  PrintOptions,
  PrintModalResult,
  ScheduleOptions,
} from './types';
import { DEFAULT_PRINT_OPTIONS, DEFAULT_SCHEDULE_OPTIONS } from './types';

function isPositiveId(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
}

function readQueueReceipt(response: PrintQueueItemCreateResponse, expectedQuantity: number) {
  const ids: number[] = [];
  const addId = (id: unknown) => {
    if (isPositiveId(id) && !ids.includes(id)) ids.push(id);
  };
  addId(response.id);
  const reportedIds = response.created_queue_item_ids;
  if (Array.isArray(reportedIds)) {
    reportedIds.forEach(addId);
    const complete = reportedIds.length === expectedQuantity
      && reportedIds.every(isPositiveId)
      && new Set(reportedIds).size === reportedIds.length
      && reportedIds[0] === response.id;
    return { queueItemIds: ids, certain: complete };
  }
  // Keep single-row compatibility with Grove servers predating this field.
  return { queueItemIds: ids, certain: expectedQuantity === 1 && isPositiveId(response.id) };
}

function isUncertainQueueError(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  return error.status >= 500 || error.status === 408 || error.status === 429;
}

function queueErrorOutcome(error: unknown): PrintModalResult['outcome'] {
  return error instanceof ApiError && error.status === 401 ? 'session_expired' : 'failed';
}

/**
 * Per-slot checks of a queue item being edited. Each flag is stored on its
 * own and a missing one means on, so series and colour are independent.
 */
function initialSlotChecks(item: PrintQueueItem | undefined): Record<number, SlotChecksValue> {
  const checks: Record<number, SlotChecksValue> = {};
  for (const override of item?.filament_overrides ?? []) {
    checks[override.slot_id] = {
      series: override.force_series_match !== false,
      color: override.force_color_match !== false,
    };
  }
  return checks;
}

/**
 * Unified PrintModal component that handles queue item creation and editing.
 * - 'create': Create a print queue item from an archive or library file
 * - 'edit-queue-item': Edit existing queue item
 *
 * Both archiveId and libraryFileId are supported. Library files are archived at
 * print start time by the scheduler, not when queued.
 */
export function PrintModal({
  mode,
  archiveId,
  libraryFileId,
  archiveName,
  queueItem,
  initialSelectedPrinterIds,
  initialPlateId,
  onClose,
  onSuccess,
  onResult,
  cancelRequested = false,
  cancelRequestedRef: hostCancelRequestedRef,
  onSubmissionStateChange,
  projectId,
  variantFiles,
}: PrintModalProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const { hasPermission } = useAuth();

  // Determine if we're printing a library file
  const isLibraryFile = !!libraryFileId && !archiveId;
  const isEditing = mode === 'edit-queue-item';
  // The queue item being edited; undefined when creating. Seeds the form's
  // initial state, so every field starts from what was saved.
  const editingItem = isEditing ? queueItem : undefined;
  // Editing changes one existing queue item, so options that fan a single
  // submission out into several items are only offered when creating.
  const allowMultiplePlates = !isEditing;
  const allowMultiplePrinters = !isEditing;
  const allowQuantity = !isEditing;

  // Cross-model alternatives (#671). One candidate is not a choice, so a
  // single-entry list behaves exactly like an ordinary print.
  const isCrossModel = !isEditing && (variantFiles?.length ?? 0) > 1;
  // Editing an already-queued cross-model item. The candidates are shown so the
  // dialog doesn't misrepresent the job as a plain "Any H2D" — which is what it
  // did before, offering a printer picker whose Save would have left a row with
  // both variants and a printer_id. They are not editable here: changing the
  // set after queueing needs a variant-level API that doesn't exist, and the
  // backend refuses the printer/model change either way.
  const editingVariants: VariantCandidate[] =
    (editingItem?.variants?.length ?? 0) > 1
      ? editingItem!.variants!.map((v) => ({
          id: v.library_file_id,
          filename: v.filename,
          sliced_for_model: v.target_model,
        }))
      : [];
  const hasEditingVariants = editingVariants.length > 0;
  const [candidates, setCandidates] = useState<VariantCandidate[]>(variantFiles ?? []);
  const [candidatePlates, setCandidatePlates] = useState<Record<number, number | null>>({});

  type FilamentWarningItem = {
    printerName: string;
    slotLabel: string;
    requiredGrams: number;
    remainingGrams: number;
  };

  // Multiple printer selection (used for all modes now)
  const [selectedPrinters, setSelectedPrinters] = useState<number[]>(() => {
    // Initialize with the queue item's printer if editing
    if (editingItem?.printer_id) {
      return [editingItem.printer_id];
    }
    if (initialSelectedPrinterIds?.length) {
      return initialSelectedPrinterIds;
    }
    return [];
  });

  // Multi-select plates: create mode users can pick a subset of plates
  const [selectedPlates, setSelectedPlates] = useState<Set<number>>(() => {
    if (editingItem?.plate_id != null) {
      return new Set([editingItem.plate_id]);
    }
    if (initialPlateId != null) return new Set([initialPlateId]);
    return new Set();
  });

  // Derived single-plate value for filament queries and single-select contexts
  const selectedPlate = selectedPlates.size === 1 ? [...selectedPlates][0] : null;

  // Quantity — number of independent queue items to create.
  const [quantity, setQuantity] = useState(1);

  // Per-plate quantities for multi-plate files (#342). Keyed by plate index;
  // a plate with no entry means one run. Only used in create mode on a
  // multi-plate file, where it replaces the single global Quantity field.
  const [plateQuantities, setPlateQuantities] = useState<Record<number, number>>({});

  const [printOptions, setPrintOptions] = useState<PrintOptions>(() => {
    if (editingItem) {
      return {
        bed_levelling: editingItem.bed_levelling ?? DEFAULT_PRINT_OPTIONS.bed_levelling,
        flow_cali: editingItem.flow_cali ?? DEFAULT_PRINT_OPTIONS.flow_cali,
        vibration_cali: editingItem.vibration_cali ?? DEFAULT_PRINT_OPTIONS.vibration_cali,
        layer_inspect: editingItem.layer_inspect ?? DEFAULT_PRINT_OPTIONS.layer_inspect,
        timelapse: editingItem.timelapse ?? DEFAULT_PRINT_OPTIONS.timelapse,
        nozzle_offset_cali: editingItem.nozzle_offset_cali ?? DEFAULT_PRINT_OPTIONS.nozzle_offset_cali,
      };
    }
    return DEFAULT_PRINT_OPTIONS;
  });

  const [scheduleOptions, setScheduleOptions] = useState<ScheduleOptions>(() => {
    if (editingItem) {
      const scheduledTime = editingItem.scheduled_time
        ? toDateTimeLocalValue(parseUTCDate(editingItem.scheduled_time) ?? new Date())
        : '';
      return {
        insertAtTop: false,
        postponePrint: Boolean(editingItem.scheduled_time),
        scheduledTime,
        requireManualStart: editingItem.manual_start,
        requirePreviousSuccess: editingItem.require_previous_success,
        waitForDryingComplete: editingItem.wait_for_drying_complete ?? false,
        chamberHeatSoak: editingItem.chamber_heat_soak ?? false,
        heatSoakTemperature: editingItem.heat_soak_temperature ?? 60,
        heatSoakMinutes: editingItem.heat_soak_minutes ?? 30,
        autoOffAfter: editingItem.auto_off_after,
        gcodeInjection: editingItem.gcode_injection ?? false,
      };
    }
    return DEFAULT_SCHEDULE_OPTIONS;
  });

  // Per-slot Match Series / Match Colour of the item being edited; a slot with
  // no entry has both on.
  const [slotChecksBySlot, setSlotChecksBySlot] = useState<Record<number, SlotChecksValue>>(
    () => initialSlotChecks(editingItem),
  );

  // Manual slot overrides: slot_id (1-indexed) -> globalTrayId (default mapping for single printer or all printers)
  const [manualMappings, setManualMappings] = useState<Record<number, number>>(() => {
    const mappings: Record<number, number> = {};
    for (const override of editingItem?.filament_overrides ?? []) {
      if (typeof override.pinned_tray_id === 'number') {
        mappings[override.slot_id] = override.pinned_tray_id;
      }
    }
    return mappings;
  });

  // Per-printer override configs (for multi-printer selection)
  const [perPrinterConfigs, setPerPrinterConfigs] = useState<Record<number, PerPrinterConfig>>({});

  // Assignment mode: 'printer' (specific) or 'model' (any of model)
  const [assignmentMode, setAssignmentMode] = useState<AssignmentMode>(() => {
    // Cross-model alternatives are model-based by definition — naming one
    // printer would defeat the point of offering the other file.
    if (isCrossModel) {
      return 'model';
    }
    // Initialize from queue item if editing with target_model
    if (editingItem) {
      return editingItem.target_model ? 'model' : 'printer';
    }
    // Farm-wide printing is the default for new jobs unless a caller has
    // explicitly pre-selected a printer (for example, direct print from a
    // printer page).
    return initialSelectedPrinterIds?.length ? 'printer' : 'model';
  });

  // Target model for model-based assignment
  const [targetModel, setTargetModel] = useState<string | null>(editingItem?.target_model ?? null);

  // Target location for model-based assignment (optional filter)
  const [targetLocation, setTargetLocation] = useState<string | null>(editingItem?.target_location ?? null);

  // Filament overrides for model-based assignment: slot_id -> {type, color, series ID when a catalogue filament was chosen}
  const [filamentOverrides, setFilamentOverrides] = useState<Record<number, FilamentChoice>>(() => {
    if (editingItem?.filament_overrides) {
      const overrides: Record<number, FilamentChoice> = {};
      for (const o of editingItem.filament_overrides) {
        overrides[o.slot_id] = {
          type: o.type,
          color: o.color,
          tray_info_idx: o.tray_info_idx,
        };
      }
      return overrides;
    }
    return {};
  });

  // Per-slot checks; a slot with no entry has both on. There is no job-level
  // switch: the table is where every slot is chosen on purpose.
  const slotChecks = (slotId: number): SlotChecksValue =>
    slotChecksBySlot[slotId] ?? { series: true, color: true };
  const handleSlotChecksChange = (slotId: number, change: Partial<SlotChecksValue>) => {
    setSlotChecksBySlot((current) => ({ ...current, [slotId]: { ...slotChecks(slotId), ...change } }));
  };
  const [isModelFilamentOptionsExpanded, setIsModelFilamentOptionsExpanded] = useState(false);

  // Track initial values for clearing mappings on change (edit mode only)
  const [initialPrinterIds] = useState(() => (editingItem?.printer_id ? [editingItem.printer_id] : []));
  const [editingInitialPlateId] = useState(() => editingItem?.plate_id ?? null);

  // Submission state for multi-printer
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitProgress, setSubmitProgress] = useState({ current: 0, total: 0 });
  const formCancelRequestedRef = useRef(cancelRequested);
  useEffect(() => {
    formCancelRequestedRef.current = cancelRequested;
  }, [cancelRequested]);
  const isCancelRequested = () => formCancelRequestedRef.current || !!hostCancelRequestedRef?.current;

  const [filamentWarningItems, setFilamentWarningItems] = useState<FilamentWarningItem[] | null>(null);

  // Track which printers have had the "Expand custom mapping by default" setting applied
  // This ensures the setting only affects initial state, not preventing unchecking
  const [initialExpandApplied, setInitialExpandApplied] = useState<Set<number>>(new Set());

  // For filament mapping, use first selected printer (mapping applies to all)
  const effectivePrinterId = selectedPrinters.length > 0 ? selectedPrinters[0] : null;

  // Queries
  const { data: settings } = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
  });

  // Sync print option defaults from settings once available
  const printDefaultsApplied = useRef(false);
  useEffect(() => {
    // Edited items keep their saved options rather than the global defaults.
    if (!settings || printDefaultsApplied.current || isEditing) return;
    printDefaultsApplied.current = true;
    setPrintOptions({
      bed_levelling: settings.default_bed_levelling ?? DEFAULT_PRINT_OPTIONS.bed_levelling,
      flow_cali: settings.default_flow_cali ?? DEFAULT_PRINT_OPTIONS.flow_cali,
      vibration_cali: settings.default_vibration_cali ?? DEFAULT_PRINT_OPTIONS.vibration_cali,
      layer_inspect: settings.default_layer_inspect ?? DEFAULT_PRINT_OPTIONS.layer_inspect,
      timelapse: settings.default_timelapse ?? DEFAULT_PRINT_OPTIONS.timelapse,
      nozzle_offset_cali: settings.default_nozzle_offset_cali ?? DEFAULT_PRINT_OPTIONS.nozzle_offset_cali,
    });
  }, [settings, isEditing]);

  const currencySymbol = getCurrencySymbol(settings?.currency || 'USD');
  const defaultCostPerKg = settings?.default_filament_cost ?? 0;

  const { data: printers, isLoading: loadingPrinters } = useQuery({
    queryKey: ['printers'],
    queryFn: api.getPrinters,
  });

  const targetLocations = useMemo(() => getTargetLocations(printers ?? [], targetModel), [printers, targetModel]);

  // A location only applies while it names one of the target model's active
  // printers. Clear any other (e.g. saved for a previous model) so the
  // dropdown and the saved job never disagree. This lives here, not in
  // PrinterSelector, because that is not always mounted.
  useEffect(() => {
    if (loadingPrinters || !targetLocation) return;
    if (!targetLocations.includes(targetLocation)) setTargetLocation(null);
  }, [loadingPrinters, targetLocation, targetLocations]);

  // Auto-off only has an effect when every explicitly selected printer has an
  // enabled, non-script smart plug. Model-targeted jobs are assigned later, so
  // there is no reliable printer association to expose this control for.
  const { data: smartPlugs } = useQuery({
    queryKey: ['smart-plugs'],
    queryFn: api.getSmartPlugs,
    enabled: assignmentMode === 'printer' && selectedPrinters.length > 0 && hasPermission('smart_plugs:read'),
  });
  const canAutoOffAfterPrint = useMemo(() => {
    if (assignmentMode !== 'printer' || selectedPrinters.length === 0 || !smartPlugs) return false;
    return selectedPrinters.every((printerId) => smartPlugs.some((plug: SmartPlug) => (
      plug.printer_id === printerId
      && plug.enabled
      && !(plug.plug_type === 'homeassistant' && plug.ha_entity_id?.startsWith('script.'))
    )));
  }, [assignmentMode, selectedPrinters, smartPlugs]);

  const canInsertAtTop = hasPermission('queue:insert_top');

  // Prevent stale edit state or a changed printer selection from submitting
  // privileged / inapplicable options that are no longer available.
  useEffect(() => {
    if ((!canInsertAtTop && scheduleOptions.insertAtTop) || (!canAutoOffAfterPrint && scheduleOptions.autoOffAfter)) {
      setScheduleOptions((current) => ({
        ...current,
        insertAtTop: canInsertAtTop ? current.insertAtTop : false,
        autoOffAfter: canAutoOffAfterPrint ? current.autoOffAfter : false,
      }));
    }
  }, [canInsertAtTop, canAutoOffAfterPrint, scheduleOptions.insertAtTop, scheduleOptions.autoOffAfter]);

  const { data: spoolAssignments } = useQuery({
    queryKey: ['spool-assignments'],
    queryFn: () => api.getAssignments(),
    staleTime: 30 * 1000,
    enabled: assignmentMode === 'printer',
  });

  // Fetch archive details to get sliced_for_model
  const { data: archiveDetails, isError: archiveDetailsError } = useQuery({
    queryKey: ['archive', archiveId],
    queryFn: () => api.getArchive(archiveId!),
    enabled: !!archiveId && !isLibraryFile,
  });

  // Fetch library file details to get sliced_for_model
  const { data: libraryFileDetails, isError: libraryFileDetailsError } = useQuery({
    queryKey: ['library-file', libraryFileId],
    queryFn: () => api.getLibraryFile(libraryFileId!),
    enabled: isLibraryFile && !!libraryFileId,
  });

  // Get sliced_for_model from archive or library file
  // A queue item carries its own value, which outlives a library file that has since been trashed.
  const slicedForModel = archiveDetails?.sliced_for_model || libraryFileDetails?.sliced_for_model
    || editingItem?.sliced_for_model || null;
  // Until the file's details arrive, a null sliced model means "not known yet", not "any printer",
  // so no target is preselected and nothing can be submitted. Cross-model jobs carry a model per
  // candidate and do not depend on this.
  const sourceDetails = isLibraryFile ? libraryFileDetails : archiveDetails;
  const awaitingSourceDetails = !isEditing && !isCrossModel && !!(archiveId || libraryFileId) && !sourceDetails;
  const sourceDetailsFailed = awaitingSourceDetails
    && (isLibraryFile ? libraryFileDetailsError : archiveDetailsError);

  const incompatibleSelectedPrinters = useMemo(() => {
    if (assignmentMode !== 'printer' || !slicedForModel) return [];
    return selectedPrinters.flatMap((printerId) => {
      const printer = printers?.find((candidate) => candidate.id === printerId);
      return printer?.model && !isGcodeCompatible(slicedForModel, printer.model) ? [printer] : [];
    });
  }, [assignmentMode, printers, selectedPrinters, slicedForModel]);

  const noCompatibleModel = !isCrossModel && assignmentMode === 'model' && !!slicedForModel && !!printers
    && !printers.some((printer) => printer.is_active && printer.model && isGcodeCompatible(slicedForModel, printer.model));

  // Fetch plates for archives
  const { data: archivePlatesData, isError: archivePlatesError } = useQuery({
    queryKey: ['archive-plates', archiveId],
    queryFn: () => api.getArchivePlates(archiveId!),
    enabled: !!archiveId && !isLibraryFile,
    retry: false,
  });

  // Fetch plates for library files
  const {
    data: libraryPlatesData,
    isLoading: libraryPlatesLoading,
    isError: libraryPlatesError,
  } = useQuery({
    queryKey: ['library-file-plates', libraryFileId],
    queryFn: () => api.getLibraryFilePlates(libraryFileId!),
    enabled: isLibraryFile && !!libraryFileId,
    retry: false,
  });

  // Combine plates data from either source
  const platesData = isLibraryFile ? libraryPlatesData : archivePlatesData;
  const invalidInitialPlate = initialPlateId != null
    && !!libraryPlatesData
    && !libraryPlatesData.plates.some((plate) => plate.index === initialPlateId);
  const initialPlateUnavailable = initialPlateId != null
    && (libraryPlatesError || invalidInitialPlate);

  // Fetch filament requirements for archives
  const { data: archiveFilamentReqs, isError: archiveFilamentReqsError } = useQuery({
    queryKey: ['archive-filaments', archiveId, selectedPlate],
    queryFn: () => api.getArchiveFilamentRequirements(archiveId!, selectedPlate ?? undefined),
    enabled: !!archiveId && !isLibraryFile && (selectedPlate !== null || !platesData?.is_multi_plate),
    retry: false,
  });

  // Fetch filament requirements for library files (with plate support)
  const { data: libraryFilamentReqs } = useQuery({
    queryKey: ['library-file-filaments', libraryFileId, selectedPlate],
    queryFn: () => api.getLibraryFileFilamentRequirements(libraryFileId!, selectedPlate ?? undefined),
    enabled: isLibraryFile && !!libraryFileId && (selectedPlate !== null || !platesData?.is_multi_plate),
  });

  // Track if archive data couldn't be loaded (archive deleted or file missing)
  const archiveDataMissing = !isLibraryFile && (archivePlatesError || archiveFilamentReqsError);

  // Combine filament requirements from either source
  const effectiveFilamentReqs = isLibraryFile ? libraryFilamentReqs : archiveFilamentReqs;

  // The job's slots, so the backend can say which available filament each slot may be offered.
  const availableFilamentSlots = useMemo(
    () => (effectiveFilamentReqs?.filaments ?? []).map((f) => ({ slot_id: f.slot_id, type: f.type, nozzle_id: f.nozzle_id })),
    [effectiveFilamentReqs],
  );

  // Fetch available filaments for model-based assignment (for filament override UI)
  const { data: availableFilaments } = useQuery({
    queryKey: ['available-filaments', targetModel, targetLocation, availableFilamentSlots],
    queryFn: () => api.getAvailableFilaments(targetModel!, targetLocation ?? undefined, availableFilamentSlots),
    enabled: assignmentMode === 'model' && !!targetModel && availableFilamentSlots.length > 0,
  });

  // A cross-model job (#671) has no single target model, so the query above is
  // disabled and the override UI would silently vanish — leaving less control
  // than the ordinary "Any X1C" flow offers. Ask each candidate's model instead
  // and offer the union: the job can land on any of them, so anything loaded on
  // any of them is a legitimate choice. Picking one only some models have is
  // allowed and meaningful — it narrows which candidates can match.
  const candidateModels = useMemo(
    () => Array.from(new Set(candidates.map((c) => c.sliced_for_model).filter((m): m is string => !!m))),
    [candidates],
  );
  const candidateFilamentQueries = useQueries({
    queries: isCrossModel
      ? candidateModels.map((model) => ({
          enabled: availableFilamentSlots.length > 0,
          queryKey: ['available-filaments', model, targetLocation, availableFilamentSlots],
          queryFn: () => api.getAvailableFilaments(model, targetLocation ?? undefined, availableFilamentSlots),
        }))
      : [],
  });
  const crossModelFilaments = useMemo(() => {
    const seen = new Map<string, NonNullable<typeof availableFilaments>[number]>();
    const merged: NonNullable<typeof availableFilaments> = [];
    for (const query of candidateFilamentQueries) {
      for (const filament of query.data ?? []) {
        // Same type+colour+series loaded on two models is one choice, not two. The job can land on any
        // candidate, so a filament is offered for a slot when it is eligible for it on any model (union).
        const key = `${filament.type}|${filament.color}|${filament.tray_info_idx}`;
        const existing = seen.get(key);
        if (!existing) {
          const copy = { ...filament, eligible_slot_ids: [...filament.eligible_slot_ids] };
          seen.set(key, copy);
          merged.push(copy);
        } else {
          for (const slotId of filament.eligible_slot_ids) {
            if (!existing.eligible_slot_ids.includes(slotId)) existing.eligible_slot_ids.push(slotId);
          }
        }
      }
    }
    return merged;
  }, [candidateFilamentQueries]);

  const effectiveAvailableFilaments = isCrossModel ? crossModelFilaments : availableFilaments;

  // Only fetch printer status when single printer selected (for filament mapping)
  const { data: printerStatus } = useQuery({
    queryKey: ['printer-status', effectivePrinterId],
    queryFn: () => api.getPrinterStatus(effectivePrinterId!),
    enabled: !!effectivePrinterId,
  });

  // Single-printer flow: ask the backend matcher what each slot would use.
  // The slots carry the per-slot checks and the manual picks (pins).
  const matchSource = {
    archiveId: isLibraryFile ? null : archiveId,
    libraryFileId: isLibraryFile ? libraryFileId : null,
    plateId: selectedPlate,
  };
  const singlePrinterMatch = useFilamentMatch({
    id: effectivePrinterId ?? 0,
    request: assignmentMode === 'printer' && selectedPrinters.length === 1 && printerStatus
      ? buildMatchRequest(
          effectivePrinterId,
          matchSource,
          buildMatchSlots(effectiveFilamentReqs?.filaments ?? [], slotChecks, manualMappings),
        )
      : null,
    statusKey: loadedTraysKey(buildLoadedFilaments(printerStatus)),
  });

  const handleManualMappingChange = (nextMappings: Record<number, number>) => {
    const loaded = buildLoadedFilaments(printerStatus);
    const changedSlotIds = new Set(
      [...Object.keys(manualMappings), ...Object.keys(nextMappings)]
        .map(Number)
        .filter((slotId) => manualMappings[slotId] !== nextMappings[slotId]),
    );

    setManualMappings(nextMappings);
    if (changedSlotIds.size === 0) return;

    setFilamentOverrides((current) => {
      const next = { ...current };
      for (const slotId of changedSlotIds) {
        const globalTrayId = nextMappings[slotId];
        if (globalTrayId == null) {
          delete next[slotId];
          continue;
        }
        const selected = loaded.find((filament) => filament.globalTrayId === globalTrayId);
        if (selected) {
          next[slotId] = { type: selected.type, color: selected.color };
        }
      }
      return next;
    });
  };

  // Multi-printer filament mapping (for per-printer configuration)
  const multiPrinterMapping = useMultiPrinterFilamentMapping(
    selectedPrinters,
    printers,
    effectiveFilamentReqs,
    matchSource,
    manualMappings,
    perPrinterConfigs,
    setPerPrinterConfigs,
    slotChecks,
  );

  // Auto-select first plate when plates load (single or multi-plate)
  useEffect(() => {
    if (initialPlateId != null) return;
    if (platesData?.plates && platesData.plates.length >= 1 && selectedPlates.size === 0) {
      setSelectedPlates(new Set([platesData.plates[0].index]));
    }
  }, [initialPlateId, platesData, selectedPlates.size]);

  // Auto-select first printer when only one available
  useEffect(() => {
    // Skip auto-select for edit mode (already initialized from queueItem)
    if (isEditing || awaitingSourceDetails) return;
    const activePrinters = printers?.filter(p => p.is_active) || [];
    if (activePrinters.length === 1 && selectedPrinters.length === 0) {
      setSelectedPrinters([activePrinters[0].id]);
    }
  }, [isEditing, awaitingSourceDetails, printers, selectedPrinters.length]);

  // Clear manual mappings and per-printer configs when printer or plate changes
  useEffect(() => {
    if (isEditing) {
      // For edit mode, clear mappings if printer selection or plate changed from initial
      const printersChanged = JSON.stringify(selectedPrinters.sort()) !== JSON.stringify(initialPrinterIds.sort());
      if (printersChanged || selectedPlate !== editingInitialPlateId) {
        setManualMappings({});
        setPerPrinterConfigs({});
        setInitialExpandApplied(new Set());
      }
    } else {
      setManualMappings({});
      setPerPrinterConfigs({});
      setInitialExpandApplied(new Set());
    }
  }, [isEditing, selectedPrinters, selectedPlate, initialPrinterIds, editingInitialPlateId]);

  // A tray selected in the single-printer mapping is converted into a
  // type/colour profile override for the queue payload. That profile belongs
  // to the printer whose tray was selected; do not carry it across a direct
  // switch to another specific printer where it may no longer be loaded.
  const previousSelectedPrinters = useRef<number[] | null>(null);
  useEffect(() => {
    const previous = previousSelectedPrinters.current;
    const printerSelectionChanged = previous !== null
      && (previous.length !== selectedPrinters.length
        || previous.some((printerId, index) => printerId !== selectedPrinters[index]));

    if (assignmentMode === 'printer' && printerSelectionChanged) {
      setFilamentOverrides({});
    }

    previousSelectedPrinters.current = [...selectedPrinters];
  }, [assignmentMode, selectedPrinters]);

  // Clear filament overrides when target model or plate changes (but not on initial mount for edit mode)
  const [prevTargetModel, setPrevTargetModel] = useState(targetModel);
  const [prevPlateForOverrides, setPrevPlateForOverrides] = useState(selectedPlate);
  useEffect(() => {
    if (targetModel !== prevTargetModel || selectedPlate !== prevPlateForOverrides) {
      setPrevTargetModel(targetModel);
      setPrevPlateForOverrides(selectedPlate);
      // Don't clear on initial render in edit mode (values are initialized from queueItem)
      if (!isEditing || prevTargetModel !== null) {
        setFilamentOverrides({});
      }
    }
  }, [targetModel, selectedPlate, prevTargetModel, prevPlateForOverrides, isEditing]);

  // Auto-expand per-printer mapping when setting is enabled and multiple printers selected
  // Only applies once per printer on initial selection, not when user unchecks
  useEffect(() => {
    if (!settings?.per_printer_mapping_expanded) return;
    if (selectedPrinters.length <= 1) return;

    // Only auto-configure printers that:
    // 1. Haven't had initial expand applied yet
    // 2. Have their status loaded (so auto-configure will actually work)
    const printersReadyForExpand = selectedPrinters.filter(printerId => {
      if (initialExpandApplied.has(printerId)) return false;

      // Check if this printer has status loaded
      const result = multiPrinterMapping.printerResults.find(r => r.printerId === printerId);
      return result && result.status && !result.isLoading;
    });

    if (printersReadyForExpand.length > 0) {
      // Mark these printers as having been initially expanded
      setInitialExpandApplied(prev => {
        const next = new Set(prev);
        printersReadyForExpand.forEach(id => next.add(id));
        return next;
      });

      // Auto-configure printers
      printersReadyForExpand.forEach(printerId => {
        multiPrinterMapping.autoConfigurePrinter(printerId);
      });
    }
  }, [settings?.per_printer_mapping_expanded, selectedPrinters, initialExpandApplied, multiPrinterMapping]);

  // Close on Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !isSubmitting) onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose, isSubmitting]);

  const isMultiPlate = platesData?.is_multi_plate ?? false;
  const plates = platesData?.plates ?? [];

  const spoolAssignmentsByPrinter = useMemo(() => {
    const map = new Map<number, Map<number, SpoolAssignment>>();
    if (!spoolAssignments) return map;
    spoolAssignments.forEach((assignment) => {
      const isExternal = assignment.ams_id === 255;
      const globalTrayId = getGlobalTrayId(
        assignment.ams_id,
        assignment.tray_id,
        isExternal
      );
      const printerMap = map.get(assignment.printer_id) ?? new Map();
      printerMap.set(globalTrayId, assignment);
      map.set(assignment.printer_id, printerMap);
    });
    return map;
  }, [spoolAssignments]);

  const filamentWarningMessage = useMemo(() => {
    if (!filamentWarningItems || filamentWarningItems.length === 0) return '';
    const lines = filamentWarningItems.map((item) =>
      t('printModal.insufficientFilamentLine', {
        printer: item.printerName,
        slot: item.slotLabel,
        required: Math.round(item.requiredGrams),
        remaining: Math.round(item.remainingGrams),
      })
    );
    return [t('printModal.insufficientFilamentMessage'), ...lines].join('\n');
  }, [filamentWarningItems, t]);

  // Refresh the shared queue-work summary after local mutations. The server
  // also broadcasts committed changes from API clients and the scheduler.
  const invalidateQueueState = () => {
    queryClient.invalidateQueries({ queryKey: ['queue'] });
    queryClient.invalidateQueries({ queryKey: ['printerQueueWork'] });
  };

  // Add to queue mutation (single printer)
  const addToQueueMutation = useMutation({
    mutationFn: (data: PrintQueueItemCreate) => api.addToQueue(data),
  });

  // Update queue item mutation
  // Toasts, cache invalidation and closing are handled once by handleSubmit's
  // result summary, the same as for created items.
  const updateQueueMutation = useMutation({
    mutationFn: (data: PrintQueueItemUpdate) => api.updateQueueItem(queueItem!.id, data),
  });

  const handleSubmit = async (e?: React.FormEvent, options?: { skipFilamentCheck?: boolean }) => {
    e?.preventDefault();

    if (initialPlateId != null && (libraryPlatesLoading || initialPlateUnavailable)) {
      showToast(`Plate ${initialPlateId} is not available in this file`, 'error');
      return;
    }

    if (
      !options?.skipFilamentCheck &&
      !settings?.disable_filament_warnings &&
      assignmentMode === 'printer'
    ) {
      const warningItems: FilamentWarningItem[] = [];
      const filamentReqs = effectiveFilamentReqs?.filaments ?? [];

      if (filamentReqs.length > 0 && spoolAssignmentsByPrinter.size > 0) {
        const getRemainingWeight = (labelWeight: number, weightUsed: number) => {
          if (!Number.isFinite(labelWeight) || labelWeight <= 0) return null;
          if (!Number.isFinite(weightUsed) || weightUsed < 0) return null;
          return Math.max(0, labelWeight - weightUsed);
        };

        for (const printerId of selectedPrinters) {
          // The tray each slot uses on this printer: a pick, else what the
          // matcher chose.
          const printerResult = selectedPrinters.length > 1
            ? multiPrinterMapping.printerResults.find((result) => result.printerId === printerId)
            : undefined;
          const trayBySlot = printerResult ? printerResult.trayBySlot : singlePrinterMatch.trayBySlot;
          const pins = printerResult
            ? (printerResult.config.useDefault ? manualMappings : printerResult.config.manualMappings)
            : manualMappings;

          const printerStatusForWarning = selectedPrinters.length > 1
            ? multiPrinterMapping.printerResults.find((result) => result.printerId === printerId)?.status
            : printerStatus;

          const loadedFilaments = buildLoadedFilaments(printerStatusForWarning);
          const slotLabelByTray = new Map(loadedFilaments.map((f) => [f.globalTrayId, f.label]));
          const assignments = spoolAssignmentsByPrinter.get(printerId);
          const printerName = printers?.find((p) => p.id === printerId)?.name ?? `Printer ${printerId}`;

          if (!assignments) continue;

          filamentReqs.forEach((req) => {
            if (!req.slot_id || req.slot_id <= 0) return;
            const globalTrayId = pins[req.slot_id] ?? trayBySlot.get(req.slot_id)?.global_tray_id;
            if (globalTrayId === undefined) return;

            const assignment = assignments.get(globalTrayId);
            const spool = assignment?.spool;
            if (!spool) return;

            const remainingGrams = getRemainingWeight(spool.label_weight, spool.weight_used);
            if (remainingGrams === null) return;
            if (remainingGrams >= req.used_grams) return;

            warningItems.push({
              printerName,
              slotLabel: slotLabelByTray.get(globalTrayId) ?? `Slot ${req.slot_id}`,
              requiredGrams: req.used_grams,
              remainingGrams,
            });
          });
        }
      }

      if (warningItems.length > 0) {
        setFilamentWarningItems(warningItems);
        return;
      }
    }

    // Validate printer/model selection
    if (assignmentMode === 'printer' && selectedPrinters.length === 0) {
      showToast('Please select at least one printer', 'error');
      return;
    }
    if (assignmentMode === 'printer' && incompatibleSelectedPrinters.length > 0) {
      showToast(
        t('printers.incompatibleFile', 'This file was sliced for {{slicedFor}}, but this printer is a {{printerModel}}', {
          slicedFor: slicedForModel,
          printerModel: incompatibleSelectedPrinters[0].model,
        }),
        'error',
      );
      return;
    }
    // A cross-model job has no single target model — each candidate carries its
    // own, and the backend gates each of them separately. Both checks below are
    // about the one-model case only.
    if (!isCrossModel && assignmentMode === 'model' && !targetModel) {
      showToast('Please select a target printer model', 'error');
      return;
    }
    // Cross-model safety gate (#2578) — mirrors the backend's 400 so the user
    // gets inline feedback instead of a failed request.
    if (!isCrossModel && assignmentMode === 'model' && !isGcodeCompatible(slicedForModel, targetModel)) {
      showToast(`File was sliced for ${slicedForModel} and cannot be dispatched to ${targetModel} printers`, 'error');
      return;
    }

    setIsSubmitting(true);
    onSubmissionStateChange?.(true);
    // Calculate total API calls: plates × printers (or 1 for model-based)
    const platesToQueue = selectedPlates.size > 1
      ? plates.filter(p => selectedPlates.has(p.index))
      : [null];
    const totalCount = assignmentMode === 'model'
      ? platesToQueue.length
      : selectedPrinters.length * platesToQueue.length;
    setSubmitProgress({ current: 0, total: totalCount });

    const results: { success: number; failed: number; errors: string[] } = {
      success: 0,
      failed: 0,
      errors: [],
    };
    const queueItemIds: number[] = [];
    let uncertainOutcome = false;
    let sessionExpired = false;

    // Convert filament overrides from Record to array format for API.
    // Include all slots that either have a user override or have force_color_match enabled
    // (which is the default for model-based assignment).
    const buildFilamentOverridesArray = () => {
      const entries: Array<{
        slot_id: number;
        type: string;
        color: string;
        tray_info_idx?: string;
        force_color_match: boolean;
        force_series_match: boolean;
        pinned_tray_id?: number;
      }> = [];
      // A tray picked by hand is a per-slot pin; a model-based job has no printer to pick on.
      const pinnedTrays: Record<number, number> = assignmentMode === 'printer' ? manualMappings : {};
      const checksFor = (slotId: number) => ({
        force_color_match: slotChecks(slotId).color,
        force_series_match: slotChecks(slotId).series,
        pinned_tray_id: pinnedTrays[slotId],
      });

      // Process all slots from filament requirements (to capture force_color_match defaults)
      if (effectiveFilamentReqs?.filaments) {
        for (const req of effectiveFilamentReqs.filaments) {
          const userOverride = filamentOverrides[req.slot_id];
          const effectiveType = userOverride?.type ?? req.type;
          const effectiveColor = userOverride?.color ?? req.color;

          // Include every known slot so the job-level policy is explicit and
          // survives clients or API versions with different defaults.
          entries.push({
            slot_id: req.slot_id,
            type: effectiveType,
            color: effectiveColor,
            ...(userOverride?.tray_info_idx != null ? { tray_info_idx: userOverride.tray_info_idx } : {}),
            ...checksFor(req.slot_id),
          });
        }
      } else {
        // Fallback: no filament requirements data — only include explicit user overrides
        for (const [slotId, { type, color, tray_info_idx }] of Object.entries(filamentOverrides)) {
          const id = parseInt(slotId, 10);
          entries.push({ slot_id: id, type, color, ...(tray_info_idx != null ? { tray_info_idx } : {}), ...checksFor(id) });
        }
      }

      return entries.length > 0 ? entries : undefined;
    };

    const filamentOverridesArray = buildFilamentOverridesArray();

    const getFilamentOverridesForPrinter = (printerId: number | null) => {
      if (!filamentOverridesArray || printerId == null || selectedPrinters.length <= 1) {
        return filamentOverridesArray;
      }

      const config = perPrinterConfigs[printerId];
      const result = multiPrinterMapping.printerResults.find((entry) => entry.printerId === printerId);
      if (!config || config.useDefault || !result) {
        return filamentOverridesArray;
      }

      return filamentOverridesArray.map((override) => {
        const selectedTrayId = config.manualMappings[override.slot_id];
        if (selectedTrayId == null) return override;
        const selected = result.loadedFilaments.find((filament) => filament.globalTrayId === selectedTrayId);
        if (!selected) return override;
        // A tray picked for this printer is a manual pick: both checks are skipped.
        return {
          ...override,
          type: selected.type,
          color: selected.color,
          pinned_tray_id: selectedTrayId,
        };
      });
    };

    // Cross-model alternatives (#671): ONE item carrying a candidate per file,
    // in the order the user arranged. This returns before the plate/printer
    // fan-out below because it deliberately fans out to nothing — the whole
    // point is that exactly one of these candidates ever runs.
    //
    // Filament overrides are shared rather than per-candidate, matching how
    // single-model assignment already behaves: the printer is unknown at queue
    // time, so what is expressed here is "this job needs PETG", which is true of
    // every slice of the same job. The AMS mapping is likewise absent — the
    // scheduler computes it against the printer it actually picks.
    if (isCrossModel) {
      if (isCancelRequested()) {
        onResult?.({ outcome: 'cancelled', queueItemIds: [] });
        setIsSubmitting(false);
        onSubmissionStateChange?.(false);
        return;
      }
      try {
        const response = await api.addToQueue({
          variants: candidates.map((c) => ({
            library_file_id: c.id,
            plate_id: candidatePlates[c.id] ?? null,
            filament_overrides: filamentOverridesArray,
          })),
          target_location: targetLocation,
          require_previous_success: scheduleOptions.requirePreviousSuccess,
          auto_off_after: scheduleOptions.autoOffAfter,
          gcode_injection: scheduleOptions.gcodeInjection,
          manual_start: scheduleOptions.requireManualStart,
          scheduled_time: scheduleOptions.postponePrint && scheduleOptions.scheduledTime
            ? new Date(scheduleOptions.scheduledTime).toISOString()
            : undefined,
          quantity,
          ...printOptions,
          project_id: projectId ?? undefined,
        });
        if (onResult) {
          const receipt = readQueueReceipt(response, quantity);
          if (!receipt.certain) {
            onResult({
              outcome: 'uncertain',
              queueItemIds: receipt.queueItemIds,
              message: 'Grove could not confirm every created queue item. Check the Grove queue before trying again.',
            });
            if (receipt.queueItemIds.length > 0) invalidateQueueState();
            showToast('Grove could not confirm every created queue item. Check the queue before trying again.', 'error');
            return;
          }
          onResult({ outcome: 'success', queueItemIds: receipt.queueItemIds });
        }
        showToast(t('printModal.variants.queued', { count: candidates.length }), 'success');
        invalidateQueueState();
        onSuccess?.();
        onClose();
      } catch (error) {
        const outcome = isUncertainQueueError(error) ? 'uncertain' : queueErrorOutcome(error);
        onResult?.({
          outcome,
          queueItemIds,
          message: outcome === 'uncertain'
            ? 'Grove could not confirm whether the request was accepted. Check the Grove queue before trying again.'
            : (error instanceof Error ? error.message : String(error)),
        });
        showToast(error instanceof Error ? error.message : String(error), 'error');
      } finally {
        setIsSubmitting(false);
        onSubmissionStateChange?.(false);
      }
      return;
    }

    // Editing updates the one existing item and never creates new jobs, so it
    // returns here rather than entering the plate × printer fan-out below.
    if (isEditing) {
      const printerId = assignmentMode === 'printer' ? selectedPrinters[0] : null;
      const updateData: PrintQueueItemUpdate = {
        printer_id: printerId,
        target_model: assignmentMode === 'model' ? targetModel : null,
        target_location: assignmentMode === 'model' ? targetLocation : null,
        filament_overrides: getFilamentOverridesForPrinter(printerId) || null,
        require_previous_success: scheduleOptions.requirePreviousSuccess,
        wait_for_drying_complete: scheduleOptions.waitForDryingComplete,
        chamber_heat_soak: scheduleOptions.chamberHeatSoak,
        heat_soak_temperature: scheduleOptions.chamberHeatSoak ? scheduleOptions.heatSoakTemperature : 60,
        heat_soak_minutes: scheduleOptions.chamberHeatSoak ? scheduleOptions.heatSoakMinutes : 30,
        auto_off_after: canAutoOffAfterPrint ? scheduleOptions.autoOffAfter : false,
        gcode_injection: scheduleOptions.gcodeInjection,
        manual_start: scheduleOptions.requireManualStart,
        plate_id: selectedPlate,
        scheduled_time: scheduleOptions.postponePrint && scheduleOptions.scheduledTime
          ? new Date(scheduleOptions.scheduledTime).toISOString()
          : null,
        // Persist "Print Anyway" so the scheduler doesn't re-hold the item.
        skip_filament_check: options?.skipFilamentCheck === true ? true : undefined,
        ...printOptions,
      };
      try {
        await updateQueueMutation.mutateAsync(updateData);
        showToast(t('printModal.queueItemUpdated'));
        invalidateQueueState();
        onSuccess?.();
        onClose();
      } catch (error) {
        showToast(`Failed: ${(error as Error).message}`, 'error');
      } finally {
        setIsSubmitting(false);
        onSubmissionStateChange?.(false);
      }
      return;
    }

    const topInsertionCounts = new Map<string, number>();

    const applyTopInsertion = (
      queueData: PrintQueueItemCreate,
      printerId: number | null,
      itemCount = 1,
    ) => {
      if (!canInsertAtTop || !scheduleOptions.insertAtTop) return;
      const scopeKey = printerId !== null ? `printer:${printerId}` : 'unassigned';
      const insertPosition = (topInsertionCounts.get(scopeKey) ?? 0) + 1;
      queueData.insert_at_top = true;
      queueData.insert_position = insertPosition;
      topInsertionCounts.set(scopeKey, insertPosition + itemCount - 1);
    };

    // Queue data for each created item
    const getQueueData = (printerId: number | null, plateOverride?: number | null): PrintQueueItemCreate => {
      const printerOverrides = getFilamentOverridesForPrinter(printerId);
      return {
        printer_id: assignmentMode === 'printer' ? printerId : null,
        target_model: assignmentMode === 'model' ? targetModel : null,
        target_location: assignmentMode === 'model' ? targetLocation : null,
        // Persist colour requirements for both model-based and explicitly
        // assigned printers. Multi-printer manual mappings become each job's
        // enforced profile rather than only an AMS slot hint.
        filament_overrides: printerOverrides,
        // Use library_file_id for library files, archive_id for archives
        archive_id: isLibraryFile ? undefined : archiveId,
        library_file_id: isLibraryFile ? libraryFileId : undefined,
        require_previous_success: scheduleOptions.requirePreviousSuccess,
        wait_for_drying_complete: scheduleOptions.waitForDryingComplete,
        chamber_heat_soak: scheduleOptions.chamberHeatSoak,
        heat_soak_temperature: scheduleOptions.chamberHeatSoak ? scheduleOptions.heatSoakTemperature : 60,
        heat_soak_minutes: scheduleOptions.chamberHeatSoak ? scheduleOptions.heatSoakMinutes : 30,
        auto_off_after: canAutoOffAfterPrint ? scheduleOptions.autoOffAfter : false,
        gcode_injection: scheduleOptions.gcodeInjection,
        manual_start: scheduleOptions.requireManualStart,
        // When the user clicks "Print Anyway" on the frontend deficit warning,
        // persist that acknowledgement so the scheduler doesn't immediately
        // re-flag the item on its first dispatch tick (#1698-followup).
        skip_filament_check: options?.skipFilamentCheck === true ? true : undefined,
        plate_id: plateOverride !== undefined ? plateOverride : selectedPlate,
        scheduled_time: scheduleOptions.postponePrint && scheduleOptions.scheduledTime
          ? new Date(scheduleOptions.scheduledTime).toISOString()
          : undefined,
        ...printOptions,
        project_id: projectId ?? undefined,
      };
    };

    let progressCounter = 0;
    const submitQueueData = async (queueData: PrintQueueItemCreate, label?: string) => {
      if (isCancelRequested() || uncertainOutcome || sessionExpired) return;
      progressCounter++;
      setSubmitProgress({ current: progressCounter, total: totalCount });
      try {
        const response = await addToQueueMutation.mutateAsync(queueData);
        if (onResult) {
          const receipt = readQueueReceipt(response, queueData.quantity ?? 1);
          const duplicateId = receipt.queueItemIds.some((id) => queueItemIds.includes(id));
          receipt.queueItemIds.forEach((id) => {
            if (!queueItemIds.includes(id)) queueItemIds.push(id);
          });
          if (!receipt.certain || duplicateId) {
            uncertainOutcome = true;
            return;
          }
        }
        results.success++;
      } catch (error) {
        if (onResult && isUncertainQueueError(error)) {
          uncertainOutcome = true;
          return;
        }
        if (onResult && error instanceof ApiError && error.status === 401) sessionExpired = true;
        const detail = error instanceof Error ? error.message : String(error);
        results.failed++;
        results.errors.push(label ? `${label}: ${detail}` : detail);
      }
    };

    // Model-based assignment
    if (assignmentMode === 'model') {
      for (const plate of platesToQueue) {
        if (isCancelRequested() || uncertainOutcome || sessionExpired) break;
        const plateId = plate ? plate.index : selectedPlate;
        const queueData = getQueueData(null, plateId);
        const plateQuantity = quantityForPlate(plateId);
        if (plateQuantity > 1) queueData.quantity = plateQuantity;
        applyTopInsertion(queueData, null, plateQuantity);
        await submitQueueData(queueData, plate ? (plate.name || `Plate ${plate.index}`) : undefined);
      }
    } else {
      // Printer-based assignment: loop through plates × printers.
      for (const plate of platesToQueue) {
        const plateId = plate ? plate.index : selectedPlate;
        for (const printerId of selectedPrinters) {
          if (isCancelRequested() || uncertainOutcome || sessionExpired) break;
          const queueData = getQueueData(printerId, plateId);
          const plateQuantity = quantityForPlate(plateId);
          if (plateQuantity > 1) queueData.quantity = plateQuantity;
          applyTopInsertion(queueData, printerId, plateQuantity);
          const printerName = printers?.find((printer) => printer.id === printerId)?.name || `Printer ${printerId}`;
          const plateName = plate ? (plate.name || `Plate ${plate.index}`) : '';
          await submitQueueData(queueData, plateName ? `${printerName} (${plateName})` : printerName);
        }
        if (isCancelRequested() || uncertainOutcome || sessionExpired) break;
      }
    }

    setIsSubmitting(false);
    onSubmissionStateChange?.(false);

    const requestsRemaining = results.success + results.failed < totalCount;
    const wasCancelled = isCancelRequested() && requestsRemaining;
    let result: PrintModalResult;
    if (uncertainOutcome) {
      result = {
        outcome: 'uncertain',
        queueItemIds,
        message: 'Grove could not confirm whether every queue request was accepted. Check the queue before trying again.',
      };
      onResult?.(result);
      if (queueItemIds.length > 0) invalidateQueueState();
      showToast(result.message!, 'error');
      return;
    }
    if (sessionExpired && results.success === 0) {
      result = { outcome: 'session_expired', queueItemIds, message: 'Your Grove session expired. Reconnect your Grove account.' };
    } else if (wasCancelled && results.success === 0) {
      result = { outcome: 'cancelled', queueItemIds };
    } else if (results.success > 0 && (results.failed > 0 || wasCancelled)) {
      result = { outcome: 'partial', queueItemIds };
    } else if (results.success > 0 && results.failed === 0) {
      result = { outcome: 'success', queueItemIds };
    } else if (sessionExpired) {
      result = { outcome: 'failed', queueItemIds, message: 'Your Grove session expired while creating queue items.' };
    } else {
      result = { outcome: 'failed', queueItemIds, message: results.errors[0] ?? 'Grove could not create the requested queue items.' };
    }
    onResult?.(result);

    // Preserve the established modal behavior for ordinary Grove callers.
    if (result.outcome === 'success') {
      if (results.success === 1) {
        showToast(
          assignmentMode === 'model'
            ? `Queued for any ${targetModel}`
            : t('queue.printQueued'),
        );
      } else {
        showToast(t('queue.itemsQueued', { count: results.success }));
      }
      invalidateQueueState();
      onSuccess?.();
      onClose();
    } else if (result.outcome === 'partial') {
      showToast(`${results.success} succeeded, ${results.failed} failed`, 'error');
      invalidateQueueState();
    } else if (result.outcome === 'failed') {
      showToast(`Failed: ${result.message}`, 'error');
    }
  };

  const isPending = isSubmitting || updateQueueMutation.isPending;

  const canSubmit = useMemo(() => {
    if (isPending || awaitingSourceDetails) return false;
    if (initialPlateId != null && (libraryPlatesLoading || libraryPlatesError || invalidInitialPlate)) return false;

    // Need valid printer/model selection
    if (assignmentMode === 'printer' && selectedPrinters.length === 0) return false;
    if (assignmentMode === 'printer' && incompatibleSelectedPrinters.length > 0) return false;
    // Both are about the single-model case. A cross-model job has no one target
    // model, and each candidate is gated against its own by the backend (#671).
    if (!isCrossModel && assignmentMode === 'model' && !targetModel) return false;
    // Cross-model mismatch cannot be queued (#2578)
    if (!isCrossModel && assignmentMode === 'model' && !isGcodeCompatible(slicedForModel, targetModel)) return false;

    // For multi-plate files, need at least one plate selected
    if (isMultiPlate && selectedPlates.size === 0) return false;

    if (scheduleOptions.chamberHeatSoak && (
      !Number.isInteger(scheduleOptions.heatSoakTemperature) || scheduleOptions.heatSoakTemperature < 30 || scheduleOptions.heatSoakTemperature > 60 ||
      !Number.isInteger(scheduleOptions.heatSoakMinutes) || scheduleOptions.heatSoakMinutes < 1 || scheduleOptions.heatSoakMinutes > 120
    )) return false;

    if (scheduleOptions.postponePrint) {
      const scheduledTime = new Date(scheduleOptions.scheduledTime);
      if (!scheduleOptions.scheduledTime || scheduledTime <= new Date()) return false;
    }

    return true;
  }, [
    selectedPrinters.length,
    assignmentMode,
    targetModel,
    slicedForModel,
    isMultiPlate,
    selectedPlates.size,
    isPending,
    awaitingSourceDetails,
    isCrossModel,
    incompatibleSelectedPrinters.length,
    scheduleOptions.postponePrint,
    scheduleOptions.scheduledTime,
    scheduleOptions.chamberHeatSoak,
    scheduleOptions.heatSoakTemperature,
    scheduleOptions.heatSoakMinutes,
    initialPlateId,
    libraryPlatesLoading,
    libraryPlatesError,
    invalidInitialPlate,
  ]);

  // Quantity only applies for single-printer or model-based assignment (not multi-printer)
  const effectiveQuantity = (assignmentMode === 'printer' && selectedPrinters.length > 1) ? 1 : quantity;

  // On a multi-plate file the per-plate steppers own the quantity and the
  // global field is hidden (#342) — the reporter's case is "plate 1 once,
  // plate 2 twice", which one shared number cannot express. Single-plate
  // files, and edit mode, keep the single field exactly as before.
  const usePerPlateQuantities = allowQuantity && isMultiPlate && plates.length > 1;

  /** Runs to queue for one plate. `null` = the single-plate / whole-file case. */
  const quantityForPlate = (plateIndex: number | null): number => {
    if (!usePerPlateQuantities || plateIndex == null) return effectiveQuantity;
    // Multi-printer fan-out already means one copy per printer; multiplying by
    // a per-plate count on top would silently produce plates × printers × n.
    if (assignmentMode === 'printer' && selectedPrinters.length > 1) return 1;
    return Math.max(1, plateQuantities[plateIndex] ?? 1);
  };

  // Clear gcode_injection if the admin removes all snippets while the modal
  // is open — the checkbox itself hides via hasGcodeSnippets in
  // ScheduleOptions, but the boolean would otherwise stay true and ship to
  // the API. The previous gate also reset the flag whenever effectiveQuantity
  // dropped to <= 1, which silently un-ticked the checkbox on every single-
  // print create flow (#1852). The scheduler reads item.gcode_injection per
  // queue item regardless of batch size, so there's no underlying reason for
  // the quantity-1 case to be blocked.
  useEffect(() => {
    if (settings && !settings.gcode_snippets && scheduleOptions.gcodeInjection) {
      setScheduleOptions((opts) => ({ ...opts, gcodeInjection: false }));
    }
  }, [settings, scheduleOptions.gcodeInjection]);

  // Modal title and action button text based on mode
  const getModalConfig = () => {
    if (!isEditing) {
      return {
        title: t('common.print'),
        icon: Printer,
        submitText: t('common.print'),
        submitIcon: Printer,
        loadingText: submitProgress.total > 1
          ? t('queue.addingProgress', { current: submitProgress.current, total: submitProgress.total })
          : t('queue.adding'),
      };
    }
    // edit-queue-item mode
    return {
      title: t('queue.editQueueItem'),
      icon: Pencil,
      submitText: t('common.save'),
      submitIcon: Pencil,
      loadingText: t('common.saving'),
    };
  };

  const modalConfig = getModalConfig();
  const TitleIcon = modalConfig.icon;
  const SubmitIcon = modalConfig.submitIcon;

  // Show filament mapping when:
  // - Single printer selected
  // - For archives: plate is selected (for multi-plate) or not required (single-plate)
  // - For library files: always show (no plate selection)
  const showFilamentMapping = effectivePrinterId && selectedPlates.size <= 1 && (
    isLibraryFile || (isMultiPlate ? selectedPlate !== null : true)
  );

  // Dual-nozzle gate for the Nozzle Offset Calibration toggle (#1682).
  // Mirrors backend `DUAL_NOZZLE_MODELS` so model-based assignment can show
  // the toggle without a specific printer selected. For printer-mode we rely
  // on the canonical `nozzle_count` field auto-detected from MQTT.
  const DUAL_NOZZLE_MODELS = useMemo(
    () => new Set(['H2D', 'H2DPRO', 'H2C', 'X2D']),
    [],
  );
  const showDualNozzleOptions = useMemo(() => {
    if (assignmentMode === 'model') {
      if (!targetModel) return false;
      return DUAL_NOZZLE_MODELS.has(targetModel.toUpperCase().replace(/[\s-]/g, ''));
    }
    if (!printers || selectedPrinters.length === 0) return false;
    return selectedPrinters.some(id => printers.find(p => p.id === id)?.nozzle_count === 2);
  }, [assignmentMode, targetModel, printers, selectedPrinters, DUAL_NOZZLE_MODELS]);

  return (
    <div
      className="fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-4"
      onClick={isSubmitting ? undefined : onClose}
    >
      <Card
        className="w-full max-w-2xl max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <CardContent className="p-0">
          {/* Header */}
          <div className="flex items-center justify-between p-4 border-b border-bambu-dark-tertiary">
            <div className="flex items-center gap-2">
              <TitleIcon className="w-5 h-5 text-bambu-green" />
              <h2 className="text-lg font-semibold text-white">{modalConfig.title}</h2>
            </div>
            <Button variant="ghost" size="sm" onClick={onClose} disabled={isSubmitting}>
              <X className="w-5 h-5" />
            </Button>
          </div>

          <form onSubmit={handleSubmit} className="p-4 space-y-4">
            {/* Archive name */}
            <p className="text-sm text-bambu-gray">
              <span className="block text-bambu-gray mb-1">Print Job</span>
              <span className="text-white font-medium truncate block">{archiveName}</span>
            </p>

            {/* Build-plate badge for the selected (or sole) plate — surfaced
                early so the user knows which plate to mount before scheduling
                (#1281). PlateSelector renders its own per-plate badges for
                multi-plate files; this badge covers the single-plate case and
                the multi-plate case where exactly one plate is selected. */}
            {(() => {
              if (!plates.length) return null;
              const target = selectedPlate != null
                ? plates.find(p => p.index === selectedPlate)
                : plates[0];
              const bed = getBedTypeInfo(target?.bed_type);
              if (!bed) return null;
              return (
                <p className="flex items-center gap-1.5 text-xs text-bambu-gray -mt-2" title={bed.label}>
                  <img src={bed.icon} alt="" className="w-4 h-4 object-contain flex-shrink-0" />
                  <span className="truncate">{bed.label}</span>
                </p>
              );
            })()}

            {/* Plate selection - first so users know filament requirements before selecting printers */}
            <PlateSelector
              plates={plates}
              isMultiPlate={isMultiPlate}
              selectedPlates={selectedPlates}
              onToggle={(plateIndex) => {
                setSelectedPlates(prev => {
                  const next = new Set(prev);
                  if (allowMultiplePlates) {
                    // Multi-select: toggle the plate
                    if (next.has(plateIndex)) {
                      next.delete(plateIndex);
                    } else {
                      next.add(plateIndex);
                    }
                  } else {
                    // Single-select: replace selection
                    next.clear();
                    next.add(plateIndex);
                  }
                  return next;
                });
              }}
              onSelectAll={allowMultiplePlates ? () => setSelectedPlates(new Set(plates.map(p => p.index))) : undefined}
              onDeselectAll={allowMultiplePlates ? () => setSelectedPlates(new Set()) : undefined}
              multiSelect={allowMultiplePlates}
              quantities={usePerPlateQuantities ? plateQuantities : undefined}
              onQuantityChange={usePerPlateQuantities
                ? (plateIndex, value) => setPlateQuantities(prev => ({ ...prev, [plateIndex]: value }))
                : undefined}
            />
            {initialPlateUnavailable && initialPlateId != null && (
              <div role="alert" className="flex items-start gap-2 rounded-lg border border-red-500/50 bg-red-500/10 p-3 text-sm text-red-300">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>Plate {initialPlateId} is not available in this file. Close this form and reconnect from Orca with a valid plate selection.</span>
              </div>
            )}

            {/* Cross-model alternatives (#671) replace the printer picker entirely:
                the user already answered "which printer" by choosing these files,
                and the remaining question is only which they'd rather have. */}
            {isCrossModel && (
              <VariantCandidates
                candidates={candidates}
                onReorder={setCandidates}
                plateByFile={candidatePlates}
                onPlateChange={(fileId, plateId) =>
                  setCandidatePlates((prev) => ({ ...prev, [fileId]: plateId }))
                }
              />
            )}

            {hasEditingVariants && (
              <VariantCandidates
                candidates={editingVariants}
                readOnly
                readOnlyNote={t('printModal.variants.editNote')}
                onReorder={() => {}}
                plateByFile={{}}
                onPlateChange={() => {}}
              />
            )}

            {/* Printer selection with per-printer mapping. Keep it visible for
                printer-originated launches so the initial target can be changed
                or switched to model-based assignment. */}
            {sourceDetailsFailed && (
              <div role="alert" className="flex items-start gap-2 p-3 mb-2 bg-red-500/10 border border-red-500/30 rounded-lg text-sm text-red-300">
                <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0 text-red-400" />
                <p>{t('printModal.sourceDetailsFailed')}</p>
              </div>
            )}

            {!isCrossModel && !hasEditingVariants && !sourceDetailsFailed && (
              <PrinterSelector
                printers={printers || []}
                selectedPrinterIds={selectedPrinters}
                onMultiSelect={setSelectedPrinters}
                isLoading={loadingPrinters || awaitingSourceDetails}
                allowMultiple={allowMultiplePrinters && !initialSelectedPrinterIds?.length}
                showInactive={isEditing}
                disableBusy={false}
                printerMappingResults={multiPrinterMapping.printerResults}
                filamentReqs={effectiveFilamentReqs}
                onAutoConfigurePrinter={multiPrinterMapping.autoConfigurePrinter}
                onUpdatePrinterConfig={multiPrinterMapping.updatePrinterConfig}
                assignmentMode={assignmentMode}
                onAssignmentModeChange={setAssignmentMode}
                targetModel={targetModel}
                onTargetModelChange={setTargetModel}
                targetLocation={targetLocation}
                onTargetLocationChange={setTargetLocation}
                slicedForModel={slicedForModel}
              />
            )}

            {/* Model assignments can be dispatched to any matching printer. Keep
                their profile controls together and out of the way by default. */}
            {assignmentMode === 'model' && (isCrossModel || targetModel) && !hasEditingVariants && (
              <section className="mb-4">
                <button
                  type="button"
                  onClick={() => setIsModelFilamentOptionsExpanded((expanded) => !expanded)}
                  aria-expanded={isModelFilamentOptionsExpanded}
                  aria-controls="model-filament-options"
                  className="flex w-full items-center gap-2 text-sm text-bambu-gray transition-colors hover:text-white"
                >
                  <Palette className="h-4 w-4" />
                  <span>{t('printModal.filamentOverride')}</span>
                  {isModelFilamentOptionsExpanded ? <ChevronUp className="ml-auto h-4 w-4" /> : <ChevronDown className="ml-auto h-4 w-4" />}
                </button>

                {isModelFilamentOptionsExpanded && (
                  <div id="model-filament-options" className="mt-2 space-y-3 rounded-lg bg-bambu-dark p-3">
                    <FilamentOverride
                      filamentReqs={effectiveFilamentReqs}
                      availableFilaments={effectiveAvailableFilaments ?? []}
                      overrides={filamentOverrides}
                      onChange={setFilamentOverrides}
                      slotChecks={slotChecks}
                      onSlotChecksChange={handleSlotChecksChange}
                      currencySymbol={currencySymbol}
                      defaultCostPerKg={defaultCostPerKg}
                      embedded
                      showHeader={false}
                    />
                  </div>
                )}
              </section>
            )}

            {noCompatibleModel && !hasEditingVariants && (
              <div role="alert" className="flex items-start gap-2 p-3 mb-2 bg-red-500/10 border border-red-500/30 rounded-lg text-sm text-red-300">
                <AlertTriangle className="mt-0.5 h-4 w-4 flex-shrink-0 text-red-400" />
                <p>{t('printModal.noCompatiblePrinter', { slicedFor: slicedForModel })}</p>
              </div>
            )}

            {incompatibleSelectedPrinters.length > 0 && (
              <div role="alert" className="p-3 mb-2 bg-red-500/10 border border-red-500/30 rounded-lg flex items-start gap-2">
                <AlertTriangle className="w-4 h-4 text-red-400 flex-shrink-0 mt-0.5" />
                <div className="text-sm text-red-300">
                  {incompatibleSelectedPrinters.map((printer) => (
                    <p key={printer.id}>
                      {t('printers.incompatibleFile', 'This file was sliced for {{slicedFor}}, but this printer is a {{printerModel}}', {
                        slicedFor: slicedForModel,
                        printerModel: printer.model,
                      })}
                    </p>
                  ))}
                </div>
              </div>
            )}

            {/* Warning when archive data couldn't be loaded */}
            {archiveDataMissing && (
              <div className="flex items-start gap-2 p-3 mb-2 bg-orange-500/10 border border-orange-500/30 rounded-lg text-sm">
                <AlertCircle className="w-4 h-4 text-orange-400 mt-0.5 flex-shrink-0" />
                <p className="text-orange-400">
                  Archive data unavailable. The source file may have been deleted. Filament mapping is disabled.
                </p>
              </div>
            )}

            {/* Slot mapping only applies to an explicitly selected printer. Model
                assignments derive their mapping from the chosen printer at dispatch. */}
            {assignmentMode === 'printer' && showFilamentMapping && !archiveDataMissing && selectedPrinters.length === 1 && (
              <FilamentMapping
                printerId={effectivePrinterId!}
                filamentReqs={effectiveFilamentReqs}
                manualMappings={manualMappings}
                onManualMappingChange={handleManualMappingChange}
                defaultExpanded={settings?.per_printer_mapping_expanded ?? false}
                currencySymbol={currencySymbol}
                defaultCostPerKg={defaultCostPerKg}
                slotChecks={slotChecks}
                onSlotChecksChange={handleSlotChecksChange}
                trayBySlot={singlePrinterMatch.trayBySlot}
                eligibleBySlot={singlePrinterMatch.eligibleBySlot}
                matchError={singlePrinterMatch.isError}
              />
            )}

            {/* Several printers have no single mapping panel: the checks are
                per slot and apply to every printer; trays are picked per printer above. */}
            {!!effectiveFilamentReqs?.filaments?.length && !archiveDataMissing &&
              assignmentMode !== 'model' && selectedPrinters.length > 1 && (
                <div className="mb-4 rounded-lg bg-bambu-dark p-3">
                  <FilamentSlotsTable
                    reqs={effectiveFilamentReqs.filaments}
                    slotChecks={slotChecks}
                    onSlotChecksChange={handleSlotChecksChange}
                  />
                </div>
              )}

            {/* Print options — always shown so the layout doesn't jump while the
                target is being changed. */}
            <PrintOptionsPanel
              options={printOptions}
              onChange={setPrintOptions}
              showDualNozzleOptions={showDualNozzleOptions}
            />

            <ScheduleOptionsPanel
              hasChamberHeater={(assignmentMode === 'model' ? [targetModel] : selectedPrinters.map(id => printers?.find(printer => printer.id === id)?.model))
                .every(model => ['H2C', 'H2D', 'H2DPRO', 'H2S', 'X2D', 'O1C', 'O1C2', 'O1D', 'O1E', 'O2D', 'O1S', 'N6'].includes((model || '').replace(/\s/g, '').toUpperCase()))}
              options={scheduleOptions}
              onChange={setScheduleOptions}
              dateFormat={settings?.date_format || 'system'}
              timeFormat={settings?.time_format || 'system'}
              canControlPrinter={hasPermission('printers:control')}
              canInsertAtTop={canInsertAtTop}
              showAutoOff={canAutoOffAfterPrint}
              hasGcodeSnippets={!!settings?.gcode_snippets}
              locations={assignmentMode === 'model' ? targetLocations : []}
              targetLocation={targetLocation}
              onTargetLocationChange={setTargetLocation}
            />

            {/* Quantity — create independent queue items. Hidden for multi-printer
                selection, and for multi-plate files where the per-plate steppers
                in PlateSelector own the number instead (#342). */}
            {allowQuantity && !usePerPlateQuantities
              && (assignmentMode === 'model' || selectedPrinters.length <= 1) && (
              <div className="flex items-center gap-3">
                <label htmlFor="printQuantity" className="text-sm text-bambu-gray whitespace-nowrap">
                  {t('queue.quantity', 'Quantity')}
                </label>
                <input
                  id="printQuantity"
                  type="number"
                  min={1}
                  max={999}
                  value={quantity}
                  onChange={(e) => setQuantity(Math.max(1, Math.min(999, parseInt(e.target.value) || 1)))}
                  className="w-20 px-2 py-1 text-sm bg-bambu-dark border border-bambu-dark-tertiary rounded text-white focus:outline-none focus:ring-1 focus:ring-bambu-green"
                />
                {quantity > 1 && (
                  <span className="text-xs text-bambu-gray">
                    {t('queue.quantityHint', 'Creates {{count}} queue items', { count: quantity })}
                  </span>
                )}
              </div>
            )}

            {/* Error message */}
            {updateQueueMutation.isError && (
              <div className="mb-4 p-3 bg-red-500/20 border border-red-500/50 rounded-lg text-sm text-red-400">
                {(updateQueueMutation.error as Error)?.message || 'Failed to complete operation'}
              </div>
            )}

            {/* Actions */}
            <div className="flex gap-3 pt-2">
              <Button type="button" variant="secondary" onClick={onClose} className="flex-1" disabled={isSubmitting}>
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={!canSubmit}
                className="flex-1"
              >
                {isPending ? (
                  <>
                    <Spinner className="w-4 h-4" />
                    {modalConfig.loadingText}
                  </>
                ) : (
                  <>
                    <SubmitIcon className="w-4 h-4" />
                    {modalConfig.submitText}
                  </>
                )}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {filamentWarningItems && filamentWarningItems.length > 0 && (
        <ConfirmModal
          title={t('printModal.insufficientFilamentTitle')}
          message={filamentWarningMessage}
          confirmText={t('printModal.printAnyway')}
          cancelText={t('common.cancel')}
          variant="warning"
          onConfirm={() => {
            setFilamentWarningItems(null);
            void handleSubmit(undefined, { skipFilamentCheck: true });
          }}
          onCancel={() => setFilamentWarningItems(null)}
        />
      )}
    </div>
  );
}

// Re-export types for convenience
export type { PrintModalMode, PrintModalProps } from './types';
