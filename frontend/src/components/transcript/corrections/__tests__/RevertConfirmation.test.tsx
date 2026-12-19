/**
 * Tests for RevertConfirmation component (Feature 035, T025).
 *
 * Test coverage:
 * 1. Renders "Revert to previous version?" text
 * 2. Confirm button triggers onConfirm
 * 3. Cancel button triggers onCancel
 * 4. Escape key triggers onCancel
 * 5. Focus moves to Confirm button on mount
 * 6. Warning icon has aria-hidden="true"
 * 7. Focus-visible ring present on buttons (class assertion)
 * 8. Confirm button disabled when isPending, shows "Reverting..."
 * 9. Cancel button always enabled even when isPending
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { RevertConfirmation, revertQuestion } from "../RevertConfirmation";
import type { RevertConfirmationProps } from "../RevertConfirmation";

/**
 * Default props factory for RevertConfirmation tests.
 */
function createDefaultProps(
  overrides: Partial<RevertConfirmationProps> = {}
): RevertConfirmationProps {
  return {
    view: { kind: "previous_correction", text: "alpha text" },
    isPending: false,
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    ...overrides,
  };
}

describe("RevertConfirmation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // Changed (Feature 125): the old fixed "Revert to previous version?" wording is
  // replaced by destination-specific wording; see the "Feature 125" block below.
  describe("Test 1 — Renders the destination question", () => {
    it("displays the confirmation label text", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      expect(screen.getByText("Revert to the previous correction?")).toBeInTheDocument();
    });
  });

  describe("Test 2 — Confirm button triggers onConfirm", () => {
    it("calls onConfirm when Confirm button is clicked", async () => {
      const user = userEvent.setup();
      const onConfirm = vi.fn();
      render(<RevertConfirmation {...createDefaultProps({ onConfirm })} />);

      await user.click(screen.getByRole("button", { name: /confirm/i }));

      expect(onConfirm).toHaveBeenCalledOnce();
    });
  });

  describe("Test 3 — Cancel button triggers onCancel", () => {
    it("calls onCancel when Cancel button is clicked", async () => {
      const user = userEvent.setup();
      const onCancel = vi.fn();
      render(<RevertConfirmation {...createDefaultProps({ onCancel })} />);

      await user.click(screen.getByRole("button", { name: /cancel/i }));

      expect(onCancel).toHaveBeenCalledOnce();
    });
  });

  describe("Test 4 — Escape key triggers onCancel", () => {
    it("calls onCancel when Escape is pressed inside the container", async () => {
      const user = userEvent.setup();
      const onCancel = vi.fn();
      render(<RevertConfirmation {...createDefaultProps({ onCancel })} />);

      // Focus the Confirm button (auto-focused on mount) and press Escape
      const confirmButton = screen.getByRole("button", { name: /confirm/i });
      confirmButton.focus();
      await user.keyboard("{Escape}");

      expect(onCancel).toHaveBeenCalledOnce();
    });

    it("calls onCancel when Escape is pressed while Cancel button is focused", async () => {
      const user = userEvent.setup();
      const onCancel = vi.fn();
      render(<RevertConfirmation {...createDefaultProps({ onCancel })} />);

      const cancelButton = screen.getByRole("button", { name: /cancel/i });
      cancelButton.focus();
      await user.keyboard("{Escape}");

      expect(onCancel).toHaveBeenCalledOnce();
    });
  });

  describe("Test 5 — Focus moves to Confirm button on mount", () => {
    it("auto-focuses the Confirm button when the component mounts", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      const confirmButton = screen.getByRole("button", { name: /confirm/i });
      expect(document.activeElement).toBe(confirmButton);
    });
  });

  describe("Test 6 — Warning icon has aria-hidden='true'", () => {
    it("marks the warning SVG icon as decorative with aria-hidden", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      // SVG elements don't have a role by default, so we find by querying the DOM
      const svgs = document.querySelectorAll("svg[aria-hidden='true']");
      expect(svgs.length).toBeGreaterThanOrEqual(1);
    });
  });

  describe("Test 7 — Focus-visible ring classes present on buttons", () => {
    it("Confirm button has focus-visible ring classes", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      const confirmButton = screen.getByRole("button", { name: /confirm/i });
      expect(confirmButton.className).toContain("focus-visible:ring-2");
      expect(confirmButton.className).toContain("focus-visible:ring-blue-500");
    });

    it("Cancel button has focus-visible ring classes", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      const cancelButton = screen.getByRole("button", { name: /cancel/i });
      expect(cancelButton.className).toContain("focus-visible:ring-2");
      expect(cancelButton.className).toContain("focus-visible:ring-blue-500");
    });
  });

  describe("Test 8 — Confirm button disabled and shows 'Reverting...' when isPending", () => {
    it("disables Confirm button and shows 'Reverting...' text when isPending is true", () => {
      render(<RevertConfirmation {...createDefaultProps({ isPending: true })} />);

      // When isPending the button text changes to "Reverting..." so query by that text
      const confirmButton = screen.getByRole("button", { name: /reverting/i });
      expect(confirmButton).toBeDisabled();
      expect(confirmButton).toHaveTextContent("Reverting...");
      expect(confirmButton).toHaveAttribute("aria-busy", "true");
    });

    it("shows 'Confirm' text when not pending", () => {
      render(<RevertConfirmation {...createDefaultProps({ isPending: false })} />);

      const confirmButton = screen.getByRole("button", { name: /confirm/i });
      expect(confirmButton).not.toBeDisabled();
      expect(confirmButton).toHaveTextContent("Confirm");
    });

    it("does not set aria-busy when not pending", () => {
      render(<RevertConfirmation {...createDefaultProps({ isPending: false })} />);

      const confirmButton = screen.getByRole("button", { name: /confirm/i });
      expect(confirmButton).not.toHaveAttribute("aria-busy");
    });
  });

  describe("Test 9 — Cancel button always enabled even when isPending", () => {
    it("Cancel button is not disabled when isPending is true", () => {
      render(<RevertConfirmation {...createDefaultProps({ isPending: true })} />);

      const cancelButton = screen.getByRole("button", { name: /cancel/i });
      expect(cancelButton).not.toBeDisabled();
    });

    it("Cancel button is not disabled when isPending is false", () => {
      render(<RevertConfirmation {...createDefaultProps({ isPending: false })} />);

      const cancelButton = screen.getByRole("button", { name: /cancel/i });
      expect(cancelButton).not.toBeDisabled();
    });

    it("Cancel button calls onCancel even when isPending is true", async () => {
      const user = userEvent.setup();
      const onCancel = vi.fn();
      render(
        <RevertConfirmation
          {...createDefaultProps({ isPending: true, onCancel })}
        />
      );

      await user.click(screen.getByRole("button", { name: /cancel/i }));

      expect(onCancel).toHaveBeenCalledOnce();
    });
  });

  describe("WCAG touch target sizes", () => {
    it("Confirm button has minimum 44x44px touch target classes", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      const confirmButton = screen.getByRole("button", { name: /confirm/i });
      expect(confirmButton.className).toContain("min-h-[44px]");
      expect(confirmButton.className).toContain("min-w-[44px]");
    });

    it("Cancel button has minimum 44x44px touch target classes", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      const cancelButton = screen.getByRole("button", { name: /cancel/i });
      expect(cancelButton.className).toContain("min-h-[44px]");
      expect(cancelButton.className).toContain("min-w-[44px]");
    });
  });

  describe("Container styles", () => {
    it("renders amber-50 background container with border", () => {
      render(<RevertConfirmation {...createDefaultProps()} />);

      // The label text is inside the container — find its parent container
      // Changed (Feature 125): label wording is now destination-specific.
      const label = screen.getByText("Revert to the previous correction?");
      // Changed (Feature 125): the label now sits in a text wrapper div inside the container.
      const container = label.closest("div")?.parentElement;
      expect(container).not.toBeNull();
      expect(container!.className).toContain("bg-amber-50");
      expect(container!.className).toContain("border-amber-200");
    });
  });

  describe("Feature 125 — destination wording", () => {
    it("previous_correction: asks about the previous correction and shows its text", () => {
      render(
        <RevertConfirmation
          {...createDefaultProps({ view: { kind: "previous_correction", text: "alpha text" } })}
        />
      );

      expect(screen.getByText("Revert to the previous correction?")).toBeInTheDocument();
      expect(screen.getByText("alpha text")).toBeInTheDocument();
    });

    it("original: asks about the original and shows the original text", () => {
      render(
        <RevertConfirmation
          {...createDefaultProps({ view: { kind: "original", text: "beta text" } })}
        />
      );

      expect(screen.getByText("Revert to the original?")).toBeInTheDocument();
      expect(screen.getByText("beta text")).toBeInTheDocument();
      expect(screen.queryByText(/previous correction/)).not.toBeInTheDocument();
    });

    // Changed: this used to pin "revert still available" while loading. FR-008 allows a
    // destination-less revert only once the preview has FAILED, not while it is loading,
    // so Confirm is now disabled and focus starts on Cancel.
    it("loading: neutral wording, no destination claim, Confirm disabled, focus on Cancel", () => {
      render(<RevertConfirmation {...createDefaultProps({ view: { kind: "loading" } })} />);

      expect(screen.getByText("Checking what the revert will do...")).toBeInTheDocument();
      expect(screen.queryByText(/Revert to the/)).not.toBeInTheDocument();
      expect(screen.queryByTestId("revert-target-text")).not.toBeInTheDocument();
      const confirm = screen.getByRole("button", { name: /confirm/i });
      expect(confirm).toBeDisabled();
      expect(confirm).toHaveAttribute("aria-disabled", "true");
      expect(document.activeElement).toBe(screen.getByRole("button", { name: /cancel/i }));
    });

    it("moves focus to Confirm when the preview resolves", () => {
      const props = createDefaultProps({ view: { kind: "loading" } });
      const { rerender } = render(<RevertConfirmation {...props} />);
      expect(document.activeElement).toBe(screen.getByRole("button", { name: /cancel/i }));

      rerender(<RevertConfirmation {...props} view={{ kind: "original", text: "alpha" }} />);

      const confirm = screen.getByRole("button", { name: /confirm/i });
      expect(confirm).toBeEnabled();
      expect(document.activeElement).toBe(confirm);
    });

    it("moves focus to Confirm when the preview fails (fallback wording)", () => {
      const props = createDefaultProps({ view: { kind: "loading" } });
      const { rerender } = render(<RevertConfirmation {...props} />);

      rerender(<RevertConfirmation {...props} view={{ kind: "unknown" }} />);

      expect(document.activeElement).toBe(screen.getByRole("button", { name: /confirm/i }));
    });

    it('unknown (preview failed): offers "Revert this correction?" with no text (FR-008)', async () => {
      const user = userEvent.setup();
      const onConfirm = vi.fn();
      render(
        <RevertConfirmation {...createDefaultProps({ view: { kind: "unknown" }, onConfirm })} />
      );

      expect(screen.getByText("Revert this correction?")).toBeInTheDocument();
      expect(screen.queryByTestId("revert-target-text")).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: /confirm/i }));
      expect(onConfirm).toHaveBeenCalledOnce();
    });

    it("needs-repair: names the command and offers no revert button (US2-5)", () => {
      render(
        <RevertConfirmation {...createDefaultProps({ view: { kind: "needs-repair" } })} />
      );

      expect(screen.getByText(/must be repaired/)).toBeInTheDocument();
      expect(screen.getByText(/chronovista corrections repair-history/)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /confirm/i })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: /close/i })).toBeInTheDocument();
    });

    it("needs-repair: focus lands on Close and Escape still cancels", async () => {
      const user = userEvent.setup();
      const onCancel = vi.fn();
      render(
        <RevertConfirmation
          {...createDefaultProps({ view: { kind: "needs-repair" }, onCancel })}
        />
      );

      expect(document.activeElement).toBe(screen.getByRole("button", { name: /close/i }));
      await user.keyboard("{Escape}");
      expect(onCancel).toHaveBeenCalledOnce();
    });

    it("nothing-to-revert: shows no revert button", () => {
      render(
        <RevertConfirmation {...createDefaultProps({ view: { kind: "nothing-to-revert" } })} />
      );

      expect(screen.getByText("There is no correction to revert.")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /confirm/i })).not.toBeInTheDocument();
    });

    it("revertQuestion gives the wording the live region announces", () => {
      expect(revertQuestion({ kind: "original", text: "alpha" })).toBe("Revert to the original?");
      expect(revertQuestion({ kind: "previous_correction", text: "alpha" })).toBe(
        "Revert to the previous correction?"
      );
      expect(revertQuestion({ kind: "unknown" })).toBe("Revert this correction?");
    });
  });
});
