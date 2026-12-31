import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '../contexts/AuthContext';
import {
  Square,
  Pause,
  Play,
  BellOff,
  Eraser,
  ListChecks,
  MoreHorizontal,
} from 'lucide-react';
import { SelectionBar, SelectionBarAction, SelectionBarDivider, SelectionBarMenu, type SelectionBarMenuItem } from './selection';
import { filterKnownHMSErrors } from './HMSErrorModal';
import type { Printer, HMSError } from '../api/client';
import { printerBucket } from '../utils/printerStatus';
import { needsPlateClear } from '../utils/plateClear';
import { IDLE_DOT, OFFLINE_DOT } from '../utils/printerStatusDots';

export type BulkAction = 'stop' | 'pause' | 'resume' | 'clearPlate' | 'clearHMS';
export type PrinterState = 'printing' | 'paused' | 'finished' | 'idle' | 'error' | 'offline';

interface PrinterStatus {
  connected: boolean;
  state: string | null;
  hms_errors?: HMSError[];
  awaiting_plate_clear?: boolean;
}

interface BulkPrinterToolbarProps {
  selectedIds: ReadonlySet<number>;
  printers: Printer[];
  onClose: () => void;
  onSelectAll: () => void;
  onSelectByLocation: (location: string) => void;
  onSelectByState: (state: PrinterState) => void;
  /** Whether plate-clear is tracked; decides if a finished printer waits or is idle. */
  requirePlateClear: boolean;
  onAction: (action: BulkAction) => void;
  actionPending: boolean;
}

const STATE_OPTIONS: { key: PrinterState; dot: string }[] = [
  { key: 'printing', dot: 'bg-bambu-green' },
  { key: 'paused', dot: 'bg-orange-500' },
  { key: 'finished', dot: 'bg-blue-400' },
  { key: 'idle', dot: IDLE_DOT },
  { key: 'error', dot: 'bg-status-error' },
  { key: 'offline', dot: OFFLINE_DOT },
];

export function BulkPrinterToolbar({
  selectedIds,
  printers,
  onClose,
  onSelectAll,
  onSelectByLocation,
  onSelectByState,
  requirePlateClear,
  onAction,
  actionPending,
}: BulkPrinterToolbarProps) {
  const { t } = useTranslation();
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();

  // Read cached statuses for selected printers
  const selectedStatuses = Array.from(selectedIds).map(id => ({
    id,
    status: queryClient.getQueryData<PrinterStatus>(['printerStatus', id]),
  }));

  // Smart enablement: check if any selected printer is in the right state
  const anyRunning = selectedStatuses.some(
    ({ status }) => status?.connected && status.state === 'RUNNING',
  );
  const anyPaused = selectedStatuses.some(
    ({ status }) => status?.connected && status.state === 'PAUSE',
  );
  const anyStoppable = anyRunning || anyPaused;
  // Same rule as the Printers page and the kiosk: honours the tracking setting.
  const anyNeedsClearPlate = selectedStatuses.some(({ id, status }) => {
    const printer = printers.find((candidate) => candidate.id === id);
    return !!(printer && status?.connected && needsPlateClear(printer, status, requirePlateClear));
  });
  const anyWithHMS = selectedStatuses.some(({ status }) => {
    if (!status?.connected || !status.hms_errors) return false;
    return filterKnownHMSErrors(status.hms_errors).length > 0;
  });

  const canControl = hasPermission('printers:control');
  const canClearPlate = hasPermission('printers:clear_plate');

  // Unique locations from all printers (not just selected)
  const locations = [...new Set(printers.map(p => p.location).filter((l): l is string => !!l))].sort();

  // Count printers per state for the state dropdown
  const stateCounts: Record<PrinterState, number> = { printing: 0, paused: 0, finished: 0, idle: 0, error: 0, offline: 0 };
  printers.forEach(p => {
    const status = queryClient.getQueryData<PrinterStatus>(['printerStatus', p.id]);
    const bucket = printerBucket(p, status, requirePlateClear);
    if (bucket === 'offline') { stateCounts.offline++; return; }
    const hasKnownHms = status?.hms_errors ? filterKnownHMSErrors(status.hms_errors).length > 0 : false;
    if (hasKnownHms) stateCounts.error++;
    // Same rule as the Printers page summary and the kiosk.
    stateCounts[bucket]++;
  });

  const stateLabels: Record<PrinterState, string> = {
    printing: t('printers.status.printing'),
    paused: t('printers.status.paused', 'Paused'),
    finished: t('printers.status.finished', 'Finished'),
    idle: t('printers.status.idle'),
    error: t('printers.status.problem'),
    offline: t('printers.status.offline'),
  };

  const noControlTitle = !canControl ? t('printers.permission.noControl') : undefined;
  const noneApplicable = t('printers.bulk.noneApplicable');

  const stateItems: SelectionBarMenuItem[] = STATE_OPTIONS.filter(({ key }) => stateCounts[key] > 0).map(({ key, dot }) => ({
    key,
    label: stateLabels[key],
    dotClass: dot,
    count: stateCounts[key],
    onSelect: () => onSelectByState(key),
  }));
  const locationItems: SelectionBarMenuItem[] = locations.map((location) => ({
    key: location,
    label: location,
    onSelect: () => onSelectByLocation(location),
  }));

  return (
    <SelectionBar count={selectedIds.size} onClose={onClose}>
      <SelectionBarMenu
        icon={ListChecks}
        label={t('selection.select')}
        chevron
        sections={[
          { items: [{ key: 'all', label: t('printers.bulk.selectAll'), onSelect: onSelectAll }] },
          { heading: t('printers.bulk.selectByState'), items: stateItems },
          { heading: t('printers.bulk.selectByLocation'), items: locationItems },
        ]}
      />

      <SelectionBarDivider />

      <SelectionBarAction
        icon={Pause}
        label={t('printers.bulk.actions.pause')}
        onClick={() => onAction('pause')}
        disabled={actionPending || !canControl || !anyRunning}
        title={noControlTitle ?? (!anyRunning ? noneApplicable : undefined)}
      />
      <SelectionBarAction
        icon={Play}
        label={t('printers.bulk.actions.resume')}
        onClick={() => onAction('resume')}
        disabled={actionPending || !canControl || !anyPaused}
        title={noControlTitle ?? (!anyPaused ? noneApplicable : undefined)}
      />
      <SelectionBarMenu
        icon={MoreHorizontal}
        label={t('selection.more')}
        sections={[
          {
            items: [
              {
                key: 'clearHMS',
                label: t('printers.bulk.actions.clearHMS'),
                icon: BellOff,
                onSelect: () => onAction('clearHMS'),
                disabled: actionPending || !canControl || !anyWithHMS,
                title: noControlTitle ?? (!anyWithHMS ? noneApplicable : undefined),
              },
              {
                key: 'clearPlate',
                label: t('printers.bulk.actions.clearPlate'),
                icon: Eraser,
                onSelect: () => onAction('clearPlate'),
                disabled: actionPending || !canClearPlate || !anyNeedsClearPlate,
                title: !canClearPlate ? t('printers.permission.noControl') : !anyNeedsClearPlate ? noneApplicable : undefined,
              },
            ],
          },
        ]}
      />

      <SelectionBarDivider />

      <SelectionBarAction
        icon={Square}
        tone="danger"
        label={t('printers.bulk.actions.stop')}
        onClick={() => onAction('stop')}
        disabled={actionPending || !canControl || !anyStoppable}
        title={noControlTitle ?? (!anyStoppable ? noneApplicable : undefined)}
      />
    </SelectionBar>
  );
}
