/**
 * GraphModeToggle — Connect / Explore mode switch (Feature 115, FR-010).
 *
 * A two-option radio group: native arrow-key behaviour, a single tab stop, and the
 * state is never carried by colour alone (the checked option is also bold + bordered).
 */

import { SegmentedRadio } from "../SegmentedRadio";

export type GraphMode = "connect" | "explore";

interface GraphModeToggleProps {
  mode: GraphMode;
  onChange: (mode: GraphMode) => void;
}

const OPTIONS: { value: GraphMode; label: string }[] = [
  { value: "connect", label: "Connect" },
  { value: "explore", label: "Explore" },
];

export function GraphModeToggle({ mode, onChange }: GraphModeToggleProps) {
  return (
    <SegmentedRadio
      name="graph-mode"
      legend="Graph mode"
      options={OPTIONS}
      value={mode}
      onChange={onChange}
    />
  );
}
