/**
 * Tests for useRevertPreview (Feature 125, FR-008).
 */
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";

import { apiFetch } from "../../api/config";
import { useRevertPreview } from "../useRevertPreview";

vi.mock("../../api/config", () => ({
  apiFetch: vi.fn(),
}));

const mockedApiFetch = vi.mocked(apiFetch);

function wrapper({ children }: { children: React.ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return React.createElement(QueryClientProvider, { client }, children);
}

describe("useRevertPreview", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("does not fetch while disabled (confirmation closed)", () => {
    renderHook(() => useRevertPreview("vid-alpha", "en", 7, { enabled: false }), { wrapper });

    expect(mockedApiFetch).not.toHaveBeenCalled();
  });

  it("fetches the revert-preview route when enabled", async () => {
    mockedApiFetch.mockResolvedValueOnce({ data: { target: "original", text: "alpha" } });

    const { result } = renderHook(
      () => useRevertPreview("vid-alpha", "en-US", 7, { enabled: true }),
      { wrapper }
    );

    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(mockedApiFetch).toHaveBeenCalledWith(
      "/videos/vid-alpha/transcript/segments/7/corrections/revert-preview?language_code=en-US"
    );
    expect(result.current.data?.data.target).toBe("original");
  });

  it("surfaces a failed preview as an error without retrying", async () => {
    mockedApiFetch.mockRejectedValueOnce({ type: "server", message: "x", status: 500 });

    const { result } = renderHook(
      () => useRevertPreview("vid-alpha", "en", 7, { enabled: true }),
      { wrapper }
    );

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(mockedApiFetch).toHaveBeenCalledTimes(1);
  });
});
