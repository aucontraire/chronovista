/**
 * Tests for the segment-state control in TranscriptPanel (Feature 126, US1).
 *
 * Covers FR-006 (initial position), FR-008 (search exclusivity), FR-009 (video),
 * FR-010 (keyboard), FR-011 (announcements), FR-013 (unavailable) and FR-016
 * (the control), with `useEditedSegments` stubbed. TranscriptSegments is mocked
 * to render rows with `data-segment-id` and to expose the props the panel gives it.
 *
 * Only "Corrected" is offered in this phase.
 */

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Mock } from "vitest";

import type { EditedEntry, UseEditedSegmentsResult } from "../../../hooks/useEditedSegments";
import type { TranscriptLanguage, TranscriptSegment } from "../../../types/transcript";
import type { TranscriptSegmentsProps } from "../TranscriptSegments";

vi.mock("../../../hooks/useTranscriptLanguages", () => ({
  useTranscriptLanguages: vi.fn(),
}));
vi.mock("../../../hooks/useEditedSegments", () => ({
  useEditedSegments: vi.fn(),
}));
vi.mock("../../../hooks/usePrefersReducedMotion", () => ({
  usePrefersReducedMotion: vi.fn(() => false),
}));

/** Ten segments, ids 1 to 10, ten seconds apart. */
const SEGMENTS: TranscriptSegment[] = Array.from({ length: 10 }, (_, i) => ({
  id: i + 1,
  text: `Placeholder text ${i + 1}`,
  start_time: i * 10,
  end_time: i * 10 + 10,
  duration: 10,
  has_correction: false,
  corrected_at: null,
  correction_count: 0,
}));

/** The props the panel gave the (mocked) TranscriptSegments on its last render. */
const segmentsProps: { current: TranscriptSegmentsProps | null } = { current: null };

vi.mock("../TranscriptSegments", () => ({
  TranscriptSegments: (props: TranscriptSegmentsProps) => {
    segmentsProps.current = props;
    const onSegmentsChange = props.searchProps?.onSegmentsChange;
    React.useEffect(() => {
      onSegmentsChange?.(SEGMENTS);
    }, [onSegmentsChange]);
    return (
      <div role="region" aria-label="Transcript segments">
        {SEGMENTS.map((s) => (
          <div key={s.id} data-segment-id={s.id}>
            {s.text}
          </div>
        ))}
      </div>
    );
  },
}));
vi.mock("../TranscriptFullText", () => ({
  TranscriptFullText: () => <div data-testid="transcript-fulltext" />,
}));
vi.mock("../LanguageSelector", () => ({
  LanguageSelector: ({ onLanguageChange }: { onLanguageChange: (code: string) => void }) => (
    <div>
      <button onClick={() => onLanguageChange("en")}>EN</button>
      <button onClick={() => onLanguageChange("es")}>ES</button>
    </div>
  ),
}));
vi.mock("../ViewModeToggle", () => ({
  ViewModeToggle: ({ onModeChange }: { onModeChange: (m: string) => void }) => (
    <div>
      <button onClick={() => onModeChange("segments")}>Segments view</button>
      <button onClick={() => onModeChange("fulltext")}>Full text view</button>
    </div>
  ),
}));

import { useEditedSegments } from "../../../hooks/useEditedSegments";
import { usePrefersReducedMotion } from "../../../hooks/usePrefersReducedMotion";
import { useTranscriptLanguages } from "../../../hooks/useTranscriptLanguages";
import { TranscriptPanel } from "../TranscriptPanel";

const mockUseEditedSegments = useEditedSegments as Mock;
const mockUseTranscriptLanguages = useTranscriptLanguages as Mock;
const mockReducedMotion = usePrefersReducedMotion as Mock;

const LANGUAGES: TranscriptLanguage[] = ["en", "es"].map((code) => ({
  language_code: code,
  language_name: code === "en" ? "English" : "Spanish",
  transcript_type: "manual",
  is_translatable: true,
  downloaded_at: "2024-01-01T00:00:00Z",
}));

function entry(id: number, state: EditedEntry["state"] = "corrected"): EditedEntry {
  return { id, start_time: (id - 1) * 10, state };
}

const refetch = vi.fn();

function edited(
  correctedIds: number[],
  status: UseEditedSegmentsResult["status"] = "ready"
): UseEditedSegmentsResult {
  const corrected = correctedIds.map((id) => entry(id));
  return {
    status,
    corrected: corrected.length,
    reverted: 0,
    edited: corrected.length,
    lists: { corrected, reverted: [], edited: corrected },
    refetch,
  };
}

/** Both states present; each list, and the edited list, in start_time order (Feature 126, US2). */
function editedMixed(correctedIds: number[], revertedIds: number[]): UseEditedSegmentsResult {
  const corrected = correctedIds.map((id) => entry(id));
  const reverted = revertedIds.map((id) => entry(id, "reverted"));
  const all = [...corrected, ...reverted].sort((a, b) => a.start_time - b.start_time);
  return {
    status: "ready",
    corrected: corrected.length,
    reverted: reverted.length,
    edited: all.length,
    lists: { corrected, reverted, edited: all },
    refetch,
  };
}

/** Corrected segments 2, 5 and 8 (start times 10, 40, 70). */
const THREE = [2, 5, 8];

