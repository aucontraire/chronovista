/**
 * Tests for CorrectionBadge component (Feature 035, T016).
 *
 * Test coverage:
 * - Renders "Corrected" text when hasCorrection is true
 * - Renders nothing when hasCorrection is false
 * - Has aria-label="Corrected segment" for screen reader support
 * - Shows tooltip with count when correctionCount > 1
 * - No tooltip when correctionCount === 1
 * - Tooltip includes formatted correctedAt timestamp when count > 1
 * - Badge has correct visual styling classes
 *
 * NFR-008: Behavior tested via ARIA attributes and text content, not CSS class names.
 * Exception: visual styling test explicitly validates styling classes.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi } from "vitest";
import { CorrectionBadge } from "../CorrectionBadge";
import { segmentCorrectionState } from "../../../../types/corrections";

describe("CorrectionBadge", () => {
  describe("Rendering when hasCorrection is false", () => {
    it("renders nothing when hasCorrection is false", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={false}
          correctionCount={0}
          correctedAt={null}
        />
      );

      expect(container.firstChild).toBeNull();
    });

    it("never shows Corrected when hasCorrection is false, even with history", () => {
      render(
        <CorrectionBadge
          hasCorrection={false}
          correctionCount={3}
          correctedAt="2025-01-15T15:42:00Z"
        />
      );

      expect(screen.queryByText("Corrected")).not.toBeInTheDocument();
    });
  });

  describe("Reverted state (Feature 125)", () => {
    it("shows Reverted when no correction is in effect but history exists", () => {
      render(
        <CorrectionBadge hasCorrection={false} correctionCount={2} correctedAt={null} />
      );
      expect(screen.getByText("Reverted")).toBeInTheDocument();
      expect(screen.queryByText("Corrected")).not.toBeInTheDocument();
    });

    it("shows nothing for a never-touched segment", () => {
      const { container } = render(
        <CorrectionBadge hasCorrection={false} correctionCount={0} correctedAt={null} />
      );
      expect(container.firstChild).toBeNull();
    });

    it("shows Corrected, not Reverted, while a correction is in effect", () => {
      render(
        <CorrectionBadge hasCorrection={true} correctionCount={3} correctedAt={null} />
      );
      expect(screen.getByText("Corrected")).toBeInTheDocument();
      expect(screen.queryByText("Reverted")).not.toBeInTheDocument();
    });

    it("tooltip pluralises the change count", () => {
      const { rerender } = render(
        <CorrectionBadge hasCorrection={false} correctionCount={1} correctedAt={null} />
      );
      expect(screen.getByText("Reverted")).toHaveAttribute(
        "title",
        "Back to the original text. 1 change in history."
      );
      rerender(
        <CorrectionBadge hasCorrection={false} correctionCount={4} correctedAt={null} />
      );
      expect(screen.getByText("Reverted")).toHaveAttribute(
        "title",
        "Back to the original text. 4 changes in history."
      );
    });

    it("is a button with an accessible name that calls onViewHistory", async () => {
      const onViewHistory = vi.fn();
      render(
        <CorrectionBadge
          hasCorrection={false}
          correctionCount={2}
          correctedAt={null}
          onViewHistory={onViewHistory}
        />
      );
      const button = screen.getByRole("button", {
        name: "Reverted to the original text; view correction history",
      });
      await userEvent.click(button);
      expect(onViewHistory).toHaveBeenCalledTimes(1);
    });

    it("the Corrected badge is not a button", () => {
      render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={2}
          correctedAt={null}
          onViewHistory={vi.fn()}
        />
      );
      expect(screen.queryByRole("button")).not.toBeInTheDocument();
    });
  });

  describe("Rendering when hasCorrection is true", () => {
    it('renders "Corrected" text when hasCorrection is true', () => {
      render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={1}
          correctedAt={null}
        />
      );

      expect(screen.getByText("Corrected")).toBeInTheDocument();
    });

    it('has aria-label="Corrected segment" for screen reader accessibility', () => {
      render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={1}
          correctedAt={null}
        />
      );

      expect(
        screen.getByRole("generic", { name: "Corrected segment" })
      ).toBeInTheDocument();
    });

    it("renders the badge as an inline element with correct visual styling classes", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={1}
          correctedAt={null}
        />
      );

      const badge = container.firstChild as HTMLElement;
      expect(badge).toHaveClass("bg-amber-100");
      expect(badge).toHaveClass("text-amber-800");
      expect(badge).toHaveClass("border-amber-200");
      expect(badge).toHaveClass("text-xs");
      expect(badge).toHaveClass("font-medium");
      expect(badge).toHaveClass("rounded");
    });
  });

  describe("Tooltip behavior", () => {
    it("does not show a tooltip when correctionCount is 1", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={1}
          correctedAt="2025-01-15T15:42:00Z"
        />
      );

      const badge = container.firstChild as HTMLElement;
      expect(badge).not.toHaveAttribute("title");
    });

    it("shows tooltip with count when correctionCount > 1", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={3}
          correctedAt={null}
        />
      );

      const badge = container.firstChild as HTMLElement;
      expect(badge).toHaveAttribute("title");
      expect(badge.getAttribute("title")).toContain("Corrected 3 times");
    });

    it("tooltip includes formatted correctedAt timestamp when correctionCount > 1", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={3}
          correctedAt="2025-01-15T15:42:00Z"
        />
      );

      const badge = container.firstChild as HTMLElement;
      const title = badge.getAttribute("title") ?? "";
      expect(title).toContain("Corrected 3 times");
      // The date portion should appear in the tooltip (formatted date will vary by locale)
      expect(title).toContain("Last corrected:");
    });

    it("shows count tooltip without timestamp section when correctedAt is null and count > 1", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={5}
          correctedAt={null}
        />
      );

      const badge = container.firstChild as HTMLElement;
      const title = badge.getAttribute("title") ?? "";
      expect(title).toContain("Corrected 5 times");
      expect(title).not.toContain("Last corrected:");
    });

    it("tooltip contains the correction count in natural language", () => {
      const { container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={2}
          correctedAt="2025-06-01T09:00:00Z"
        />
      );

      const badge = container.firstChild as HTMLElement;
      const title = badge.getAttribute("title") ?? "";
      expect(title).toContain("Corrected 2 times");
    });
  });

  describe("Accessibility", () => {
    it("aria-label is always present when hasCorrection is true regardless of count", () => {
      const { rerender, container } = render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={1}
          correctedAt={null}
        />
      );

      expect((container.firstChild as HTMLElement).getAttribute("aria-label")).toBe(
        "Corrected segment"
      );

      rerender(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={10}
          correctedAt="2025-01-01T00:00:00Z"
        />
      );

      expect((container.firstChild as HTMLElement).getAttribute("aria-label")).toBe(
        "Corrected segment"
      );
    });

    it("text label 'Corrected' is always visible (not hidden) — WCAG 1.4.1", () => {
      render(
        <CorrectionBadge
          hasCorrection={true}
          correctionCount={1}
          correctedAt={null}
        />
      );

      const text = screen.getByText("Corrected");
      // Text must be in the document and visible, not sr-only or hidden
      expect(text).toBeVisible();
    });
  });
});

describe("segmentCorrectionState (Feature 126, FR-001)", () => {
  it.each([
    [true, 0, "corrected"],
    [true, 1, "corrected"],
    [true, 5, "corrected"],
    [false, 1, "reverted"],
    [false, 4, "reverted"],
    [false, 0, null],
    [false, -1, null],
  ] as const)("hasCorrection=%s count=%s -> %s", (has, count, expected) => {
    expect(segmentCorrectionState(has, count)).toBe(expected);
  });
});
