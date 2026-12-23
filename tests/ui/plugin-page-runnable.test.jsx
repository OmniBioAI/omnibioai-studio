import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { loadPluginDescriptor } = vi.hoisted(() => ({ loadPluginDescriptor: vi.fn() }));
const { loadWorkbenchCatalog } = vi.hoisted(() => ({ loadWorkbenchCatalog: vi.fn() }));
vi.mock("../../src/ui/lib/pluginApi", () => ({ loadPluginDescriptor }));
vi.mock("../../src/ui/lib/workbenchApi", async importOriginal => ({
  ...(await importOriginal()), loadWorkbenchCatalog,
}));
vi.mock("../../src/ui/components/workbench/rendererRegistry", () => ({
  resolveWorkbenchRenderer: () => () => <div data-testid="generic-runner">Native runner</div>,
}));

import PluginPage from "../../src/ui/pages/PluginPage";

const native = {
  schema_version: 1,
  plugin: { slug: "rna", name: "RNA Analysis", version: "2.0", description: "desc", category: "analysis" },
  renderer: "generic_runner", native_supported: true, inputs: [], outputs: [], endpoints: {},
};

const catalogWith = runnable => ({
  schema_version: 1, total_count: 1, runnable_total: runnable ? 1 : 0,
  categories: [{ key: "analysis", title: "Analysis", count: 1, runnable_count: runnable ? 1 : 0, plugins: [
    { slug: "rna", title: "RNA Analysis", description: "desc", version: "2.0", category: "analysis",
      launch_path: "/plugins/rna/", runnable },
  ] }],
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("Runnable badge on the plugin detail page", () => {
  it("shows the badge when the caller already knows, without asking the catalog", async () => {
    loadPluginDescriptor.mockResolvedValue(native);
    render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} runnable />);
    expect(await screen.findByText("Runnable")).toBeInTheDocument();
    expect(loadWorkbenchCatalog).not.toHaveBeenCalled();
  });

  it("shows no badge when the caller says the plugin is not runnable", async () => {
    loadPluginDescriptor.mockResolvedValue(native);
    render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} runnable={false} />);
    expect(await screen.findByTestId("generic-runner")).toBeInTheDocument();
    expect(screen.queryByText("Runnable")).toBeNull();
    expect(loadWorkbenchCatalog).not.toHaveBeenCalled();
  });

  it("asks the catalog for a direct link, and shows the badge it finds", async () => {
    loadPluginDescriptor.mockResolvedValue(native);
    loadWorkbenchCatalog.mockResolvedValue(catalogWith(true));
    render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} />);
    expect(await screen.findByText("Runnable")).toBeInTheDocument();
    expect(loadWorkbenchCatalog).toHaveBeenCalledOnce();
  });

  it("shows no badge when the catalog says the plugin is not runnable", async () => {
    loadPluginDescriptor.mockResolvedValue(native);
    loadWorkbenchCatalog.mockResolvedValue(catalogWith(false));
    render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} />);
    expect(await screen.findByTestId("generic-runner")).toBeInTheDocument();
    expect(screen.queryByText("Runnable")).toBeNull();
  });

  it("shows no badge, and no error, when the catalog cannot be reached", async () => {
    loadPluginDescriptor.mockResolvedValue(native);
    loadWorkbenchCatalog.mockRejectedValue(new Error("offline"));
    render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} />);
    expect(await screen.findByTestId("generic-runner")).toBeInTheDocument();
    expect(screen.queryByText("Runnable")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not ask the catalog while the plugin itself is failing to load", async () => {
    loadPluginDescriptor.mockRejectedValue(new Error("nope"));
    render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(loadWorkbenchCatalog).not.toHaveBeenCalled();
  });
});

describe("what makes the page ask the catalog", () => {
  it("only an undefined flag does; a stated one never does", async () => {
    loadPluginDescriptor.mockResolvedValue(native);
    loadWorkbenchCatalog.mockResolvedValue(catalogWith(true));

    const { rerender } = render(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} runnable={false} />);
    expect(await screen.findByTestId("generic-runner")).toBeInTheDocument();
    expect(loadWorkbenchCatalog).not.toHaveBeenCalled();

    rerender(<PluginPage slug="rna" label="RNA Analysis" onBack={vi.fn()} />);
    expect(await screen.findByText("Runnable")).toBeInTheDocument();
    expect(loadWorkbenchCatalog).toHaveBeenCalledOnce();
  });
});
