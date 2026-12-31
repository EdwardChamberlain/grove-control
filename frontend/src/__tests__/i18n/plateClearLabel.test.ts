import { describe, it, expect } from 'vitest';

type Locale = { printers: { plateStatus: { markCleared: string; markClearedShort: string } } };

const locales = import.meta.glob<Locale>('../../i18n/locales/*.ts', { eager: true, import: 'default' });

// "Is an action" cannot be derived from the text, so pin the imperative or infinitive chosen for the
// languages whose label once read as a state (#505).
const actions = {
  de: 'Freigeben', es: 'Despejar', fr: 'Dégager', it: 'Libera', 'pt-BR': 'Liberar', tr: 'Temizle',
};

describe('plate-clear button labels', () => {
  it.each(Object.entries(actions))('%s short label is an action', (language, action) => {
    expect(locales[`../../i18n/locales/${language}.ts`].printers.plateStatus.markClearedShort).toBe(action);
  });

  it.each(Object.entries(locales))('%s keeps the short label within the full one (voice control)', (path, locale) => {
    const language = path.split('/').pop()!.replace('.ts', '');
    const { markCleared, markClearedShort } = locale.printers.plateStatus;

    expect(markCleared.toLocaleLowerCase(language)).toContain(markClearedShort.toLocaleLowerCase(language));
  });
});
