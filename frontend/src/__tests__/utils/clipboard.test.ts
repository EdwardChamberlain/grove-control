/**
 * Tests for the clipboard helper.
 */

import { describe, it, expect, vi, afterEach } from 'vitest';
import { copyTextToClipboard } from '../../utils/clipboard';

describe('copyTextToClipboard', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('uses navigator.clipboard in a secure context', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    vi.stubGlobal('isSecureContext', true);

    const ok = await copyTextToClipboard('hello');

    expect(ok).toBe(true);
    expect(writeText).toHaveBeenCalledWith('hello');
    vi.unstubAllGlobals();
  });

  it('falls back to execCommand when clipboard write rejects', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('blocked'));
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    vi.stubGlobal('isSecureContext', true);
    const execCommand = vi.fn().mockReturnValue(true);
    // jsdom does not implement execCommand — supply it for the fallback path.
    (document as unknown as { execCommand: unknown }).execCommand = execCommand;

    const ok = await copyTextToClipboard('lan-fallback');

    expect(ok).toBe(true);
    expect(execCommand).toHaveBeenCalledWith('copy');
    vi.unstubAllGlobals();
  });
});
