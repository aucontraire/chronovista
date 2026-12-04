import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { ProximityPartner, ProximityPartnerPage } from "../../../api/graph";
import { ProximityPartnerList } from "../ProximityPartnerList";

const partnersHook = vi.fn();
vi.mock("../../../hooks/useProximityPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useProximityPartners")>()),
  useProximityPartners: (...args: unknown[]) => partnersHook(...args),
}));

const SEED = "11111111-1111-4111-8111-111111111111";

function partner(i: number, overrides: Partial<ProximityPartner> = {}): ProximityPartner {
  return {
    entity_id: `partner-${i}`,
    name: `Partner ${i}`,
    entity_type: "person",
    node_key: `entity:partner-${i}`,
    video_count: 3,
    closest_gap_seconds: 4.4,
    verdict: null,
    updating: false,
    ...overrides,
  };
}

/** Serves `total` partners from the offset the component asks for. */
function serve(total: number, shape: (i: number) => ProximityPartner = partner) {
  partnersHook.mockImplementation(({ offset = 0, limit = 25 }: { offset?: number; limit?: number }) => {
    const items = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, k) => shape(offset + k + 1));
    const page: ProximityPartnerPage = {
      summary: {
        entity_id: SEED,
        settings: { window_seconds: 30, min_videos: 1, max_videos: null, exclude_related: false, hide_reviewed: false },
        state: "partners",
        at_window: total,
        matched: total,
        shown: 0,
        max_video_count: 3,
        pending_transcripts: 0,
        failed_transcripts: 0,
      },
      items,
      limit,
      offset,
      total,
    };
    return { page, isLoading: false, isError: false, refetch: vi.fn() };
  });
}

