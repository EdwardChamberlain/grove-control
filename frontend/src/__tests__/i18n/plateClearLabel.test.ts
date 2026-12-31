import { describe, it, expect } from 'vitest';

type Locale = { printers: { plateStatus: { markCleared: string; markClearedShort: string } } };

const locales = import.meta.glob<Locale>('../../i18n/locales/*.ts', { eager: true, import: 'default' });

describe('plate-clear button labels', () => {
  it.each(Object.entries(locales))('%s keeps the short label within the full one (voice control)', (path, locale) => {
    const language = path.split('/').pop()!.replace('.ts', '');
    const { markCleared, markClearedShort } = locale.printers.plateStatus;

    expect(markCleared.toLocaleLowerCase(language)).toContain(markClearedShort.toLocaleLowerCase(language));
  });
});
