import { useTranslation } from 'react-i18next';
import { formatDuration } from '../utils/date';
import type { NextFinish } from '../utils/nextFinish';

export function NextAvailable({ nextFinish, muted = false }: { nextFinish: NextFinish; muted?: boolean }) {
  const { t } = useTranslation();
  return (
    <div data-testid="next-available" className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
      <div className="flex items-center gap-2">
        <span className={muted ? 'text-bambu-gray' : 'text-bambu-green font-medium'}>{t('printers.nextAvailable')}:</span>
        <span className="text-white font-medium">{nextFinish.name}</span>
      </div>
      <div className="flex items-center gap-2 w-full sm:w-auto">
        <div className="w-full sm:w-16 bg-bambu-dark-tertiary rounded-full h-1.5">
          <div
            className="bg-bambu-green h-1.5 rounded-full transition-all"
            style={{ width: `${nextFinish.progress}%` }}
          />
        </div>
        <span className="text-white font-medium">{Math.round(nextFinish.progress)}%</span>
        <span className="text-bambu-gray">({formatDuration(nextFinish.remainingMin * 60)})</span>
      </div>
    </div>
  );
}
