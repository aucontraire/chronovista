import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { SharedPartner, SharedPartnerPage } from "../../../api/graph";
import { SharedPartnerList } from "../SharedPartnerList";
import { A_ID, B_ID, proximityEdgeFixture, proximitySummaryFixture, sharedPartnerFixture } from "./fixtures";

const sharedHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => sharedHook(...args),
}));

function pageOf(total: number, offset: number, row: (i: number) => SharedPartner = sharedPartnerFixture): SharedPartnerPage {
  const items = Array.from({ length: Math.max(0, Math.min(25, total - offset)) }, (_, k) => row(offset + k));
  return {
    summary: { seeds: [A_ID, B_ID], total, shown: Math.min(total, 60), layers: ["verified"], unavailable_layers: [], proximity: [] },
    items,
    limit: 25,
    offset,
  };
}

function serve(total: number, row?: (i: number) => SharedPartner) {
  sharedHook.mockImplementation((args: { offset?: number }) => { const offset = args.offset ?? 0; return ({
    page: pageOf(total, offset, row),
    isLoading: false,
    isPlaceholderData: false,
    isError: false,
    refetch: vi.fn(),
  }); });
}

function renderList(overrides: Partial<React.ComponentProps<typeof SharedPartnerList>> = {}) {
  const props: React.ComponentProps<typeof SharedPartnerList> = {
    seeds: [A_ID, B_ID],
    seedNames: ["Seed A", "Seed B"],
    edgeTypes: ["verified", "proximity"],
    maxCategorySize: 500,
    settings: DEFAULT_PROXIMITY_REQUEST,
    first: undefined,
    addedKeys: new Set<string>(),
    isDrawn: () => false,
    isOutside: () => false,
    onAdd: vi.fn(),
    onRemove: vi.fn(),
    onShowEvidence: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
  const view = render(<SharedPartnerList {...props} />);
  return { props, ...view };
}

describe("SharedPartnerList paging", () => {
  beforeEach(() => {
    sharedHook.mockReset();
  });

  it("pages by 25 in the server's order, and asks the hook for the page it shows", () => {
    serve(60);
    renderList();
    const rows = screen.getAllByTestId("shared-partner-row");
    expect(rows).toHaveLength(25);
    expect(rows[0]).toHaveTextContent("Partner 0");
    expect(rows[24]).toHaveTextContent("Partner 24");
    expect(screen.getByText("1–25 of 60")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(sharedHook).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 25 }));
    expect(screen.getAllByTestId("shared-partner-row")[0]).toHaveTextContent("Partner 25");
    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(screen.getAllByTestId("shared-partner-row")[0]).toHaveTextContent("Partner 0");
  });

  it("passes the neighbourhood's first partners on, so a page they cover is not read again", () => {
    serve(2);
    const first = { summary: pageOf(2, 0).summary, items: pageOf(2, 0).items };
    renderList({ first });
    expect(sharedHook).toHaveBeenCalledWith(expect.objectContaining({ first }));
  });

  it("keeps the previous page with 'Loading shared partners…' while the next one loads", () => {
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: true, isError: false, refetch: vi.fn() });
    renderList();
    expect(screen.getByText("Loading shared partners…")).toBeInTheDocument();
    expect(screen.getAllByTestId("shared-partner-row")).toHaveLength(25);
  });

  it("shows the error and Retry for a page that failed, keeping the last page on screen", () => {
    const refetch = vi.fn();
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: false, isError: false, refetch });
    const { rerender, props } = renderList();
    sharedHook.mockReturnValue({ page: undefined, isLoading: false, isPlaceholderData: false, isError: true, refetch });
    rerender(<SharedPartnerList {...props} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load the shared partners.");
    expect(screen.getAllByTestId("shared-partner-row")).toHaveLength(25);
    fireEvent.click(within(screen.getByRole("alert")).getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalled();
    // The failure never reaches the graph: the list reports nothing upward.
    expect(props.onAdd).not.toHaveBeenCalled();
    expect(props.onRemove).not.toHaveBeenCalled();
  });

  it("announces loading through one persistent live region whose text changes", () => {
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: false, isError: false, refetch: vi.fn() });
    const { rerender, props } = renderList();
    const region = screen.getByTestId("shared-list-status");
    expect(region).toHaveAttribute("role", "status");
    expect(region).toBeEmptyDOMElement();
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: true, isError: false, refetch: vi.fn() });
    rerender(<SharedPartnerList {...props} />);
    expect(screen.getByTestId("shared-list-status")).toBe(region);
    expect(region).toHaveTextContent("Loading shared partners…");
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: false, isError: false, refetch: vi.fn() });
    rerender(<SharedPartnerList {...props} />);
    expect(region).toBeEmptyDOMElement();
  });

  it("does not offer Add on rows left over from other settings while the current page is missing", () => {
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: false, isError: false, refetch: vi.fn() });
    const { rerender, props } = renderList();
    sharedHook.mockReturnValue({ page: undefined, isLoading: false, isPlaceholderData: false, isError: true, refetch: vi.fn() });
    rerender(<SharedPartnerList {...props} />);
    const add = screen.getAllByRole("button", { name: /^Add to graph/ })[0]!;
    expect(add).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(add);
    expect(props.onAdd).not.toHaveBeenCalled();
    sharedHook.mockReturnValue({ page: pageOf(60, 0), isLoading: false, isPlaceholderData: true, isError: false, refetch: vi.fn() });
    rerender(<SharedPartnerList {...props} />);
    expect(screen.getAllByRole("button", { name: /^Add to graph/ })[0]).toHaveAttribute("aria-disabled", "true");
  });

  it("waits for the neighbourhood's first partners rather than reading page one when told to", () => {
    serve(2);
    renderList({ awaitingFirst: true });
    expect(sharedHook).toHaveBeenCalledWith(expect.objectContaining({ awaitingFirst: true }));
  });

  it("moves to the last page when the count drops below the page's start, and stays when the page still exists", () => {
    sharedHook.mockImplementation(({ offset = 0 }: { offset?: number }) => ({
      page: pageOf(60, offset),
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    }));
    const { rerender, props } = renderList();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(screen.getByText("51–60 of 60")).toBeInTheDocument();
    // 55 partners: page three (offset 50) still exists, so it stays.
    sharedHook.mockImplementation(({ offset = 0 }: { offset?: number }) => ({
      page: pageOf(55, offset),
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    }));
    rerender(<SharedPartnerList {...props} />);
    expect(screen.getByText("51–55 of 55")).toBeInTheDocument();
    // 30 partners: offset 50 is gone, so the list goes to the last page (offset 25).
    sharedHook.mockImplementation(({ offset = 0 }: { offset?: number }) => ({
      page: pageOf(30, offset),
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    }));
    rerender(<SharedPartnerList {...props} />);
    expect(screen.getByText("26–30 of 30")).toBeInTheDocument();
  });
});

