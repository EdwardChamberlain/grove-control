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
