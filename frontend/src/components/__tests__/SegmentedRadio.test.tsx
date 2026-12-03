import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SegmentedRadio } from "../SegmentedRadio";

const OPTIONS = [
  { value: 15, label: "15 s" },
  { value: 30, label: "30 s" },
  { value: 60, label: "60 s" },
] as const;

describe("SegmentedRadio", () => {
  it("exposes a group named by its legend, with named radios", () => {
    render(
      <SegmentedRadio name="win" legend="Window" options={OPTIONS} value={30} onChange={() => {}} />,
    );
    expect(screen.getByRole("group", { name: "Window" })).toBeInTheDocument();
    const radios = screen.getAllByRole("radio");
    expect(radios).toHaveLength(3);
    radios.forEach((r) => expect(r).toHaveAttribute("name", "win"));
  });

  it("reflects the checked value", () => {
    render(
      <SegmentedRadio legend="Window" options={OPTIONS} value={30} onChange={() => {}} />,
    );
    expect(screen.getByRole("radio", { name: "30 s" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "15 s" })).not.toBeChecked();
  });

  it("calls onChange with the typed numeric value", async () => {
    const onChange = vi.fn<(value: 15 | 30 | 60) => void>();
    render(
      <SegmentedRadio legend="Window" options={OPTIONS} value={30} onChange={onChange} />,
    );
    await userEvent.click(screen.getByRole("radio", { name: "60 s" }));
    expect(onChange).toHaveBeenCalledWith(60);
  });

  it("selects with the arrow keys", async () => {
    const onChange = vi.fn();
    render(
      <SegmentedRadio legend="Window" options={OPTIONS} value={30} onChange={onChange} />,
    );
    screen.getByRole("radio", { name: "30 s" }).focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenCalledWith(60);
  });

  it("renders both variants, hiding the legend only when not visible", () => {
    const { rerender } = render(
      <SegmentedRadio legend="Window" caption="Within" options={OPTIONS} value={15} onChange={() => {}} />,
    );
    expect(screen.getByText("Window")).toHaveClass("sr-only");
    expect(screen.getByText("Within")).toHaveAttribute("aria-hidden", "true");

    rerender(
      <SegmentedRadio legend="Window" legendVisible variant="joined" options={OPTIONS} value={15} onChange={() => {}} />,
    );
    expect(screen.getByText("Window")).not.toHaveClass("sr-only");
    expect(screen.getByRole("radio", { name: "15 s" }).closest("label")).toHaveClass("bg-indigo-600");
  });

  it("gives two instances distinct names by default", () => {
    render(
      <>
        <SegmentedRadio legend="First" options={OPTIONS} value={15} onChange={() => {}} />
        <SegmentedRadio legend="Second" options={OPTIONS} value={15} onChange={() => {}} />
      </>,
    );
    const [first] = screen.getAllByRole("radio");
    const last = screen.getAllByRole("radio")[3];
    expect(first?.getAttribute("name")).toBeTruthy();
    expect(first?.getAttribute("name")).not.toBe(last?.getAttribute("name"));
  });
});