describe("SharedPartnerList rows and actions", () => {
  beforeEach(() => {
    sharedHook.mockReset();
  });

  it("marks a row whose transcript side is updating", () => {
    serve(2, (i) =>
      sharedPartnerFixture(i, {
        to_b: { seed_entity_id: B_ID, edges: [proximityEdgeFixture("key-b", `key-p${i}`, { updating: i === 0 })] },
      }),
    );
    renderList();
    const rows = screen.getAllByTestId("shared-partner-row");
    expect(rows[0]).toHaveTextContent("Updating");
    expect(rows[1]).not.toHaveTextContent("Updating");
  });

  it("hands the add its rank: the page's offset plus the row's index", () => {
    serve(60);
    const { props } = renderList();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    const rows = screen.getAllByTestId("shared-partner-row");
    fireEvent.click(within(rows[2]!).getByRole("button", { name: /^Add/ }));
    expect(props.onAdd).toHaveBeenCalledWith(expect.objectContaining({ node_key: "key-p27" }), 27);
  });

  it("offers Add for an undrawn partner, In graph for a drawn one, and Remove for one added from here", () => {
    serve(3);
    const { props } = renderList({
      isDrawn: (row) => row.node_key === "key-p1",
      addedKeys: new Set(["key-p2"]),
    });
    const rows = screen.getAllByTestId("shared-partner-row");
    fireEvent.click(within(rows[0]!).getByRole("button", { name: /^Add/ }));
    expect(props.onAdd).toHaveBeenCalledWith(expect.objectContaining({ node_key: "key-p0" }), 0);
    expect(within(rows[1]!).getByText("In graph")).toBeInTheDocument();
    expect(within(rows[1]!).queryByRole("button", { name: /^Add/ })).not.toBeInTheDocument();
    fireEvent.click(within(rows[2]!).getByRole("button", { name: /^Remove/ }));
    expect(props.onRemove).toHaveBeenCalledWith(expect.objectContaining({ node_key: "key-p2" }));
  });

  it("marks an added partner the current settings no longer connect to both seeds", () => {
    serve(2);
    renderList({ addedKeys: new Set(["key-p0", "key-p1"]), isOutside: (row) => row.node_key === "key-p1" });
    const rows = screen.getAllByTestId("shared-partner-row");
    expect(rows[0]).not.toHaveTextContent("outside current settings");
    expect(rows[1]).toHaveTextContent("outside current settings");
  });

  it("says so when no partner is shared", () => {
    serve(0);
    renderList();
    expect(screen.getByText("No partners shared by both.")).toBeInTheDocument();
  });

  it("closes", () => {
    serve(1);
    const { props } = renderList();
    fireEvent.click(screen.getByRole("button", { name: "Close list" }));
    expect(props.onClose).toHaveBeenCalled();
  });
});

// Keep the summary helper referenced: pending state lives on the summary the hook returns.
void proximitySummaryFixture;
