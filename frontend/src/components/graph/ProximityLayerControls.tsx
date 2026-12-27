/**
 * ProximityLayerControls — the transcript-proximity layer's settings (Feature 123, FR-006 to
 * FR-011, FR-015): window, supporting-video range, the two relationship filters, and a plain
 * sentence saying what the graph is currently showing. Shown only while the layer is on.
 */

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { PROXIMITY_WINDOW_OPTIONS } from "../../api/graph";
import type { ProximityRequest, ProximityWindow } from "../../api/graph";
import { SegmentedRadio } from "../SegmentedRadio";
import type { SegmentedRadioOption } from "../SegmentedRadio";
import { ToggleRow } from "./ToggleRow";

/** How long a run of key steps on a slider may pause before it counts as one change. */
const KEY_COMMIT_DELAY_MS = 250;

const STEP_KEYS: ReadonlySet<string> = new Set([
  "ArrowLeft",
  "ArrowRight",
  "ArrowUp",
  "ArrowDown",
  "PageUp",
  "PageDown",
  "Home",
  "End",
]);

type PresetKey = "one" | "two" | "all";

const PRESETS: readonly { key: PresetKey; label: string; min: number; max: number | null }[] = [
  { key: "one", label: "One video", min: 1, max: 1 },
  { key: "two", label: "1–2 videos", min: 1, max: 2 },
  { key: "all", label: "All", min: 1, max: null },
];

// "" is the no-preset value of a range that matches none; it has no option, so none is selected.
const PRESET_OPTIONS: readonly SegmentedRadioOption<PresetKey | "">[] = PRESETS.map(
  ({ key, label }) => ({ value: key, label }),
);

function presetOf(settings: ProximityRequest): PresetKey | "" {
  return (
    PRESETS.find((p) => p.min === settings.minVideos && p.max === settings.maxVideos)?.key ?? ""
  );
}

export function videosPhrase(min: number, max: number | null): string {
  if (max === null) return min === 1 ? "any number of videos" : `${min} or more videos`;
  if (min === max) return min === 1 ? "1 video" : `${min} videos`;
  return `${min}–${max} videos`;
}

/** FR-009: the settings in one sentence, so the graph's scope is never left to inference. */
export function proximitySentence(settings: ProximityRequest): string {
  const parts = [
    `Pairs mentioned within ${settings.window} s of each other`,
    `in ${videosPhrase(settings.minVideos, settings.maxVideos)}`,
  ];
  if (settings.excludeRelated) parts.push("without a direct imported relationship");
  if (settings.hideReviewed) parts.push("leaving out transcript edges of pairs you've reviewed");
  return `${parts.join(", ")}.`;
}

interface ProximityLayerControlsProps {
  settings: ProximityRequest;
  /** Largest supporting-video count among the explored entities' partners (the summary's value). */
  maxVideoCount: number;
  onChange: (next: ProximityRequest) => void;
}

