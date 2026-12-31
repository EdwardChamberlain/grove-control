/**
 * The colour lookup and the material comparison live only in the backend
 * (services/filament_label.py and services/filament_matcher.py). The frontend
 * renders the names and the eligible-tray lists the backend sends and keeps no
 * lookup or comparison of its own on tray, job-slot or match paths.
 *
 * This fails if one of the retired helpers is used outside the files listed
 * below, so the old lookups cannot creep back. A file leaves a list when it
 * stops using the helper (the second test keeps the lists tight); a file joins
 * a list only with the owner's agreement.
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const SRC_DIR = path.resolve(__dirname, '../..');

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== '__tests__') out.push(...sourceFiles(full));
    } else if (/\.tsx?$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

/** Source without comments, so a comment that names a helper does not count as using it. */
const stripComments = (text: string) => text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"`])\/\/.*$/gm, '$1');

const FILES = sourceFiles(SRC_DIR).map((file) => ({
  rel: path.relative(SRC_DIR, file).split(path.sep).join('/'),
  text: stripComments(fs.readFileSync(file, 'utf8')),
}));

/** Each retired helper and the only files that may mention it. */
const ALLOWED: Record<string, string[]> = {
  // Names a colour from the runtime catalogue by hex alone. The history filter chips still do (print
  // history is series-blind until its schema change, #459); the inventory spool table uses
  // resolveSpoolColorName below. Never a tray, job slot or match.
  getColorName: ['utils/colors.ts', 'utils/historyFilters.ts'],
  hexToColorName: ['utils/colors.ts'],
  resolveSpoolColorName: ['utils/colors.ts', 'pages/InventoryPage.tsx'],
  // What feeds and re-renders the catalogue's runtime store: for inventory and the history chips only.
  getColorNameMap: ['api/client.ts', 'contexts/ColorCatalogContext.tsx'],
  useColorCatalogVersion: ['hooks/useColorCatalogVersion.ts', 'components/Layout.tsx'],
  ColorCatalogProvider: ['contexts/ColorCatalogContext.tsx', 'App.tsx'],
  // Material comparisons the backend matcher owns: no client file may compare materials or nozzles.
  canonicalFilamentType: [],
  filamentTypesCompatible: [],
  filterFilamentsByNozzle: [],
  // A hex-distance check, defined in amsHelpers and used only by the slicer preset picker to score how
  // close a preset's colour is when ranking presets. It never decides whether a tray matches a job slot:
  // that is the backend matcher's Match Colour rule.
  colorsAreSimilar: ['utils/slicePresetPicker.ts', 'utils/amsHelpers.ts'],
};

const uses = (text: string, name: string) => new RegExp(`\\b${name}\\b`).test(text);

describe('retired client-side filament lookups', () => {
  it('scans the source tree', () => {
    expect(FILES.length).toBeGreaterThan(100);
    expect(FILES.some((f) => f.rel === 'utils/colors.ts')).toBe(true);
  });

  it.each(Object.entries(ALLOWED))('%s is used only in its allowed files', (name, allowed) => {
    const offenders = FILES.filter((f) => uses(f.text, name) && !allowed.includes(f.rel)).map((f) => f.rel);
    expect(offenders, `${name} must not be used here: the backend names colours and compares materials`).toEqual([]);
  });

  it.each(Object.entries(ALLOWED))('%s is still used in every file allowed to use it', (name, allowed) => {
    const stale = allowed.filter((rel) => !FILES.some((f) => f.rel === rel && uses(f.text, name)));
    expect(stale, `${name} no longer appears in these files: remove them from the allow-list`).toEqual([]);
  });

  it('keeps tray, job-slot and match paths off the colour catalogue entirely', () => {
    const paths = FILES.filter(
      (f) =>
        f.rel.startsWith('components/PrintModal/') ||
        f.rel.startsWith('components/printer/') ||
        f.rel === 'hooks/useFilamentMapping.ts' ||
        f.rel === 'hooks/useFilamentMatch.ts' ||
        f.rel === 'hooks/useMultiPrinterFilamentMapping.ts',
    );
    expect(paths.length).toBeGreaterThan(5);
    const offenders = paths
      .filter((f) => /\b(getColorName|hexToColorName|resolveSpoolColorName|ColorCatalog\w*)\b/.test(f.text))
      .map((f) => f.rel);
    expect(offenders).toEqual([]);
  });
});
