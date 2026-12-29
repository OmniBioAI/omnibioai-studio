import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// PluginPage's own gate on the sample panel, with the descriptor check taken out of the way:
// loadPluginDescriptor here hands the page whatever it is given. The check drops a malformed
// sample before this point; this is the second line, for a descriptor that did not come through it.
const { loadPluginDescriptor } = vi.hoisted(() => ({ loadPluginDescriptor: vi.fn() }));
vi.mock("../../src/ui/lib/pluginApi", async importOriginal => ({ ...(await importOriginal()), loadPluginDescriptor }));

import PluginPage from "../../src/ui/pages/PluginPage";

const sample = {
  available: true, reason: null, code: null, label: "Bundled sample", description: "Synthetic inputs.",
  provenance: "synthetic", licence: "Synthetic", runtime_restrictions: [], synthetic_fixture: false,
  requires: { gpu: false, network: false }, total_bytes: 10, inputs: {}, params: {},
};
const page = extra => ({
  schema_version: 1,
  plugin: { slug: "gate_check", name: "Gate check", version: "1", description: "", category: "ml" },
  renderer: "query", native_supported: true,
  inputs: [{ id: "term", component: "text", label: "Term", description: "Search", required: false, format: "text" }],
  outputs: [], capabilities: { query: true }, endpoints: { query: "/plugins/gate_check/api/ui-query/" },
  result: { presentation: "table", rows_path: "results", columns: [{ key: "id", label: "ID" }] },
  ...extra,
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("the sample panel's own gate", () => {
  it("shows the panel for a well-formed sample", async () => {
    loadPluginDescriptor.mockResolvedValue(page({ sample }));
    render(<PluginPage slug="gate_check" label="Gate check" onBack={() => {}} runnable />);
    expect(await screen.findByRole("button", { name: "Run sample" })).toBeInTheDocument();
  });

  it("does not render a sample that never went through the check", async () => {
    const { runtime_restrictions, ...unchecked } = sample;
    loadPluginDescriptor.mockResolvedValue(page({ sample: unchecked }));
    render(<PluginPage slug="gate_check" label="Gate check" onBack={() => {}} runnable />);
    expect(await screen.findByRole("button", { name: "Search" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run sample" })).toBeNull();
  });
});
