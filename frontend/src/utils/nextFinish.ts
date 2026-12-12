export interface NextFinish {
  name: string;
  remainingMin: number;
  progress: number;
}

interface RunningStatus {
  state: string | null;
  remaining_time: number | null;
  progress: number | null;
}

/**
 * The printer that will finish its print soonest, or null when none is
 * running with a known remaining time. Shared by the Printers and Queue pages
 * so both show the same "Next available" answer.
 */
export function pickNextFinish(
  entries: Array<{ name: string; status: RunningStatus | undefined }>,
): NextFinish | null {
  let best: NextFinish | null = null;
  for (const { name, status } of entries) {
    if (!status || status.state !== 'RUNNING') continue;
    if (status.remaining_time == null || status.remaining_time <= 0) continue;
    if (best === null || status.remaining_time < best.remainingMin) {
      best = { name, remainingMin: status.remaining_time, progress: status.progress || 0 };
    }
  }
  return best;
}
