import { render, screen } from '@testing-library/react';
import type { TFunction } from 'i18next';
import { describe, expect, it } from 'vitest';
import { QueueJobLine, type QueueJobLineItem } from '../../../components/queue/QueueJobLine';
import i18n from '../../../i18n';

const stagedAndWaiting = {
  status: 'pending',
  printer_id: 1,
  manual_start: true,
  waiting_reason: 'Printer busy',
} as QueueJobLineItem;

function renderLine(size: 'queue' | 'kiosk') {
  render(<QueueJobLine item={stagedAndWaiting} displayName="Job" size={size} t={i18n.t as TFunction} />);
  return screen.getByText('Staged', { selector: '[title="Staged"] > span' });
}

describe('QueueJobLine staged tag', () => {
  // The kiosk has no button competing for the strip, so it shows the word at every width.
  it('shows the word on the kiosk', () => {
    expect(renderLine('kiosk')).not.toHaveClass('sr-only');
  });

  it('leaves the hand icon alone on a phone-sized queue card', () => {
    expect(renderLine('queue')).toHaveClass('sr-only', 'sm:not-sr-only');
  });
});
