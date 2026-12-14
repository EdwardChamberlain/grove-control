import { Circle, RotateCcw } from 'lucide-react';
import { ReactSelect } from '../ToolbarControls';

export interface FilamentProfileOption {
  value: string;
  label: string;
}

interface FilamentProfileRowProps {
  requiredColor: string;
  requiredLabel: string;
  usedGrams: number;
  value: string;
  options: FilamentProfileOption[];
  emptyLabel: string;
  onChange: (value: string) => void;
  isManual?: boolean;
  disabled?: boolean;
  requiredTitle?: string;
  selectTitle?: string;
  resetLabel?: string;
  onReset?: () => void;
}

/**
 * Shared sliced-profile → selected-profile row used by every PrintModal route.
 * Callers decide which same-family options are valid; this component keeps the
 * interaction consistent across the model-based and multi-printer panels.
 */
export function FilamentProfileRow({
  requiredColor,
  requiredLabel,
  usedGrams,
  value,
  options,
  emptyLabel,
  onChange,
  isManual = false,
  disabled = false,
  requiredTitle,
  selectTitle,
  resetLabel,
  onReset,
}: FilamentProfileRowProps) {
  const selectClasses = isManual ? 'border-blue-400/50 text-blue-400' : 'border-bambu-gray/30 text-bambu-gray';

  return (
    <div
      className="grid items-center gap-2 text-xs"
      style={{ gridTemplateColumns: '16px minmax(70px, 1fr) auto minmax(120px, 2fr) 20px' }}
    >
      <span title={requiredTitle}>
        <Circle className="w-3 h-3" fill={requiredColor} stroke={requiredColor} />
      </span>
      <span className="text-white truncate flex items-center gap-1">
        {requiredLabel} <span className="text-bambu-gray">({usedGrams}g)</span>
      </span>
      <span className="text-bambu-gray">→</span>
      <ReactSelect
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        aria-label={`${requiredLabel} filament profile`}
        className={`min-w-0 px-2 py-1 rounded border text-xs bg-bambu-dark-secondary focus:outline-none focus:ring-1 focus:ring-bambu-green ${selectClasses} ${
          isManual ? 'ring-1 ring-blue-400/50' : ''
        }`}
        title={selectTitle}
      >
        <option value="" className="bg-bambu-dark text-bambu-gray">
          {emptyLabel}
        </option>
        {options.map((option, index) => (
          <option key={`${option.value}-${index}`} value={option.value} className="bg-bambu-dark text-white">
            {option.label}
          </option>
        ))}
      </ReactSelect>
      {onReset && value ? (
        <button
          type="button"
          onClick={onReset}
          className="text-bambu-gray hover:text-white transition-colors"
          title={resetLabel}
        >
          <RotateCcw className="w-3 h-3" />
        </button>
      ) : (
        <span className="w-3" />
      )}
    </div>
  );
}
