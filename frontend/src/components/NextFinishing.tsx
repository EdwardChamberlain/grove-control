import { useTranslation } from 'react-i18next';
import { formatDuration } from '../utils/date';
import type { NextFinish } from '../utils/nextFinish';

export function NextFinishing({ nextFinish, muted = false }: { nextFinish: NextFinish; muted?: boolean }) {
  const { t } = useTranslation();
  return (
    <div data-testid="next-finishing" className="flex min-w-0 flex-col gap-1 sm:flex-row sm:items-center sm:gap-2">
      <div className="flex min-w-0 items-center gap-2">
        <span className={`shrink-0 ${muted ? 'text-bambu-gray' : 'text-bambu-green font-medium'}`}>{t('printers.nextFinishing')}:</span>
        <span className="min-w-0 truncate text-white font-medium" title={nextFinish.name}>{nextFinish.name}</span>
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
