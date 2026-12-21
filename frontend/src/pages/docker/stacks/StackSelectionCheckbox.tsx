import { useEffect, useRef } from "react";
import { Check, Minus } from "lucide-react";

interface StackSelectionCheckboxProps {
  checked: boolean;
  indeterminate?: boolean;
  onCheckedChange: (checked: boolean) => void;
  ariaLabel: string;
  label?: string;
  disabled?: boolean;
}

export function StackSelectionCheckbox({
  checked,
  indeterminate = false,
  onCheckedChange,
  ariaLabel,
  label,
  disabled = false,
}: StackSelectionCheckboxProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (inputRef.current) inputRef.current.indeterminate = indeterminate;
  }, [indeterminate]);

  // 将绝对定位的 sr-only 输入框留在标签内，避免聚焦时滚动整个文档。
  return (
    <label
      className={`group relative inline-flex shrink-0 items-center gap-2 ${
        disabled ? "cursor-not-allowed opacity-40" : "cursor-pointer"
      }`}
    >
      <input
        ref={inputRef}
        type="checkbox"
        className="peer sr-only"
        aria-label={ariaLabel}
        aria-checked={indeterminate ? "mixed" : checked}
        checked={checked}
        disabled={disabled}
        onChange={(event) => onCheckedChange(event.target.checked)}
      />
      <span
        className={`flex h-[18px] w-[18px] items-center justify-center rounded-[5px] border shadow-sm transition-colors peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2 ${
          checked || indeterminate
            ? "border-primary bg-primary text-primary-foreground"
            : "border-input bg-background text-transparent group-hover:border-primary/50"
        }`}
      >
        {indeterminate ? (
          <Minus className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />
        ) : (
          <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />
        )}
      </span>
      {label && <span className="text-xs font-medium">{label}</span>}
    </label>
  );
}
