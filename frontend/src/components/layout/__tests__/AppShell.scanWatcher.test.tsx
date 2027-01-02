/**
 * AppShell follows running scans whichever page is open.
 */

import { render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { describe, it, expect, vi, afterEach } from "vitest";
import { AppShell } from "../AppShell";
import type { ScanJob } from "../../../api/entityMentions";
import { useScanStore } from "../../../stores/scanStore";
import { apiFetch } from "../../../api/config";

vi.mock("../../../api/config", () => ({
  apiFetch: vi.fn(),
  API_BASE_URL: "http://localhost:8765/api/v1",
  API_TIMEOUT: 10000,
  RECOVERY_TIMEOUT: 660000,
}));

vi.mock("../Header", () => ({
  Header: () => <div data-testid="mock-header">Header</div>,
}));

vi.mock("../Sidebar", () => ({
  Sidebar: () => <div data-testid="mock-sidebar">Sidebar</div>,
}));

const running: ScanJob = {
  job_id: "job-1",
  kind: "entity",
  target_id: "entity-a",
  status: "running",
  result: null,
  error: null,
  started_at: "2026-01-01T00:00:00Z",
  finished_at: null,
};

describe("AppShell - running scans", () => {
  afterEach(() => {
    useScanStore.setState({ running: {} });
  });

  it("follows a tracked scan until it finishes", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      data: { ...running, status: "failed", error: "Sample failure" },
    });
    useScanStore.getState().track(running);

    render(
      <QueryClientProvider client={new QueryClient()}>
        <BrowserRouter>
          <AppShell />
        </BrowserRouter>
      </QueryClientProvider>
    );

    await waitFor(() => expect(useScanStore.getState().running).toEqual({}));
  });
});