export function ProximityLayerControls({ settings, maxVideoCount, onChange }: ProximityLayerControlsProps) {
  const id = useId();
  const minId = `${id}-min`;
  const maxId = `${id}-max`;
  // A slider is dragged through many steps; only the browser's own `change` (its release, or a key
  // step) is reported, so one gesture is one change of the page's address and one request.
  const [draft, setDraft] = useState<{ minVideos: number; maxVideos: number | null } | null>(null);
  const { minVideos, maxVideos } = draft ?? settings;

  // The steps run 1..top, then "Any". A range from a stale link can exceed the summary's maximum.
  const top = Math.max(1, maxVideoCount, minVideos, maxVideos ?? 0);
  const anyStep = top + 1;
  const maxStep = maxVideos ?? anyStep;
  const valueText = (step: number) => (step === anyStep ? "Any" : String(step));

  function setMin(step: number) {
    setDraft({ minVideos: step, maxVideos: maxVideos !== null && maxVideos < step ? step : maxVideos });
  }
  function setMax(step: number) {
    const max = step === anyStep ? null : step;
    setDraft({ maxVideos: max, minVideos: max !== null && minVideos > max ? max : minVideos });
  }
  function commit() {
    if (!draft) return;
    setDraft(null);
    if (draft.minVideos !== settings.minVideos || draft.maxVideos !== settings.maxVideos) {
      onChange({ ...settings, ...draft });
    }
  }
  const commitRef = useRef(commit);
  useLayoutEffect(() => {
    commitRef.current = commit;
  });
  const minRef = useRef<HTMLInputElement>(null);
  const maxRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const inputs = [minRef.current, maxRef.current];
    // A held arrow key sends a `change` per repeat; those wait for the key to settle, a pointer
    // release does not.
    let keyDriven = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onKeyDown = (e: KeyboardEvent) => {
      if (STEP_KEYS.has(e.key)) keyDriven = true;
    };
    const onPointerDown = () => {
      keyDriven = false;
    };
    const onChange = () => {
      clearTimeout(timer);
      if (keyDriven) timer = setTimeout(() => commitRef.current(), KEY_COMMIT_DELAY_MS);
      else commitRef.current();
    };
    for (const input of inputs) {
      input?.addEventListener("keydown", onKeyDown);
      input?.addEventListener("pointerdown", onPointerDown);
      input?.addEventListener("change", onChange);
    }
    return () => {
      clearTimeout(timer);
      for (const input of inputs) {
        input?.removeEventListener("keydown", onKeyDown);
        input?.removeEventListener("pointerdown", onPointerDown);
        input?.removeEventListener("change", onChange);
      }
    };
  }, []);

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3" data-testid="proximity-controls">
      <SegmentedRadio
        legend="Graph window: mentioned within"
        legendVisible
        options={PROXIMITY_WINDOW_OPTIONS}
        value={settings.window}
        onChange={(window: ProximityWindow) => {
          setDraft(null);
          onChange({ ...settings, window });
        }}
      />

      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-slate-700">Supporting videos</legend>
        <SegmentedRadio
          legend="Supporting videos preset"
          options={PRESET_OPTIONS}
          value={presetOf({ ...settings, minVideos, maxVideos })}
          onChange={(key) => {
            const preset = PRESETS.find((p) => p.key === key);
            if (!preset) return;
            setDraft(null);
            onChange({ ...settings, minVideos: preset.min, maxVideos: preset.max });
          }}
        />
        <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-1 text-sm text-slate-700">
          <label htmlFor={minId}>Minimum videos</label>
          <input
            ref={minRef}
            id={minId}
            type="range"
            min={1}
            max={top}
            step={1}
            value={minVideos}
            onChange={(e) => setMin(Number(e.target.value))}
          />
          <output htmlFor={minId} aria-live="off" className="w-10 text-right font-medium">
            {minVideos}
          </output>
          <label htmlFor={maxId}>Maximum videos</label>
          <input
            ref={maxRef}
            id={maxId}
            type="range"
            min={1}
            max={anyStep}
            step={1}
            value={maxStep}
            aria-valuetext={valueText(maxStep)}
            onChange={(e) => setMax(Number(e.target.value))}
          />
          <output htmlFor={maxId} aria-live="off" className="w-10 text-right font-medium">
            {valueText(maxStep)}
          </output>
        </div>
      </fieldset>

      <fieldset className="space-y-1">
        <legend className="sr-only">Proximity filters</legend>
        <ToggleRow
          checked={settings.excludeRelated}
          onChange={() => onChange({ ...settings, excludeRelated: !settings.excludeRelated })}
          describedBy={`${id}-related-help`}
          className="text-sm"
        >
          No direct imported relationship
        </ToggleRow>
        <p id={`${id}-related-help`} className="ml-6 text-xs text-slate-600">
          Hides the transcript edge to partners already linked to this entity by a relationship
          imported into this library, in either direction, or by your review as a real
          relationship. A partner that another layer draws stays on the graph. Checked against this
          library&apos;s data, not the outside sources.
        </p>
        <ToggleRow
          checked={settings.hideReviewed}
          onChange={() => onChange({ ...settings, hideReviewed: !settings.hideReviewed })}
          describedBy={`${id}-reviewed-help`}
          className="text-sm"
        >
          Hide transcript edges of pairs I&apos;ve reviewed
        </ToggleRow>
        <p id={`${id}-reviewed-help`} className="ml-6 text-xs text-slate-600">
          Hides the transcript edge of any pair you&apos;ve given a verdict. Edges in other layers,
          such as a reviewed coincidence in the co-occurrence layer, stay.
        </p>
      </fieldset>

      <p className="text-sm text-slate-800" data-testid="proximity-sentence">
        {proximitySentence({ ...settings, minVideos, maxVideos })}
      </p>
      <p className="text-xs text-slate-600">Ordered by number of videos</p>
    </div>
  );
}
