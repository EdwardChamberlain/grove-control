import { useEffect, useRef, useState } from 'react';

/**
 * Returns `value` after it has stopped changing for `delayMs`. The first value
 * is returned immediately, and a value that is structurally equal to the
 * current one (compared as JSON) does not restart the timer, so callers can
 * pass freshly built objects every render.
 */
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  const key = JSON.stringify(value);
  const latest = useRef(value);
  latest.current = value;

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(latest.current), delayMs);
    return () => clearTimeout(timer);
  }, [key, delayMs]);

  return debounced;
}
