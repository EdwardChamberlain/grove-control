import type { PrintQueueItem, Printer, CalibrationMode, ColourNameReason } from '../../api/client';
import type { VariantCandidate } from './VariantCandidates';
import type { MatchedTray, SlotChecksValue } from '../../hooks/useFilamentMatch';

export type { CalibrationMode };
export type { VariantCandidate };

/**
 * Mode of operation for the PrintModal.
 * - 'create': Create a print queue item from an archive or library file
 * - 'edit-queue-item': Edit existing queue item (all options + existing values)
 */
export type PrintModalMode = 'create' | 'edit-queue-item';

/**
 * Props for the unified PrintModal component.
 *
 * Either archiveId or libraryFileId must be provided.
 * - archiveId: For reprinting/queueing archives
 * - libraryFileId: For printing library files directly
 */
export interface PrintModalProps {
  /** Modal operation mode */
  mode: PrintModalMode;
  /** Archive ID to print (mutually exclusive with libraryFileId) */
  archiveId?: number;
  /** Library file ID to print (mutually exclusive with archiveId) */
  libraryFileId?: number;
  /** Display name for the print */
  archiveName: string;
  /** Existing queue item (only for edit-queue-item mode) */
  queueItem?: PrintQueueItem;
  /** Pre-select specific printers when opening the modal */
  initialSelectedPrinterIds?: number[];
  /** Pre-select an exact 1-based plate index for hosted integrations. */
  initialPlateId?: number | null;
  /** Handler for closing the modal */
  onClose: () => void;
  /** Handler for successful operation */
  onSuccess?: () => void;
  /** Detailed create result for integrations that need a complete receipt. */
  onResult?: (result: PrintModalResult) => void;
  /** Native cancellation requested while one queue request may be in flight. */
  cancelRequested?: boolean;
  /** Synchronous cancellation signal for hosts coordinating native messages. */
  cancelRequestedRef?: { current: boolean };
  /** Lets an embedding host distinguish an idle form from an active POST. */
  onSubmissionStateChange?: (active: boolean) => void;
  /** Project ID to associate the resulting archive with (only when triggered from project view) */
  projectId?: number;
  /**
   * Cross-model alternatives (#671): the same job sliced for several printers,
   * to be queued as ONE item that runs on whichever frees up first.
   *
   * Supplied by the File Manager when the user multi-selects sliced files, or
   * when the clicked file belongs to a variant group. Two or more entries put
   * the modal in cross-model mode: the printer picker is replaced by the ordered
   * candidate list, and submit posts `variants` instead of a single file.
   * `libraryFileId` must still be the first candidate — the shared filament and
   * plate preview reads from it.
   */
  variantFiles?: VariantCandidate[];
}

export interface PrintModalResult {
  outcome: 'success' | 'partial' | 'uncertain' | 'failed' | 'cancelled' | 'session_expired';
  /** Every queue row confirmed by a valid POST response, including quantity rows. */
  queueItemIds: number[];
  message?: string;
}

/**
 * Print options that can be configured for a print job.
 */
export interface PrintOptions {
  bed_levelling: CalibrationMode;
  flow_cali: CalibrationMode;
  vibration_cali: boolean;
  layer_inspect: boolean;
  timelapse: boolean;
  nozzle_offset_cali: CalibrationMode;
}

/**
 * Default print options values.
 */
export const DEFAULT_PRINT_OPTIONS: PrintOptions = {
  bed_levelling: 'auto',
  flow_cali: 'auto',
  vibration_cali: true,
  layer_inspect: false,
  timelapse: false,
  nozzle_offset_cali: 'auto',
};

/**
 * Queue options for queue items.
 */
export interface ScheduleOptions {
  insertAtTop: boolean;
  postponePrint: boolean;
  scheduledTime: string;
  requireManualStart: boolean;
  requirePreviousSuccess: boolean;
  waitForDryingComplete: boolean;
  chamberHeatSoak: boolean;
  heatSoakTemperature: number;
  heatSoakMinutes: number;
  autoOffAfter: boolean;
  gcodeInjection: boolean;
}

/**
 * Default schedule options values.
 */
export const DEFAULT_SCHEDULE_OPTIONS: ScheduleOptions = {
  insertAtTop: false,
  postponePrint: false,
  scheduledTime: '',
  requireManualStart: false,
  requirePreviousSuccess: false,
  waitForDryingComplete: false,
  chamberHeatSoak: false,
  heatSoakTemperature: 60,
  heatSoakMinutes: 30,
  autoOffAfter: false,
  gcodeInjection: false,
};

/**
 * Plate information from a multi-plate 3MF file.
 */
export interface PlateInfo {
  index: number;
  name: string | null;
  has_thumbnail: boolean;
  thumbnail_url: string | null;
  objects: string[];
  filaments: Array<{
    type: string;
    color: string;
  }>;
  print_time_seconds: number | null;
  filament_used_grams: number | null;
  bed_type?: string | null;  // Build plate type for this plate, e.g. "Textured PEI Plate" (#1281)
}

/**
 * Response from the archive plates API.
 */
export interface PlatesResponse {
  is_multi_plate: boolean;
  plates: PlateInfo[];
}

