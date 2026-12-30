import { CirclePause } from 'lucide-react';
import { useTranslation } from 'react-i18next';

// Sits at the end of the tab strip so that holding the queue does not push the
// jobs down (#504). Where there is no room beside the tabs it wraps below them.
export function QueueHoldNotice({ canChange }: { canChange: boolean }) {
  const { t } = useTranslation();
  return (
    <div
      role="status"
      data-testid="queue-hold-notice"
      className="ms-auto my-1 flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-px sm:my-0"
    >
      <CirclePause className="w-4 h-4 flex-shrink-0 text-amber-500" aria-hidden="true" />
      <div className="min-w-0">
        <div className="text-xs font-semibold leading-4 text-white">{t('queue.hold.bannerTitle')}</div>
        <div className="text-[11px] leading-4 text-bambu-gray">
          {t(canChange ? 'queue.hold.bannerHint' : 'queue.hold.bannerHintNoPermission')}
        </div>
      </div>
    </div>
  );
}
