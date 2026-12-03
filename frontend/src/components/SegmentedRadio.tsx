/**
 * SegmentedRadio — a labelled radio group drawn as segments.
 *
 * Native radios inside labels: arrow keys, a single tab stop and the group's accessible name
 * come from the browser. State is never carried by colour alone in "pills" (checked is also
 * bold and bordered).
 */

import { useId, type ReactNode } from "react";

export interface SegmentedRadioOption<T extends string | number> {
  value: T;
  label: ReactNode;
}

export interface SegmentedRadioProps<T extends string | number> {
  /** Radio group name; defaults to a unique id so two instances never share a group. */
  name?: string;
  legend: string;
  /** Show the legend visually; otherwise it is screen-reader only. */
  legendVisible?: boolean;
  options: readonly SegmentedRadioOption<T>[];
  value: T;
  onChange: (value: T) => void;
  variant?: "pills" | "joined";
  /** Visible, aria-hidden caption repeating the legend (pills only). */
  caption?: string;
  className?: string;
}

const PILL_BASE =
  "cursor-pointer rounded-md border px-3 py-1 text-sm focus-within:ring-2 focus-within:ring-indigo-600";
const PILL_CHECKED = "border-indigo-700 bg-indigo-50 font-semibold text-indigo-900";
const PILL_UNCHECKED = "border-slate-300 text-slate-700";

const JOINED_BASE =
  "px-4 py-2 text-sm font-medium cursor-pointer focus-within:ring-2 focus-within:ring-inset focus-within:ring-indigo-500";
const JOINED_CHECKED = "bg-indigo-600 text-white";
const JOINED_UNCHECKED = "bg-white text-gray-700 hover:bg-gray-50";

export function SegmentedRadio<T extends string | number>({
  name,
  legend,
  legendVisible = false,
  options,
  value,
  onChange,
  variant = "pills",
  caption,
  className = "",
}: SegmentedRadioProps<T>) {
  const generatedName = useId();
  const groupName = name ?? generatedName;
  const joined = variant === "joined";

  const radios = options.map((option) => {
    const checked = option.value === value;
    const base = joined ? JOINED_BASE : PILL_BASE;
    const state = joined
      ? checked
        ? JOINED_CHECKED
        : JOINED_UNCHECKED
      : checked
        ? PILL_CHECKED
        : PILL_UNCHECKED;
    return (
      <label key={option.value} className={`${base} ${state}`}>
        <input
          type="radio"
          name={groupName}
          value={option.value}
          checked={checked}
          onChange={() => onChange(option.value)}
          className="sr-only"
        />
        {option.label}
      </label>
    );
  });

  const legendClass = legendVisible
    ? joined
      ? "text-sm font-medium text-gray-700 mb-1"
      : "text-sm font-medium text-slate-700 mb-1"
    : "sr-only";

  if (joined) {
    return (
      <fieldset className={className || undefined}>
        <legend className={legendClass}>{legend}</legend>
        <div className="inline-flex rounded-lg border border-gray-300 overflow-hidden">
          {radios}
        </div>
      </fieldset>
    );
  }

  return (
    <fieldset
      className={`flex flex-wrap items-center gap-2 ${className}`.trim()}
    >
      <legend className={legendClass}>{legend}</legend>
      {caption && (
        <span aria-hidden="true" className="text-xs text-slate-500">
          {caption}
        </span>
      )}
      {radios}
    </fieldset>
  );
}