/** Rows are 50 px tall in a 100 px high list; `scrollOffset` is how far it is scrolled. */
let scrollOffset = 0;
/** The inner list's box, and the panel's own scroller box (top, bottom). */
let listBox = { top: 0, bottom: 100 };
let outerBox = { top: 0, bottom: 100 };

function stubGeometry(): void {
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (
    this: Element
  ) {
    const rect = (top: number, height: number) =>
      ({ top, bottom: top + height, height, left: 0, right: 0, width: 0, x: 0, y: top, toJSON: () => ({}) }) as DOMRect;
    if (this.getAttribute("aria-label") === "Transcript segments") {
      return rect(listBox.top, listBox.bottom - listBox.top);
    }
    if (this.getAttribute("aria-label") === "Transcript content") {
      return rect(outerBox.top, outerBox.bottom - outerBox.top);
    }
    const id = (this as HTMLElement).dataset["segmentId"];
    if (id !== undefined) return rect((Number(id) - 1) * 50 - scrollOffset, 50);
    return rect(0, 0);
  });
}

type PanelProps = Partial<React.ComponentProps<typeof TranscriptPanel>>;

function Panel(props: PanelProps) {
  return <TranscriptPanel videoId="video-0001" initialLanguage="en" {...props} />;
}

function renderPanel(props: PanelProps = {}) {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const utils = render(<Panel {...props} />);
  return { user, ...utils, rerenderPanel: (next: PanelProps = props) => utils.rerender(<Panel {...next} />) };
}

const group = () => screen.getByRole("group", { name: "Show segments by edit state" });
const stateButton = () => screen.getByRole("button", { name: /^Corrected \(\d+\) segments$/ });
const counter = () => within(group()).queryByText(/^\d+ of \d+$/);
const stepTargetId = () => segmentsProps.current?.stepTarget?.segmentId ?? null;
const announcement = () => screen.getByTestId("step-announcement").textContent;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.clearAllMocks();
  scrollOffset = 0;
  listBox = { top: 0, bottom: 100 };
  outerBox = { top: 0, bottom: 100 };
  segmentsProps.current = null;
  mockUseTranscriptLanguages.mockReturnValue({ data: LANGUAGES, isLoading: false, isError: false, error: null });
  mockUseEditedSegments.mockReturnValue(edited(THREE));
  mockReducedMotion.mockReturnValue(false);
  stubGeometry();
});

