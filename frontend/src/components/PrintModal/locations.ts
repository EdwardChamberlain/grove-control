/** Distinct, sorted locations of the active printers matching a target model. */
export function getTargetLocations(
  printers: Array<{ model?: string | null; location?: string | null; is_active?: boolean }>,
  targetModel?: string | null,
): string[] {
  if (!targetModel) return [];
  const locations = printers
    .filter((p) => p.is_active !== false && p.model === targetModel && p.location)
    .map((p) => p.location)
    .filter((l): l is string => Boolean(l));
  return [...new Set(locations)].sort();
}
