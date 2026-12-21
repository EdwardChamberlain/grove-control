import type { FilamentChoice } from './FilamentPicker';

/**
 * What is selected for a slot, or undefined when it is the sliced filament. A stored setting with the
 * sliced type and colour and no series only records the slot's checks.
 */
export function chosenFilament(
  sliced: { type: string; color: string },
  entry: FilamentChoice | undefined,
): FilamentChoice | undefined {
  const isSliced =
    entry?.tray_info_idx == null &&
    entry?.type === sliced.type &&
    entry?.color.toLowerCase() === sliced.color.toLowerCase();
  return isSliced ? undefined : entry;
}

/**
 * Whether the selection has no series for Match Series to check: a loaded filament that reports none
 * ("" from the picker), or such a choice stored earlier, with the check off. A stored setting with no
 * series and the check on still matches on the sliced file's series, so it keeps its check.
 */
export function selectionLacksSeries(
  sliced: { type: string; color: string },
  entry: FilamentChoice | undefined,
): boolean {
  const chosen = chosenFilament(sliced, entry);
  return !!chosen && !chosen.tray_info_idx && (chosen.tray_info_idx === '' || chosen.storedSeriesOff === true);
}