afterEach(() => {
  // Pending timers set state (announcements); flush them inside act
  act(() => {
    vi.runOnlyPendingTimers();
  });
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("TranscriptPanel segment-state control: presence (FR-003, FR-013, FR-016)", () => {
  it("is hidden while the edited list is loading", () => {
    mockUseEditedSegments.mockReturnValue(edited([], "loading"));
    renderPanel();
    expect(screen.queryByRole("group", { name: "Show segments by edit state" })).toBeNull();
    expect(screen.queryByText(/unavailable/i)).toBeNull();
  });

  it("is hidden for a transcript with no history, so the toolbar is unchanged", () => {
    mockUseEditedSegments.mockReturnValue(edited([]));
    renderPanel();
    expect(screen.queryByRole("group", { name: "Show segments by edit state" })).toBeNull();
    expect(screen.queryByText(/Corrected \(/)).toBeNull();
  });

  it("shows 'Corrected (3)' without any scrolling, unpressed", () => {
    renderPanel();
    expect(screen.getByText("Corrected (3)")).toBeInTheDocument();
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
    expect(counter()).toBeNull();
    expect(screen.queryByRole("button", { name: /next corrected segment/i })).toBeNull();
  });

  it("says counts are unavailable and offers Retry, never a 0", () => {
    mockUseEditedSegments.mockReturnValue(edited([], "unavailable"));
    renderPanel();
    expect(screen.getAllByText("Edit counts unavailable").length).toBeGreaterThan(0);
    expect(screen.queryByText(/\(0\)/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});

describe("TranscriptPanel segment-state control: initial position (FR-006)", () => {
  it("starts at the first match at or after the first half-visible row", () => {
    // Scrolled 150 px: row 4 (top 0) is the first row at least half visible
    scrollOffset = 150;
    renderPanel();
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(5);
    expect(counter()).toHaveTextContent("2 of 3");
  });

  it("does not count a row that is less than half visible", () => {
    // Scrolled 130 px: row 3 shows 20 of 50 px, so row 4 is the first half-visible row
    scrollOffset = 130;
    renderPanel();
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(5);
  });

  it("wraps to the first match when none is at or after the position", () => {
    scrollOffset = 400; // row 9 (start 80) is the first half-visible row; last match starts at 70
    renderPanel();
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(2);
    expect(counter()).toHaveTextContent("1 of 3");
  });

  it("counts only the part of a row that both the list and the panel's scroller show", () => {
    // The list is tall, but the panel's scroller shows only 150 to 250: row 4 (150 to 200) is first
    listBox = { top: 0, bottom: 500 };
    outerBox = { top: 150, bottom: 250 };
    renderPanel();
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(5);
  });

  it("uses the playing segment when Following and the video is playing", () => {
    scrollOffset = 0; // geometry would say segment 1
    renderPanel({ followPlayback: true, isPlayingOrBuffering: () => true, activeSegmentId: 6, seekTo: vi.fn(), toggleFollowPlayback: vi.fn() });
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(8); // first match at or after segment 6 (start 50)
  });

  it.each([
    ["Following is off", { followPlayback: false, isPlayingOrBuffering: () => true }],
    ["the video is not playing or buffering", { followPlayback: true, isPlayingOrBuffering: () => false }],
  ])("falls back to the visible rows when %s", (_name, extra) => {
    scrollOffset = 0;
    renderPanel({ ...extra, activeSegmentId: 9, seekTo: vi.fn(), toggleFollowPlayback: vi.fn() });
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(2); // first row on screen is segment 1 (start 0)
  });
});

describe("TranscriptPanel segment-state control: stepping", () => {
  it("steps next and previous in transcript order and wraps at both ends", () => {
    scrollOffset = 0;
    renderPanel();
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(2);

    const next = screen.getByRole("button", { name: "Next corrected segment" });
    const prev = screen.getByRole("button", { name: "Previous corrected segment" });
    fireEvent.click(next);
    expect(stepTargetId()).toBe(5);
    expect(counter()).toHaveTextContent("2 of 3");
    fireEvent.click(next);
    expect(stepTargetId()).toBe(8);
    fireEvent.click(next);
    expect(stepTargetId()).toBe(2);
    expect(counter()).toHaveTextContent("1 of 3");
    fireEvent.click(prev);
    expect(stepTargetId()).toBe(8);
    expect(counter()).toHaveTextContent("3 of 3");
  });

  it("gives every step a new seq so a repeated target is re-armed", () => {
    renderPanel();
    fireEvent.click(stateButton());
    const first = segmentsProps.current?.stepTarget?.seq;
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(segmentsProps.current?.stepTarget?.seq).toBeGreaterThan(first ?? 0);
  });

  it("clears when the pressed button is pressed again, leaving the control", () => {
    renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(stateButton());
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
    expect(counter()).toBeNull();
    expect(segmentsProps.current?.stepTarget ?? null).toBeNull();
  });

  it("moves to the next match when the current one is reverted away, and renumbers", () => {
    const { rerenderPanel } = renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(stepTargetId()).toBe(5);

    mockUseEditedSegments.mockReturnValue(edited([2, 8]));
    rerenderPanel();
    expect(stepTargetId()).toBe(8);
    expect(counter()).toHaveTextContent("2 of 2");
  });

  it("keeps the same segment and renumbers when an earlier one becomes corrected", () => {
    const { rerenderPanel } = renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(counter()).toHaveTextContent("2 of 3");

    mockUseEditedSegments.mockReturnValue(edited([1, 2, 5, 8]));
    rerenderPanel();
    expect(stepTargetId()).toBe(5);
    expect(counter()).toHaveTextContent("3 of 4");
  });

  it("clears and announces when the chosen state empties", () => {
    const { rerenderPanel } = renderPanel();
    fireEvent.click(stateButton());
    mockUseEditedSegments.mockReturnValue(edited([]));
    rerenderPanel();
    expect(announcement()).toBe("No corrected segments left");
    expect(segmentsProps.current?.stepTarget ?? null).toBeNull();
  });

  it("moves on in the direction of the step that missed (Previous goes to the one before)", () => {
    renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous corrected segment" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous corrected segment" })); // wraps to 8
    expect(stepTargetId()).toBe(8);
    act(() => segmentsProps.current?.onStepMiss?.(8));
    expect(stepTargetId()).toBe(5);
  });

  it("announces a failed seek, clears nothing else, and keeps Next and Previous working", () => {
    renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    act(() => segmentsProps.current?.onStepSeekFailed?.(5));
    // the pending debounced "k of N" must not overwrite the failure message
    act(() => {
      vi.advanceTimersByTime(700);
    });
    expect(announcement()).toBe("Couldn't reach that segment. Try again.");
    expect(counter()).toHaveTextContent("2 of 3");
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(stepTargetId()).toBe(8);
  });

  it("refetches and moves on when a target is missing from the transcript", () => {
    renderPanel();
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(2);
    act(() => segmentsProps.current?.onStepMiss?.(2));
    expect(refetch).toHaveBeenCalledTimes(1);
    expect(stepTargetId()).toBe(5);
  });

  it("does not loop forever when every target is missing", () => {
    renderPanel();
    fireEvent.click(stateButton());
    for (const id of [2, 5, 8, 2, 5, 8]) {
      act(() => segmentsProps.current?.onStepMiss?.(id));
    }
    expect(refetch).toHaveBeenCalledTimes(6);
    // Stopped after one pass around the list of three
    expect(stepTargetId()).toBe(8);
  });
});

describe("TranscriptPanel segment-state control: keyboard (FR-010)", () => {
  it("is reached by Tab after the search field", async () => {
    const { user } = renderPanel();
    screen.getByRole("searchbox", { name: "Search transcript" }).focus();
    await user.tab();
    expect(stateButton()).toHaveFocus();
  });

  it("Enter on an unpressed state button chooses it; Enter on the pressed one steps next", async () => {
    const { user } = renderPanel();
    stateButton().focus();
    await user.keyboard("{Enter}");
    expect(stateButton()).toHaveAttribute("aria-pressed", "true");
    expect(stepTargetId()).toBe(2);
    await user.keyboard("{Enter}");
    expect(stateButton()).toHaveAttribute("aria-pressed", "true");
    expect(stepTargetId()).toBe(5);
    await user.keyboard("{Shift>}{Enter}{/Shift}");
    expect(stepTargetId()).toBe(2);
  });

  it("Space toggles the state button", async () => {
    const { user } = renderPanel();
    stateButton().focus();
    await user.keyboard(" ");
    expect(stateButton()).toHaveAttribute("aria-pressed", "true");
    await user.keyboard(" ");
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
  });

  it("Enter on the previous and next buttons keeps those buttons' own meaning", async () => {
    const { user } = renderPanel();
    fireEvent.click(stateButton());
    screen.getByRole("button", { name: "Next corrected segment" }).focus();
    await user.keyboard("{Enter}");
    expect(stepTargetId()).toBe(5);
    screen.getByRole("button", { name: "Previous corrected segment" }).focus();
    await user.keyboard("{Enter}");
    expect(stepTargetId()).toBe(2);
  });

  it("Shift+Enter steps previous anywhere in the control, including on the Next button", async () => {
    const { user } = renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(stepTargetId()).toBe(5);
    screen.getByRole("button", { name: "Next corrected segment" }).focus();
    await user.keyboard("{Shift>}{Enter}{/Shift}");
    expect(stepTargetId()).toBe(2);
  });

  it("ignores key repeats for Enter and Shift+Enter", () => {
    renderPanel();
    fireEvent.click(stateButton());
    stateButton().focus();
    fireEvent.keyDown(stateButton(), { key: "Enter", repeat: true });
    expect(stepTargetId()).toBe(2);
    fireEvent.keyDown(stateButton(), { key: "Enter", shiftKey: true, repeat: true });
    expect(stepTargetId()).toBe(2);
    fireEvent.keyDown(stateButton(), { key: "Enter" });
    expect(stepTargetId()).toBe(5);
  });

  it("Escape clears only from inside the control, and returns focus to the state button", async () => {
    const { user } = renderPanel();
    fireEvent.click(stateButton());

    screen.getByRole("searchbox", { name: "Search transcript" }).focus();
    await user.keyboard("{Escape}");
    expect(stateButton()).toHaveAttribute("aria-pressed", "true");

    screen.getByRole("button", { name: "Next corrected segment" }).focus();
    await user.keyboard("{Escape}");
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
    expect(stateButton()).toHaveFocus();
  });
});

describe("TranscriptPanel segment-state control: search, language and view (FR-008)", () => {
  it("choosing a state clears the search", async () => {
    const { user } = renderPanel();
    const search = screen.getByRole("searchbox", { name: "Search transcript" });
    await user.type(search, "placeholder");
    expect(search).toHaveValue("placeholder");
    fireEvent.click(stateButton());
    expect(search).toHaveValue("");
  });

  it("typing a search clears the state", async () => {
    const { user } = renderPanel();
    fireEvent.click(stateButton());
    await user.type(screen.getByRole("searchbox", { name: "Search transcript" }), "p");
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
    expect(segmentsProps.current?.stepTarget ?? null).toBeNull();
  });

  it("switching language clears the state", () => {
    renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "ES" }));
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
    expect(segmentsProps.current?.stepTarget ?? null).toBeNull();
  });

  it("asks for the selected language's edited list", () => {
    renderPanel();
    expect(mockUseEditedSegments).toHaveBeenCalledWith("video-0001", "en");
    fireEvent.click(screen.getByRole("button", { name: "ES" }));
    expect(mockUseEditedSegments).toHaveBeenLastCalledWith("video-0001", "es");
  });

  it("hides the control in the full-text view and clears the state", () => {
    renderPanel();
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Full text view" }));
    expect(screen.queryByRole("group", { name: "Show segments by edit state" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Segments view" }));
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
  });
});

describe("TranscriptPanel segment-state control: disabled while editing (CHK013)", () => {
  it("ignores presses while a segment is open for editing, and works again after", () => {
    renderPanel();
    fireEvent.click(stateButton());
    act(() => segmentsProps.current?.onEditBusyChange?.(true));

    const next = screen.getByRole("button", { name: "Next corrected segment" });
    expect(next).toHaveAttribute("aria-disabled", "true");
    expect(stateButton()).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(next);
    expect(stepTargetId()).toBe(2);
    fireEvent.click(stateButton());
    expect(stateButton()).toHaveAttribute("aria-pressed", "true");

    act(() => segmentsProps.current?.onEditBusyChange?.(false));
    expect(next).not.toHaveAttribute("aria-disabled");
    fireEvent.click(next);
    expect(stepTargetId()).toBe(5);
  });

  it("does not choose a state while busy", () => {
    renderPanel();
    act(() => segmentsProps.current?.onEditBusyChange?.(true));
    fireEvent.click(stateButton());
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
  });
});

describe("TranscriptPanel segment-state control: the video (FR-009)", () => {
  const seekWithoutPlay = vi.fn();
  const canSeekWithoutStarting = vi.fn();
  const player = {
    seekTo: vi.fn(),
    toggleFollowPlayback: vi.fn(),
    seekWithoutPlay,
    canSeekWithoutStarting,
  };

  it("seeks without playing to each step's start when Following and the player allows it", () => {
    canSeekWithoutStarting.mockReturnValue(true);
    renderPanel({ ...player, followPlayback: true });
    fireEvent.click(stateButton());
    expect(seekWithoutPlay).toHaveBeenLastCalledWith(10);
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(seekWithoutPlay).toHaveBeenLastCalledWith(40);
    expect(player.seekTo).not.toHaveBeenCalled();
  });

  it("does not seek when the player cannot seek without starting (not started, cued, ended)", () => {
    canSeekWithoutStarting.mockReturnValue(false);
    renderPanel({ ...player, followPlayback: true });
    fireEvent.click(stateButton());
    fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
    expect(seekWithoutPlay).not.toHaveBeenCalled();
    expect(stepTargetId()).toBe(5); // still scrolls and highlights
  });

  it("does not seek when Following is off", () => {
    canSeekWithoutStarting.mockReturnValue(true);
    renderPanel({ ...player, followPlayback: false });
    fireEvent.click(stateButton());
    expect(seekWithoutPlay).not.toHaveBeenCalled();
  });

  it("only scrolls and highlights with no player", () => {
    renderPanel({});
    fireEvent.click(stateButton());
    expect(stepTargetId()).toBe(2);
  });

  it("after a burst of steps the video is at the highlighted segment", () => {
    canSeekWithoutStarting.mockReturnValue(true);
    renderPanel({ ...player, followPlayback: true });
    fireEvent.click(stateButton());
    const next = screen.getByRole("button", { name: "Next corrected segment" });
    for (let i = 0; i < 5; i++) fireEvent.click(next);
    const highlighted = SEGMENTS.find((s) => s.id === stepTargetId());
    expect(seekWithoutPlay).toHaveBeenLastCalledWith(highlighted?.start_time);
  });

  it("does not move the video when the position moves because the list changed", () => {
    canSeekWithoutStarting.mockReturnValue(true);
    const { rerenderPanel } = renderPanel({ ...player, followPlayback: true });
    fireEvent.click(stateButton());
    seekWithoutPlay.mockClear();
    mockUseEditedSegments.mockReturnValue(edited([5, 8]));
    rerenderPanel();
    expect(stepTargetId()).toBe(5);
    expect(seekWithoutPlay).not.toHaveBeenCalled();
  });
});

describe("TranscriptPanel segment-state control: accessibility (FR-011, FR-016)", () => {
  it("gives the state button its count in its name and pressed state", () => {
    renderPanel();
    expect(stateButton()).toHaveAccessibleName("Corrected (3) segments");
    expect(stateButton()).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(stateButton());
    expect(stateButton()).toHaveAttribute("aria-pressed", "true");
  });

  it("describes the group, the shortcuts and the busy state", () => {
    renderPanel();
    fireEvent.click(stateButton());
    expect(group()).toHaveAccessibleDescription(/Press Enter again.*Shift\+Enter.*Escape clears/);
    expect(screen.getByRole("button", { name: "Next corrected segment" })).toHaveAttribute("aria-keyshortcuts", "Enter");
    expect(screen.getByRole("button", { name: "Previous corrected segment" })).toHaveAttribute("aria-keyshortcuts", "Shift+Enter");

    act(() => segmentsProps.current?.onEditBusyChange?.(true));
    expect(stateButton()).toHaveAccessibleDescription("Unavailable while editing a segment");
    expect(screen.getByRole("button", { name: "Next corrected segment" })).toHaveAccessibleDescription(
      "Unavailable while editing a segment"
    );
  });

  it("does not use aria-live on the counter, and shows pressed with more than colour", () => {
    renderPanel();
    fireEvent.click(stateButton());
    expect(counter()).not.toHaveAttribute("aria-live");
    expect(stateButton().querySelector("svg")).not.toBeNull();
  });

  it("announces 'Edit counts unavailable' through the status region", () => {
    mockUseEditedSegments.mockReturnValue(edited([], "unavailable"));
    renderPanel();
    expect(announcement()).toBe("Edit counts unavailable");
  });

  it("makes every button at least 44 by 44 px", () => {
    renderPanel();
    fireEvent.click(stateButton());
    for (const button of within(group()).getAllByRole("button")) {
      expect(button.className).toContain("min-h-[44px]");
      expect(button.className).toContain("min-w-[44px]");
    }
  });

  it("announces the counts once when the control appears, not on later renders", () => {
    const { rerenderPanel } = renderPanel();
    expect(announcement()).toBe("Corrected 3");
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Corrected 3");
    rerenderPanel();
    fireEvent.click(stateButton());
    expect(announcement()).toBe("Corrected 3"); // choosing is announced after the debounce, not now
  });

  it("announces one polite step after the 500 ms debounce, as 'Corrected segment k of N'", () => {
    renderPanel();
    expect(screen.getByTestId("step-announcement")).toHaveAttribute("aria-live", "polite");
    fireEvent.click(stateButton());
    act(() => {
      vi.advanceTimersByTime(499);
    });
    expect(announcement()).toBe("Corrected 3");
    act(() => {
      vi.advanceTimersByTime(2);
    });
    expect(announcement()).toBe("Corrected segment 1 of 3");

    // A burst announces only where it ended
    const next = screen.getByRole("button", { name: "Next corrected segment" });
    fireEvent.click(next);
    fireEvent.click(next);
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Corrected segment 3 of 3");
  });

  it("wrapping adds nothing beyond the position", () => {
    renderPanel();
    fireEvent.click(stateButton());
    const next = screen.getByRole("button", { name: "Next corrected segment" });
    fireEvent.click(next);
    fireEvent.click(next);
    fireEvent.click(next);
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Corrected segment 1 of 3");
  });

  it("leaves focus on the control after a step", () => {
    renderPanel();
    fireEvent.click(stateButton());
    const next = screen.getByRole("button", { name: "Next corrected segment" });
    next.focus();
    fireEvent.click(next);
    expect(next).toHaveFocus();
  });

  it("suppresses the active-segment announcement for 1.5 s after a step", () => {
    const active = { seekTo: vi.fn(), toggleFollowPlayback: vi.fn(), followPlayback: true };
    const { rerenderPanel } = renderPanel({ ...active, activeSegmentId: 1 });
    act(() => {
      vi.advanceTimersByTime(1100);
    });
    expect(screen.getByTestId("active-segment-announcement")).toHaveTextContent("Placeholder text 1");

    fireEvent.click(stateButton());
    rerenderPanel({ ...active, activeSegmentId: 2 }); // the step moved the video
    act(() => {
      vi.advanceTimersByTime(1100);
    });
    expect(screen.getByTestId("active-segment-announcement")).toHaveTextContent("Placeholder text 1");

    // Well after the step, a new active segment is announced again
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    rerenderPanel({ ...active, activeSegmentId: 3 });
    act(() => {
      vi.advanceTimersByTime(1100);
    });
    expect(screen.getByTestId("active-segment-announcement")).toHaveTextContent("Placeholder text 3");
  });
});

describe("TranscriptPanel segment-state control: focus when it clears itself", () => {
  it("moves focus to the search field when the list empties while focus is on Next", () => {
    const { rerenderPanel } = renderPanel();
    fireEvent.click(stateButton());
    screen.getByRole("button", { name: "Next corrected segment" }).focus();
    mockUseEditedSegments.mockReturnValue(edited([]));
    rerenderPanel();
    expect(screen.getByRole("searchbox", { name: "Search transcript" })).toHaveFocus();
  });

  it("moves focus to the state button when the control survives (language switch)", () => {
    renderPanel();
    fireEvent.click(stateButton());
    screen.getByRole("button", { name: "Next corrected segment" }).focus();
    fireEvent.click(screen.getByRole("button", { name: "ES" }));
    expect(stateButton()).toHaveFocus();
  });

  it("moves focus off a vanished control when the status leaves ready", () => {
    const { rerenderPanel } = renderPanel();
    fireEvent.click(stateButton());
    stateButton().focus();
    mockUseEditedSegments.mockReturnValue(edited([], "loading"));
    rerenderPanel();
    expect(document.body).not.toHaveFocus();
    expect(screen.getByRole("searchbox", { name: "Search transcript" })).toHaveFocus();
  });

  it("leaves focus alone when focus was elsewhere", () => {
    const { rerenderPanel } = renderPanel();
    fireEvent.click(stateButton());
    screen.getByRole("button", { name: "ES" }).focus();
    mockUseEditedSegments.mockReturnValue(edited([]));
    rerenderPanel();
    expect(screen.getByRole("button", { name: "ES" })).toHaveFocus();
  });
});

describe("TranscriptPanel segment-state control: Reverted and Edited (US2, FR-003, FR-016)", () => {
  const buttons = () =>
    within(group())
      .getAllByRole("button")
      .filter((b) => b.dataset["stepState"] !== undefined);
  const names = () => buttons().map((b) => b.getAttribute("data-step-state"));

  it("offers only the states that have segments", () => {
    mockUseEditedSegments.mockReturnValue(edited([2, 5]));
    const { unmount } = renderPanel();
    expect(names()).toEqual(["corrected"]);
    unmount();

    mockUseEditedSegments.mockReturnValue(editedMixed([], [4]));
    renderPanel();
    expect(names()).toEqual(["reverted"]);
    expect(screen.queryByText(/Corrected \(/)).toBeNull();
    expect(screen.queryByText(/Edited \(/)).toBeNull();
  });

  it("offers Edited only when both states are present, in the order Corrected, Reverted, Edited", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed(THREE, [6]));
    renderPanel();
    expect(names()).toEqual(["corrected", "reverted", "edited"]);
    expect(screen.getByRole("button", { name: "Corrected (3) segments" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reverted (1) segments" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edited (4) segments" })).toBeInTheDocument();
  });

  it("Reverted steps only reverted segments, and its buttons are named for it", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed(THREE, [4, 9]));
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Reverted (2) segments" }));
    expect(stepTargetId()).toBe(4);
    const next = screen.getByRole("button", { name: "Next reverted segment" });
    expect(screen.getByRole("button", { name: "Previous reverted segment" })).toBeInTheDocument();
    fireEvent.click(next);
    expect(stepTargetId()).toBe(9);
    fireEvent.click(next);
    expect(stepTargetId()).toBe(4);
    expect(counter()).toHaveTextContent("1 of 2");
  });

  it("Edited steps corrected and reverted segments interleaved, in transcript order", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
    expect(screen.getByRole("button", { name: "Next edited segment" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous edited segment" })).toBeInTheDocument();
    const visited = [stepTargetId()];
    for (let i = 0; i < 3; i++) {
      fireEvent.click(screen.getByRole("button", { name: "Next edited segment" }));
      visited.push(stepTargetId());
    }
    expect(visited).toEqual([2, 5, 6, 8]);
  });

  it("announces the segment's own state under Edited, and the plain state otherwise", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
    fireEvent.click(screen.getByRole("button", { name: "Next edited segment" }));
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Edited segment 2 of 4, reverted");
    fireEvent.click(screen.getByRole("button", { name: "Previous edited segment" }));
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Edited segment 1 of 4, corrected");

    fireEvent.click(screen.getByRole("button", { name: "Reverted (2) segments" }));
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Reverted segment 1 of 2");
  });

  it("announces every offered state's count once when the control appears", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed(THREE, [6]));
    renderPanel();
    expect(announcement()).toBe("Corrected 3, Reverted 1");
  });

  it("presses one state at a time", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed(THREE, [6]));
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Reverted (1) segments" }));
    fireEvent.click(screen.getByRole("button", { name: "Corrected (3) segments" }));
    const pressed = buttons().filter((b) => b.getAttribute("aria-pressed") === "true");
    expect(pressed.map((b) => b.dataset["stepState"])).toEqual(["corrected"]);
  });
});

