import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ConnectionTable } from "../ConnectionTable";
import { buildConnectionModel, buildSubgraphModel } from "../connectionModel";
import { A_ID, B_ID, fixtureConnection, fixtureSubgraph } from "./fixtures";

describe("ConnectionTable", () => {
  it("renders one row per model edge with endpoints marked", () => {
    const model = buildConnectionModel(fixtureConnection());
    render(<ConnectionTable model={model} />);
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(model.edges.length + 1); // + header
    expect(screen.getAllByText(/\(endpoint A\)/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/\(endpoint B\)/).length).toBeGreaterThan(0);
    expect(screen.getByRole("columnheader", { name: "Relationship" })).toBeInTheDocument();
  });

  it("labels the co-occurrence overlay as not a knowledge-base fact", () => {
    render(<ConnectionTable model={buildConnectionModel(fixtureConnection())} />);
    const row = screen.getByText("mentioned in the same videos").closest("tr")!;
    expect(within(row).getByText(/not a knowledge-base fact/)).toBeInTheDocument();
  });

  it("shows a reviewed proximity pair's verdict in words beside its video count", () => {
    const base = fixtureSubgraph(1);
    const model = buildSubgraphModel({
      ...base,
      edges: [
        {
          source_key: "key-a",
          target_key: "key-b",
          edge_type: "PROXIMITY",
          layer: "proximity",
          forward: true,
          specificity: null,
          proximity: { video_count: 6, closest_gap_seconds: 2, verdict: "co_cast", updating: false },
        },
      ],
    });
    render(<ConnectionTable model={model} />);
    expect(screen.getByRole("cell", { name: /6 videos · reviewed: co-cast/ })).toBeInTheDocument();
  });

  describe("Show evidence (keyboard path to a proximity edge's pair)", () => {
    const base = fixtureSubgraph(1);
    const model = buildSubgraphModel({
      ...base,
      edges: [
        {
          source_key: "key-a",
          target_key: "key-b",
          edge_type: "PROXIMITY",
          layer: "proximity",
          forward: true,
          specificity: null,
          proximity: { video_count: 6, closest_gap_seconds: 2, verdict: null, updating: false },
        },
        {
          source_key: "key-a",
          target_key: "key-n0",
          edge_type: "RELATED_TO",
          layer: "verified",
          forward: true,
          specificity: null,
        },
      ],
    });

    it("adds one button to each proximity row, naming its pair, and none to other rows", () => {
      const onShowEvidence = vi.fn();
      render(<ConnectionTable model={model} onShowEvidence={onShowEvidence} />);
      expect(screen.getByRole("columnheader", { name: "Evidence" })).toBeInTheDocument();
      const buttons = screen.getAllByRole("button", { name: /Show evidence/ });
      expect(buttons).toHaveLength(1);
      expect(buttons[0]).toHaveAccessibleName("Show evidence for Entity A and Entity B");
      fireEvent.click(buttons[0]!);
      expect(onShowEvidence).toHaveBeenCalledWith(A_ID, B_ID);
    });

    it("is operable with the keyboard", async () => {
      const onShowEvidence = vi.fn();
      render(<ConnectionTable model={model} onShowEvidence={onShowEvidence} />);
      screen.getByRole("button", { name: /Show evidence/ }).focus();
      await userEvent.keyboard("{Enter}");
      expect(onShowEvidence).toHaveBeenCalledTimes(1);
    });

    it("has no column without a handler", () => {
      render(<ConnectionTable model={model} />);
      expect(screen.queryByRole("columnheader", { name: "Evidence" })).not.toBeInTheDocument();
    });
  });
});
