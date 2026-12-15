import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { ProximityRequest } from "../../../api/graph";
import { ProximityLayerControls, proximitySentence } from "../ProximityLayerControls";

/** Holds the settings the way the page does, so a change is visible in the next render. */
function Harness({ initial = DEFAULT_PROXIMITY_REQUEST, maxVideoCount = 8, onSeen }: {
  initial?: ProximityRequest;
  maxVideoCount?: number;
  onSeen?: (next: ProximityRequest) => void;
}) {
  const [settings, setSettings] = useState(initial);
  return (
    <ProximityLayerControls
      settings={settings}
      maxVideoCount={maxVideoCount}
      onChange={(next) => {
        onSeen?.(next);
        setSettings(next);
      }}
    />
  );
}

const range = (name: string) => screen.getByRole("slider", { name });
/** A step of a drag: the browser's `input` event, which does not commit. */
const drag = (input: HTMLElement, value: string) => fireEvent.input(input, { target: { value } });
/** The browser's `change` event, which a slider sends on release or a key step. */
const release = (input: HTMLElement) => fireEvent(input, new Event("change", { bubbles: true }));

describe("ProximityLayerControls", () => {
  it("offers the four windows and reports the chosen one", async () => {
    const seen = vi.fn();
    render(<Harness onSeen={seen} />);
    expect(screen.getByRole("radio", { name: "30 s" })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: "120 s" }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ window: 120 }));
  });

  it("presets set the range, and no preset is selected when the range matches none", async () => {
    const seen = vi.fn();
    render(<Harness onSeen={seen} />);
    expect(screen.getByRole("radio", { name: "All" })).toBeChecked();

    await userEvent.click(screen.getByRole("radio", { name: "One video" }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ minVideos: 1, maxVideos: 1 }));
    await userEvent.click(screen.getByRole("radio", { name: "1–2 videos" }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ minVideos: 1, maxVideos: 2 }));
    expect(screen.getByRole("radio", { name: "1–2 videos" })).toBeChecked();

    drag(range("Minimum videos"), "2");
    for (const name of ["One video", "1–2 videos", "All"]) {
      expect(screen.getByRole("radio", { name })).not.toBeChecked();
    }
  });

  it("shows the maximum's top step as Any, in the value text and beside the input", () => {
    render(<Harness />);
    const max = range("Maximum videos");
    expect(max).toHaveAttribute("aria-valuetext", "Any");
    expect(max).toHaveAttribute("max", "9");
    expect(max.parentElement).toHaveTextContent("Any");
    expect(range("Minimum videos")).toHaveAttribute("max", "8");
    expect(range("Minimum videos").parentElement).toHaveTextContent("1");
  });

  it("keeps the minimum at or below the maximum from either input", () => {
    const seen = vi.fn();
    render(<Harness initial={{ ...DEFAULT_PROXIMITY_REQUEST, minVideos: 2, maxVideos: 3 }} onSeen={seen} />);

    drag(range("Minimum videos"), "5");
    release(range("Minimum videos"));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ minVideos: 5, maxVideos: 5 }));

    drag(range("Maximum videos"), "1");
    release(range("Maximum videos"));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ minVideos: 1, maxVideos: 1 }));

    drag(range("Maximum videos"), "9");
    release(range("Maximum videos"));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ maxVideos: null }));
  });

  it("widens the steps to a range that comes from the address and exceeds the summary", () => {
    render(<Harness initial={{ ...DEFAULT_PROXIMITY_REQUEST, minVideos: 2, maxVideos: 12 }} maxVideoCount={4} />);
    expect(range("Maximum videos")).toHaveValue("12");
    expect(range("Maximum videos")).toHaveAttribute("max", "13");
  });

  it("names its window group apart from the evidence panel's", () => {
    render(<Harness />);
    expect(screen.getByRole("group", { name: "Graph window: mentioned within" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Mentioned within" })).not.toBeInTheDocument();
  });

  describe("sliders commit on the browser's change event", () => {
    it("reports one change for a drag through several steps, shown live meanwhile", () => {
      const seen = vi.fn();
      render(<Harness onSeen={seen} />);
      const min = range("Minimum videos");
      for (const value of ["2", "3", "4"]) drag(min, value);
      expect(seen).not.toHaveBeenCalled();
      expect(min).toHaveValue("4");
      expect(min.parentElement).toHaveTextContent("4");
      expect(screen.getByTestId("proximity-sentence")).toHaveTextContent("4 or more videos");

      release(min);
      expect(seen).toHaveBeenCalledTimes(1);
      expect(seen).toHaveBeenCalledWith(expect.objectContaining({ minVideos: 4 }));
      release(min);
      expect(seen).toHaveBeenCalledTimes(1);
    });

    describe("a held arrow key", () => {
      afterEach(() => vi.useRealTimers());

      it("commits once, the last value, after the key settles", () => {
        vi.useFakeTimers();
        const seen = vi.fn();
        render(<Harness onSeen={seen} />);
        const min = range("Minimum videos");
        for (const value of ["2", "3", "4"]) {
          fireEvent.keyDown(min, { key: "ArrowRight" });
          drag(min, value);
          release(min);
          act(() => void vi.advanceTimersByTime(100));
        }
        expect(seen).not.toHaveBeenCalled();
        act(() => void vi.advanceTimersByTime(250));
        expect(seen).toHaveBeenCalledTimes(1);
        expect(seen).toHaveBeenCalledWith(expect.objectContaining({ minVideos: 4 }));
      });

      it("commits a pointer release at once, even after an earlier key step", () => {
        vi.useFakeTimers();
        const seen = vi.fn();
        render(<Harness onSeen={seen} />);
        const min = range("Minimum videos");
        fireEvent.keyDown(min, { key: "ArrowRight" });
        fireEvent.pointerDown(min);
        drag(min, "3");
        release(min);
        expect(seen).toHaveBeenCalledTimes(1);
        act(() => void vi.advanceTimersByTime(1000));
        expect(seen).toHaveBeenCalledTimes(1);
      });
    });

    it("does not announce the value text beside either slider on every step", () => {
      render(<Harness />);
      for (const name of ["Minimum videos", "Maximum videos"]) {
        const output = range(name).nextElementSibling;
        expect(output?.tagName).toBe("OUTPUT");
        expect(output).toHaveAttribute("aria-live", "off");
      }
      expect(range("Minimum videos")).not.toHaveAttribute("aria-valuetext");
    });

    it("does not commit on blur, and not when the change leaves the range as it was", () => {
      const seen = vi.fn();
      render(<Harness onSeen={seen} />);
      const max = range("Maximum videos");
      drag(max, "3");
      fireEvent.blur(max);
      expect(seen).not.toHaveBeenCalled();

      drag(max, "5");
      drag(max, "9");
      release(max);
      expect(seen).not.toHaveBeenCalled();
    });
  });

  it("states the settings in a sentence for several combinations", () => {
    const base = DEFAULT_PROXIMITY_REQUEST;
    expect(proximitySentence({ ...base, maxVideos: 2 })).toBe(
      "Pairs mentioned within 30 s of each other, in 1–2 videos.",
    );
    expect(proximitySentence({ ...base, window: 60, minVideos: 1, maxVideos: 1 })).toBe(
      "Pairs mentioned within 60 s of each other, in 1 video.",
    );
    expect(proximitySentence({ ...base, minVideos: 3, maxVideos: 3 })).toBe(
      "Pairs mentioned within 30 s of each other, in 3 videos.",
    );
    expect(proximitySentence({ ...base, minVideos: 3 })).toBe(
      "Pairs mentioned within 30 s of each other, in 3 or more videos.",
    );
    expect(proximitySentence({ ...base, excludeRelated: true, maxVideos: 2 })).toBe(
      "Pairs mentioned within 30 s of each other, in 1–2 videos, without a direct imported relationship.",
    );
    expect(proximitySentence({ ...base, excludeRelated: true, hideReviewed: true })).toBe(
      "Pairs mentioned within 30 s of each other, in any number of videos, without a direct imported relationship, leaving out transcript edges of pairs you've reviewed.",
    );
  });

  it("updates the sentence as settings change, and labels the order", async () => {
    render(<Harness />);
    expect(screen.getByTestId("proximity-sentence")).toHaveTextContent(
      "Pairs mentioned within 30 s of each other, in any number of videos.",
    );
    await userEvent.click(screen.getByRole("radio", { name: "15 s" }));
    await userEvent.click(screen.getByRole("radio", { name: "One video" }));
    expect(screen.getByTestId("proximity-sentence")).toHaveTextContent(
      "Pairs mentioned within 15 s of each other, in 1 video.",
    );
    expect(screen.getByText("Ordered by number of videos")).toBeInTheDocument();
  });

  it("wires the two filters, each with its help text as the checkbox's description", async () => {
    const seen = vi.fn();
    render(<Harness onSeen={seen} />);
    const related = screen.getByRole("checkbox", { name: "No direct imported relationship" });
    const reviewed = screen.getByRole("checkbox", { name: "Hide transcript edges of pairs I've reviewed" });
    expect(related).toHaveAccessibleDescription(
      "Hides the transcript edge to partners already linked to this entity by a relationship imported into this library, in either direction, or by your review as a real relationship. A partner that another layer draws stays on the graph. Checked against this library's data, not the outside sources.",
    );
    expect(reviewed).toHaveAccessibleDescription(
      "Hides the transcript edge of any pair you've given a verdict. Edges in other layers, such as a reviewed coincidence in the co-occurrence layer, stay.",
    );

    await userEvent.click(related);
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ excludeRelated: true, hideReviewed: false }));
    await userEvent.click(reviewed);
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ excludeRelated: true, hideReviewed: true }));
    expect(related).toBeChecked();
    await userEvent.click(related);
    expect(related).not.toBeChecked();
  });

  describe("keyboard", () => {
    it("moves through the window radios with the arrow keys", async () => {
      const seen = vi.fn();
      render(<Harness onSeen={seen} />);
      screen.getByRole("radio", { name: "30 s" }).focus();
      await userEvent.keyboard("{ArrowRight}");
      expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ window: 60 }));
      expect(screen.getByRole("radio", { name: "60 s" })).toHaveFocus();
    });

    it("moves through the preset radios with the arrow keys", async () => {
      const seen = vi.fn();
      render(<Harness initial={{ ...DEFAULT_PROXIMITY_REQUEST, maxVideos: 1 }} onSeen={seen} />);
      screen.getByRole("radio", { name: "One video" }).focus();
      await userEvent.keyboard("{ArrowRight}");
      expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ minVideos: 1, maxVideos: 2 }));
      expect(screen.getByRole("radio", { name: "1–2 videos" })).toHaveFocus();
    });

    it("makes both ranges native, tabbable one-step inputs that report each step, ending on Any", async () => {
      // jsdom does not turn arrow keys into range steps; a browser's arrow key fires the same
      // change event that is sent here, on an input that is natively focusable with step 1.
      const seen = vi.fn();
      render(<Harness initial={{ ...DEFAULT_PROXIMITY_REQUEST, minVideos: 1, maxVideos: 8 }} maxVideoCount={8} onSeen={seen} />);
      const min = range("Minimum videos");
      const max = range("Maximum videos");
      for (const input of [min, max]) {
        expect(input).toHaveAttribute("type", "range");
        expect(input).toHaveAttribute("step", "1");
        expect(input).not.toHaveAttribute("tabindex", "-1");
      }
      min.focus();
      expect(min).toHaveFocus();
      await userEvent.tab();
      expect(max).toHaveFocus();

      drag(min, "2");
      release(min);
      expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ minVideos: 2 }));
      drag(max, "9");
      release(max);
      expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ maxVideos: null }));
      expect(max).toHaveAttribute("aria-valuetext", "Any");
      drag(max, "8");
      release(max);
      expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ maxVideos: 8 }));
    });
  });
});