describe("TranscriptPanel segment-state control: position and counts after an edit (US3, FR-012)", () => {
  const seekWithoutPlay = vi.fn();
  const player = {
    seekTo: vi.fn(),
    toggleFollowPlayback: vi.fn(),
    seekWithoutPlay,
    canSeekWithoutStarting: () => true,
    followPlayback: true,
  };
  const stateButtonNamed = (name: string) => screen.getByRole("button", { name });
  const pressedStates = () =>
    within(group())
      .getAllByRole("button")
      .filter((b) => b.getAttribute("aria-pressed") === "true")
      .map((b) => b.dataset["stepState"]);

  it("wraps to the first match when the last match leaves the set, without moving the video", () => {
    const { rerenderPanel } = renderPanel(player);
    fireEvent.click(stateButton());
    const next = screen.getByRole("button", { name: "Next corrected segment" });
    fireEvent.click(next);
    fireEvent.click(next);
    expect(stepTargetId()).toBe(8);
    seekWithoutPlay.mockClear();

    mockUseEditedSegments.mockReturnValue(edited([2, 5]));
    rerenderPanel();
    expect(stepTargetId()).toBe(2);
    expect(counter()).toHaveTextContent("1 of 2");
    expect(seekWithoutPlay).not.toHaveBeenCalled();
  });

  it("announces when the chosen state empties, and clears it", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed(THREE, [4]));
    const { rerenderPanel } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Reverted (1) segments" }));
    mockUseEditedSegments.mockReturnValue(edited(THREE));
    rerenderPanel();
    expect(announcement()).toBe("No reverted segments left");
    expect(pressedStates()).toEqual([]);
    expect(segmentsProps.current?.stepTarget ?? null).toBeNull();
  });

  it("moves an Edited choice to the remaining state, at the same segment when it is there", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
    const { rerenderPanel } = renderPanel(player);
    fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
    expect(stepTargetId()).toBe(2); // a corrected segment
    seekWithoutPlay.mockClear();

    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], []));
    rerenderPanel();
    expect(screen.queryByRole("button", { name: /^Edited \(/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Reverted \(/ })).toBeNull();
    expect(pressedStates()).toEqual(["corrected"]);
    expect(stepTargetId()).toBe(2);
    expect(counter()).toHaveTextContent("1 of 2");
    expect(screen.getByRole("button", { name: "Next corrected segment" })).toBeInTheDocument();
    expect(seekWithoutPlay).not.toHaveBeenCalled();
  });

  it("moves an Edited choice to the remaining state's next segment when its own segment left", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
    const { rerenderPanel } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
    fireEvent.click(screen.getByRole("button", { name: "Next edited segment" }));
    expect(stepTargetId()).toBe(5); // reverted

    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], []));
    rerenderPanel();
    expect(pressedStates()).toEqual(["corrected"]);
    expect(stepTargetId()).toBe(8); // next corrected by start time after segment 5
    expect(counter()).toHaveTextContent("2 of 2");
  });

  it("moves an Edited choice to Reverted when every corrected segment was reverted", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
    const { rerenderPanel } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
    fireEvent.click(screen.getByRole("button", { name: "Next edited segment" }));
    expect(stepTargetId()).toBe(5);

    mockUseEditedSegments.mockReturnValue(editedMixed([], [2, 5, 6, 8]));
    rerenderPanel();
    expect(pressedStates()).toEqual(["reverted"]);
    expect(stepTargetId()).toBe(5);
    expect(counter()).toHaveTextContent("2 of 4");
  });

  it("keeps focus on the control when Edited is withdrawn from under it", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
    const { rerenderPanel } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
    stateButtonNamed("Edited (4) segments").focus();

    mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], []));
    rerenderPanel();
    expect(document.body).not.toHaveFocus();
    expect(screen.getByRole("button", { name: "Corrected (2) segments" })).toHaveFocus();
  });

  it("keeps focus on the control when the chosen Corrected state empties into Reverted only", () => {
    mockUseEditedSegments.mockReturnValue(editedMixed([2], [5]));
    const { rerenderPanel } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Corrected (1) segments" }));
    screen.getByRole("button", { name: "Next corrected segment" }).focus();

    mockUseEditedSegments.mockReturnValue(editedMixed([], [2, 5]));
    rerenderPanel();
    expect(announcement()).toBe("No corrected segments left");
    expect(screen.getByRole("button", { name: "Reverted (2) segments" })).toHaveFocus();
  });

  it("announces a count change once, naming both states, even for a state that is not offered", () => {
    const { rerenderPanel } = renderPanel();
    expect(announcement()).toBe("Corrected 3");

    mockUseEditedSegments.mockReturnValue(edited([2, 5, 8, 9]));
    rerenderPanel();
    expect(announcement()).toBe("Corrected 4, Reverted 0");

    // Unchanged counts announce nothing: a later message is not overwritten
    fireEvent.click(stateButton());
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(announcement()).toBe("Corrected segment 1 of 4");
    mockUseEditedSegments.mockReturnValue(edited([2, 5, 8, 9]));
    rerenderPanel();
    expect(announcement()).toBe("Corrected segment 1 of 4");
  });

  it("announces a segment reverted away as a count change", () => {
    const { rerenderPanel } = renderPanel();
    mockUseEditedSegments.mockReturnValue(editedMixed([2, 5], [8]));
    rerenderPanel();
    expect(announcement()).toBe("Corrected 2, Reverted 1");
  });

  it("announces counts for a transcript that gains its first edit", () => {
    mockUseEditedSegments.mockReturnValue(edited([]));
    const { rerenderPanel } = renderPanel();
    expect(announcement()).toBe("");
    mockUseEditedSegments.mockReturnValue(edited([3]));
    rerenderPanel();
    expect(announcement()).toBe("Corrected 1, Reverted 0");
  });

  it("announces the new language's counts as an appearance, not as a change from the old one", () => {
    const { rerenderPanel } = renderPanel();
    mockUseEditedSegments.mockReturnValue(edited([], "loading"));
    fireEvent.click(screen.getByRole("button", { name: "ES" }));
    mockUseEditedSegments.mockReturnValue(editedMixed([2], [5]));
    rerenderPanel();
    expect(announcement()).toBe("Corrected 1, Reverted 1");
  });

  it("does not announce a count change when the list recovers with the counts it had", () => {
    const { rerenderPanel } = renderPanel();
    expect(announcement()).toBe("Corrected 3");
    mockUseEditedSegments.mockReturnValue(edited([], "unavailable"));
    rerenderPanel();
    expect(announcement()).toBe("Edit counts unavailable");

    // Retry succeeds with the same counts: not a change. Something else was said meanwhile.
    mockUseEditedSegments.mockReturnValue(edited(THREE));
    rerenderPanel();
    expect(announcement()).not.toBe("Corrected 3, Reverted 0");
  });

  it("announces a real change that arrives with the recovery", () => {
    const { rerenderPanel } = renderPanel();
    mockUseEditedSegments.mockReturnValue(edited([], "unavailable"));
    rerenderPanel();
    mockUseEditedSegments.mockReturnValue(edited([2, 5, 8, 9]));
    rerenderPanel();
    expect(announcement()).toBe("Corrected 4, Reverted 0");
  });

  describe("a reposition moves the position, not the view or the video (FR-012, US3-3)", () => {
    it("repositions without a reveal, then the next user step reveals", () => {
      const { rerenderPanel } = renderPanel(player);
      fireEvent.click(stateButton());
      fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
      expect(stepTargetId()).toBe(5);
      expect(segmentsProps.current?.stepTarget?.reveal).toBe(true);
      seekWithoutPlay.mockClear();

      mockUseEditedSegments.mockReturnValue(edited([2, 8]));
      rerenderPanel();
      expect(stepTargetId()).toBe(8);
      expect(counter()).toHaveTextContent("2 of 2");
      expect(segmentsProps.current?.stepTarget?.reveal).toBe(false);
      expect(seekWithoutPlay).not.toHaveBeenCalled();

      fireEvent.click(screen.getByRole("button", { name: "Next corrected segment" }));
      expect(stepTargetId()).toBe(2);
      expect(segmentsProps.current?.stepTarget?.reveal).toBe(true);
      expect(seekWithoutPlay).toHaveBeenLastCalledWith(10);
    });

    it("repositions an Edited choice that was withdrawn without a reveal either", () => {
      mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], [5, 6]));
      const { rerenderPanel } = renderPanel(player);
      fireEvent.click(screen.getByRole("button", { name: "Edited (4) segments" }));
      fireEvent.click(screen.getByRole("button", { name: "Next edited segment" }));
      seekWithoutPlay.mockClear();
      mockUseEditedSegments.mockReturnValue(editedMixed([2, 8], []));
      rerenderPanel();
      expect(segmentsProps.current?.stepTarget?.reveal).toBe(false);
      expect(seekWithoutPlay).not.toHaveBeenCalled();
    });
  });
});