/**
 * Assignment mode for queue items.
 * - 'printer': Assign to specific printer(s)
 * - 'model': Assign to any printer of a specific model (load balancing)
 */
export type AssignmentMode = 'printer' | 'model';

/**
 * Props for the PrinterSelector component.
 */
export interface PrinterSelectorProps {
  printers: Printer[];
  selectedPrinterIds: number[];
  onMultiSelect: (printerIds: number[]) => void;
  isLoading?: boolean;
  allowMultiple?: boolean;
  /** Show inactive printers (for edit mode where original assignment may be inactive) */
  showInactive?: boolean;
  /** Disable selection of busy printers */
  disableBusy?: boolean;
  /** Current assignment mode */
  assignmentMode?: AssignmentMode;
  /** Handler for assignment mode change */
  onAssignmentModeChange?: (mode: AssignmentMode) => void;
  /** Selected target model (when assignmentMode is 'model') */
  targetModel?: string | null;
  /** Handler for target model change */
  onTargetModelChange?: (model: string | null) => void;
  /** Selected target location (when assignmentMode is 'model') */
  targetLocation?: string | null;
  /** Handler for target location change */
  onTargetLocationChange?: (location: string | null) => void;
  /** Suggested model from sliced file (for pre-selection) */
  slicedForModel?: string | null;
}

/**
 * Props for the PlateSelector component.
 */
export interface PlateSelectorProps {
  plates: PlateInfo[];
  isMultiPlate: boolean;
  selectedPlates: Set<number>;
  onToggle: (plateIndex: number) => void;
  onSelectAll?: () => void;
  onDeselectAll?: () => void;
  /** Whether multi-select (checkboxes) is enabled */
  multiSelect?: boolean;
  /**
   * How many runs of each plate to queue, keyed by plate index (#342). When
   * provided, each selected plate gets its own quantity control and the
   * modal's single global Quantity field is hidden — one number per plate is
   * the whole point, and two controls for the same value would be ambiguous.
   */
  quantities?: Record<number, number>;
  onQuantityChange?: (plateIndex: number, quantity: number) => void;
}

/**
 * Filament requirement data structure.
 */
export interface FilamentReqsData {
  filaments: Array<{
    slot_id: number;
    type: string;
    color: string;
    used_grams: number;
    used_meters: number;
    nozzle_id?: number;
    /** Bambu SKU code from the 3MF (e.g. `GFA01` = Bambu PLA Matte, `P4d64437`
     *  = user custom). */
    tray_info_idx?: string;
    /** Display name "{series name} {colour name}" from the shared label resolver, e.g. "Bambu PLA Matte Ivory White". */
    label?: string;
    /** The series part of the label, e.g. "Bambu PLA Matte". */
    series?: string;
    /** The colour part of the label, e.g. "Ivory White". */
    colour_name?: string | null;
    colour_name_reason?: ColourNameReason | null;
  }>;
}

/**
 * Props for the FilamentMapping component.
 */
export interface FilamentMappingProps {
  printerId: number;
  /** Pre-fetched filament requirements data */
  filamentReqs: FilamentReqsData | undefined;
  manualMappings: Record<number, number>;
  onManualMappingChange: (mappings: Record<number, number>) => void;
  currencySymbol: string;
  defaultCostPerKg: number;
  /** Which checks a slot has on (a manual pick skips both). */
  slotChecks: (slotId: number) => SlotChecksValue;
  onSlotChecksChange: (slotId: number, change: Partial<SlotChecksValue>) => void;
  /** The tray the backend matcher picks for each slot, null when none passes. */
  trayBySlot: Map<number, MatchedTray | null>;
  /** The trays a manual pick may offer for each slot, by the matcher's pin rule: the picker lists exactly these. */
  eligibleBySlot: Map<number, MatchedTray[]>;
  /** The backend preview failed; the panel says matching is unavailable. */
  matchError?: boolean;
}

/**
 * Props for the PrintOptions component.
 */
export interface PrintOptionsProps {
  options: PrintOptions;
  onChange: (options: PrintOptions) => void;
  defaultExpanded?: boolean;
  /** Show the dual-nozzle-only options (nozzle offset calibration). Default false.
   *  Pass true when at least one selected printer is dual-nozzle. */
  showDualNozzleOptions?: boolean;
}

/**
 * Props for the queue options component.
 */
export interface ScheduleOptionsProps {
  hasChamberHeater?: boolean;
  options: ScheduleOptions;
  onChange: (options: ScheduleOptions) => void;
  dateFormat?: 'system' | 'us' | 'eu' | 'iso';
  timeFormat?: 'system' | '12h' | '24h';
  /** Whether the user has permission to control printers (for auto power off) */
  canControlPrinter?: boolean;
  /** Whether the user may insert new jobs ahead of existing queue items. */
  canInsertAtTop?: boolean;
  /** Whether every selected target printer has an enabled main smart plug. */
  showAutoOff?: boolean;
  /** Whether G-code snippets are configured in settings */
  hasGcodeSnippets?: boolean;
  /** Locations a model-based assignment can be limited to. The location
   *  filter is only offered when there is at least one. */
  locations?: string[];
  /** Selected location, or null for any location. */
  targetLocation?: string | null;
  onTargetLocationChange?: (location: string | null) => void;
}
