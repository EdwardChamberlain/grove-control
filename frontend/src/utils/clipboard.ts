/**
 * Copy text to the clipboard, with a fallback for non-secure contexts.
 *
 * Grove Control is usually reached over plain HTTP on a LAN / tailnet IP, where
 * `navigator.clipboard` is unavailable — so the hidden-textarea + execCommand
 * fallback is required, not optional. Returns true if the copy succeeded.
 */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to the legacy path.
    }
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  try {
    ta.select();
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    if (ta.parentNode) ta.parentNode.removeChild(ta);
  }
}