function renderList(overrides: Partial<React.ComponentProps<typeof ProximityPartnerList>> = {}) {
  const props = {
    entityId: SEED,
    entityName: "Entity A",
    settings: DEFAULT_PROXIMITY_REQUEST,
    addedIds: new Set<string>(),
    isDrawn: () => false,
    onAdd: vi.fn(),
    onRemove: vi.fn(),
    onShowEvidence: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  render(<ProximityPartnerList {...props} />);
  return props;
}

describe("ProximityPartnerList", () => {
  beforeEach(() => {
    partnersHook.mockReset();
  });

  it("lists each partner's name, type, videos, closest gap, review and updating state in a table", () => {
    serve(2, (i) =>
      i === 1 ? partner(1, { video_count: 1, verdict: "coincidence", updating: true }) : partner(i),
    );
    renderList();
    expect(screen.getByRole("table", { name: /Transcript partners of Entity A/ })).toBeInTheDocument();
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("Partner 1");
    expect(rows[0]).toHaveTextContent("person");
    expect(rows[0]).toHaveTextContent("1 video");
    expect(rows[0]).not.toHaveTextContent("1 videos");
    expect(rows[0]).toHaveTextContent("closest 4 s");
    expect(rows[0]).toHaveTextContent("reviewed: coincidence");
    expect(rows[0]).toHaveTextContent("Updating");
    expect(rows[1]).toHaveTextContent("3 videos");
    expect(rows[1]).not.toHaveTextContent("Updating");
  });

  it("asks for 25 per page, in order, and pages to the last one", () => {
    serve(60);
    renderList();
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ entity: SEED, limit: 25, offset: 0 }));
    expect(screen.getAllByRole("row")).toHaveLength(1 + 25);
    expect(screen.getByText("1–25 of 60")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toHaveAttribute("aria-disabled", "true");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 25 }));
    expect(screen.getByText("26–50 of 60")).toBeInTheDocument();
    expect(screen.getAllByRole("row")[1]).toHaveTextContent("Partner 26");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 50 }));
    expect(screen.getAllByRole("row")).toHaveLength(1 + 10);
    expect(screen.getByText("51–60 of 60")).toBeInTheDocument();
    expect(screen.getAllByRole("row").at(-1)).toHaveTextContent("Partner 60");
    expect(screen.getByRole("button", { name: "Next" })).toHaveAttribute("aria-disabled", "true");

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 25 }));
  });

  it("keeps focus on Next when it reaches the last page, where Next then does nothing", async () => {
    serve(60);
    renderList();
    const next = screen.getByRole("button", { name: "Next" });
    await userEvent.click(next);
    await userEvent.click(next);
    expect(screen.getByText("51–60 of 60")).toBeInTheDocument();
    expect(next).toHaveFocus();
    expect(next).toHaveAttribute("aria-disabled", "true");

    await userEvent.click(next);
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 50 }));
    expect(next).toHaveFocus();
  });

  it("labels the range from the page it is showing, and marks the list busy while the next loads", () => {
    serve(60);
    renderList();
    const first = partnersHook.mock.results[0]!.value;
    partnersHook.mockReturnValue({ ...first, isPlaceholderData: true });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 25 }));
    expect(screen.getByText("1–25 of 60")).toBeInTheDocument();
    expect(screen.getByTestId("proximity-partner-list")).toHaveAttribute("aria-busy", "true");
  });

  it("goes back to the first page when the settings change, without remounting", () => {
    serve(60);
    const props = {
      entityId: SEED,
      entityName: "Entity A",
      settings: DEFAULT_PROXIMITY_REQUEST,
      addedIds: new Set<string>(),
      isDrawn: () => false,
      onAdd: vi.fn(),
      onRemove: vi.fn(),
      onClose: vi.fn(),
    };
    const { rerender } = render(<ProximityPartnerList {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const heading = screen.getByRole("heading");
    expect(screen.getByText("26–50 of 60")).toBeInTheDocument();

    rerender(<ProximityPartnerList {...props} settings={{ ...DEFAULT_PROXIMITY_REQUEST, minVideos: 2 }} />);
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 0 }));
    expect(screen.getByText("1–25 of 60")).toBeInTheDocument();
    expect(screen.getByRole("heading")).toBe(heading);
  });

  it("goes to the last page when the matches shrink below the page it is on", () => {
    serve(60);
    const props = {
      entityId: SEED,
      entityName: "Entity A",
      settings: DEFAULT_PROXIMITY_REQUEST,
      addedIds: new Set<string>(),
      isDrawn: () => false,
      onAdd: vi.fn(),
      onRemove: vi.fn(),
      onClose: vi.fn(),
    };
    const { rerender } = render(<ProximityPartnerList {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("51–60 of 60")).toBeInTheDocument();

    serve(30);
    rerender(<ProximityPartnerList {...props} />);
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 25 }));
    expect(screen.getByText("26–30 of 30")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(1 + 5);

    serve(0);
    rerender(<ProximityPartnerList {...props} />);
    expect(partnersHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 0 }));
    expect(screen.getByText("No transcript partners match these settings.")).toBeInTheDocument();
  });

  it("has no Next on an exact last page", () => {
    serve(25);
    renderList();
    expect(screen.getByRole("button", { name: "Next" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText("1–25 of 25")).toBeInTheDocument();
  });

  it("adds, removes and offers evidence per row, by partner name", () => {
    serve(3);
    const props = renderList({ addedIds: new Set(["partner-2"]), isDrawn: (p) => p.entity_id === "partner-3" });
    fireEvent.click(screen.getByRole("button", { name: "Add to graph Partner 1" }));
    expect(props.onAdd).toHaveBeenCalledWith(expect.objectContaining({ entity_id: "partner-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove Partner 2" }));
    expect(props.onRemove).toHaveBeenCalledWith(expect.objectContaining({ entity_id: "partner-2" }));
    expect(screen.queryByRole("button", { name: "Add to graph Partner 2" })).not.toBeInTheDocument();
    const drawn = screen.getAllByRole("row")[3]!;
    expect(drawn).toHaveTextContent("In graph");
    expect(within(drawn).queryByRole("button", { name: /Add to graph/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show evidence for Entity A and Partner 1" }));
    expect(props.onShowEvidence).toHaveBeenCalledWith(SEED, "partner-1");
  });

  it("opens evidence from the keyboard", async () => {
    serve(1);
    const props = renderList();
    screen.getByRole("button", { name: "Show evidence for Entity A and Partner 1" }).focus();
    await userEvent.keyboard("{Enter}");
    expect(props.onShowEvidence).toHaveBeenCalledWith(SEED, "partner-1");
  });

  it("omits Show evidence when nothing handles it", () => {
    serve(1);
    renderList({ onShowEvidence: undefined });
    expect(screen.queryByRole("button", { name: /Show evidence/ })).not.toBeInTheDocument();
  });

  it("says so when there are none", () => {
    serve(0);
    renderList();
    expect(screen.getByRole("status")).toHaveTextContent("No transcript partners match these settings.");
  });

  it("shows loading and error states", () => {
    partnersHook.mockReturnValue({ page: undefined, isLoading: true, isError: false, refetch: vi.fn() });
    const { unmount } = render(
      <ProximityPartnerList
        entityId={SEED}
        entityName="Entity A"
        settings={DEFAULT_PROXIMITY_REQUEST}
        addedIds={new Set()}
        isDrawn={() => false}
        onAdd={vi.fn()}
        onRemove={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Loading transcript partners…");
    unmount();

    const refetch = vi.fn();
    partnersHook.mockReturnValue({ page: undefined, isLoading: false, isError: true, refetch });
    renderList();
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load the transcript partners.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("closes", () => {
    serve(1);
    const props = renderList();
    fireEvent.click(screen.getByRole("button", { name: "Close list" }));
    expect(props.onClose).toHaveBeenCalled();
  });
});
