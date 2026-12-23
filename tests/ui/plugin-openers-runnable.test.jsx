import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// Both pages below open a plugin directly, with no catalog card behind them. The page is reduced to
// the one thing under test: the value of the runnable prop it was handed.
vi.mock("../../src/ui/pages/PluginPage", () => ({
  default: ({ slug, runnable }) => (
    <div data-testid="plugin-page" data-slug={slug} data-runnable={String(runnable)} />
  ),
}));
vi.mock("../../src/ui/components/biorepo/BioRepository", () => ({ default: () => <div>Biorepository</div> }));
vi.mock("../../src/ui/pages/ServiceViewer", () => ({ default: () => <div>Service viewer</div> }));
vi.mock("../../src/ui/lib/session", () => ({
  isElectron: () => false, getCurrentUser: vi.fn(), hasPermission: () => false,
}));

import DataHub from "../../src/ui/pages/DataHub";
import AIChatHub from "../../src/ui/pages/AIChatHub";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("openers without a catalog card", () => {
  it("the Data tabs state the flag, so the page does not look it up", () => {
    render(<DataHub />);
    const page = screen.getByTestId("plugin-page");
    // Explicitly false, never undefined: undefined is what makes the page ask the catalog.
    expect(page).toHaveAttribute("data-runnable", "false");
  });

  it("the agent panel states the flag, so the page does not look it up", () => {
    render(<AIChatHub initialMode="agent" onBack={vi.fn()} />);
    const page = screen.getByTestId("plugin-page");
    expect(page).toHaveAttribute("data-slug", "bio_agent");
    expect(page).toHaveAttribute("data-runnable", "false");
  });
});
