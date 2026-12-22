import { describe, it, expect } from 'vitest';

// The shared test setup replaces window.location with a proxy that ignores `href` writes (jsdom does
// not implement navigation). These pin that everything else on it still works under jsdom 31.
describe('window.location in the test environment', () => {
  it('reads accessors and spreads like a Location', () => {
    window.history.replaceState({}, '', '/queue?x=1#top');
    expect(window.location.pathname).toBe('/queue');
    expect(window.location.search).toBe('?x=1');
    expect({ ...window.location }.hash).toBe('#top');
  });

  it('calls assign, replace, reload and toString without throwing', () => {
    expect(() => window.location.assign('/other')).not.toThrow();
    expect(() => window.location.replace('/other')).not.toThrow();
    expect(() => window.location.reload()).not.toThrow();
    expect(typeof window.location.toString()).toBe('string');
  });

  it('ignores href writes but applies hash writes', () => {
    window.history.replaceState({}, '', '/queue');
    window.location.href = '/elsewhere';
    expect(window.location.pathname).toBe('/queue');
    window.location.hash = '#a';
    expect(window.location.hash).toBe('#a');
  });
});
