/**
 * Status dot styles shared by the Printers page summary, its status group
 * headings and the bulk select-by-state menu.
 *
 * Idle and offline use the same grey, the kiosk's idle tone, so the shape tells
 * them apart: idle is a solid dot and offline is a hollow ring. A ring also
 * reads without relying on colour. The tone follows the theme.
 */
export const IDLE_DOT = 'bg-bambu-gray-dark';
export const OFFLINE_DOT = 'border-2 border-bambu-gray-dark';
