import React, { useState } from "react";
import { render, screen, within, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Workbench, { RUNNABLE_TOOLTIP, RunnableBadge } from "../../src/ui/pages/Workbench";
import { validateCatalog } from "../../src/ui/lib/workbenchApi";

// Two runnable plugins and one not, across two categories, so the counts and the filter have
// something to distinguish.
const CATALOG = {
  schema_version: 1, total_count: 3, runnable_total: 2, categories: [
    { key: "analysis", title: "Analysis", count: 2, runnable_count: 1, plugins: [
      { slug: "rna", title: "RNA Analysis", description: "Transcript processing", version: "2.0",
        category: "analysis", launch_path: "/plugins/rna/", runnable: true },
      { slug: "qc", title: "Quality Control", description: "Read checks", version: "1.0",
        category: "analysis", launch_path: "/plugins/qc/", runnable: false },
    ] },
    { key: "utilities", title: "Utilities", count: 1, runnable_count: 1, plugins: [
      { slug: "conv", title: "Converter", description: "Format conversion", version: "1.2",
        category: "utilities", launch_path: "/plugins/conv/", runnable: true },
    ] },
  ],
};

const response = (body = CATALOG) => ({ ok: true, json: async () => structuredClone(body) });

function Harness({ onOpen = vi.fn(), initial = {}, view = "all" }) {
  const [state, setState] = useState({ query: "", category: "__all__", focusSlug: null, ...initial });
  return <Workbench state={state} onStateChange={setState} onOpen={onOpen} view={view} />;
}

const card = name => screen.getByRole("button", { name: `Open ${name}` }).closest(".native-workbench-card");

beforeEach(() => vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response())));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Runnable badge", () => {
  it("marks a runnable plugin and leaves the others unmarked", async () => {
    render(<Harness />);
    expect(await screen.findByRole("button", { name: "Open RNA Analysis" })).toBeInTheDocument();
    expect(within(card("RNA Analysis")).getByText("Runnable")).toBeInTheDocument();
    expect(within(card("Converter")).getByText("Runnable")).toBeInTheDocument();
    expect(within(card("Quality Control")).queryByText("Runnable")).toBeNull();
  });

  it("explains itself in the same words on hover and to a screen reader", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    const badge = within(card("RNA Analysis")).getByText("Runnable").closest(".native-runnable-badge");
    expect(badge).toHaveAttribute("title", RUNNABLE_TOOLTIP);
    expect(badge).toHaveTextContent(RUNNABLE_TOOLTIP);
    expect(RUNNABLE_TOOLTIP).toBe("Verified with a sample run in this release");
  });

  it("shows nothing when the plugin carries no flag", () => {
    const { container } = render(<RunnableBadge plugin={{ slug: "x" }} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("Plugin card metadata", () => {
  // A plugin's `version` is a manifest field, the same string on nearly every plugin, and it is not the
  // version of anything a reader can compare it to. The card shows the category and whether a sample run
  // verified the plugin; the number is left out rather than offered as a release.
  it("does not show the manifest version on a card", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    expect(within(card("RNA Analysis")).queryByText("v2.0")).toBeNull();
    expect(within(card("Converter")).queryByText("v1.2")).toBeNull();
    expect(screen.queryByText(/^v\d/)).toBeNull();
  });

  it("still shows the category and the runnable badge", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    expect(within(card("RNA Analysis")).getByText("analysis")).toBeInTheDocument();
    expect(within(card("RNA Analysis")).getByText("Runnable")).toBeInTheDocument();
  });
});

describe("Runnable only filter", () => {
  it("is offered with the number of runnable applications", async () => {
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    const filter = screen.getByRole("checkbox", { name: /Runnable only/ });
    expect(filter).not.toBeChecked();
    expect(filter.closest("label")).toHaveTextContent("2");
  });

  it("hides the plugins without a verified sample run, and brings them back", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await screen.findByRole("button", { name: "Open Quality Control" });

    await user.click(screen.getByRole("checkbox", { name: /Runnable only/ }));
    expect(screen.queryByRole("button", { name: "Open Quality Control" })).toBeNull();
    expect(screen.getByRole("button", { name: "Open RNA Analysis" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open Converter" })).toBeInTheDocument();

    await user.click(screen.getByRole("checkbox", { name: /Runnable only/ }));
    expect(screen.getByRole("button", { name: "Open Quality Control" })).toBeInTheDocument();
  });

  it("counts only what the filter leaves, and says so", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    await user.click(screen.getByRole("checkbox", { name: /Runnable only/ }));
    expect(screen.getByRole("status")).toHaveTextContent("Showing 2 of 3");
  });

  it("works together with the search box", async () => {
    const user = userEvent.setup();
    render(<Harness initial={{ query: "Converter" }} />);
    await screen.findByRole("button", { name: "Open Converter" });
    await user.click(screen.getByRole("checkbox", { name: /Runnable only/ }));
    expect(screen.getByRole("button", { name: "Open Converter" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open RNA Analysis" })).toBeNull();
  });

  it("says why the page is empty when nothing is runnable", async () => {
    const user = userEvent.setup();
    const none = structuredClone(CATALOG);
    none.runnable_total = 0;
    none.categories.forEach(category => {
      category.runnable_count = 0;
      category.plugins.forEach(plugin => { plugin.runnable = false; });
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(none)));
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    await user.click(screen.getByRole("checkbox", { name: /Runnable only/ }));
    expect(screen.getByText("No applications have a verified sample run in this release.")).toBeInTheDocument();
  });
});

describe("a catalog without the field", () => {
  // An older Workbench sends no runnable key at all. The catalog must render exactly as before:
  // no badge, no filter count, no error.
  const legacy = () => {
    const data = structuredClone(CATALOG);
    delete data.runnable_total;
    data.categories.forEach(category => {
      delete category.runnable_count;
      category.plugins.forEach(plugin => { delete plugin.runnable; });
    });
    return data;
  };

  it("validates, with every plugin read as not runnable", () => {
    const data = validateCatalog(legacy());
    expect(data.runnable_total).toBe(0);
    expect(data.categories.map(category => category.runnable_count)).toEqual([0, 0]);
    expect(data.categories.flatMap(category => category.plugins).every(p => p.runnable === false)).toBe(true);
  });

  it("renders the catalog with no badge and no error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(legacy())));
    render(<Harness />);
    await screen.findByRole("button", { name: "Open RNA Analysis" });
    expect(screen.queryByText("Runnable")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("checkbox", { name: /Runnable only/ }).closest("label")).toHaveTextContent("0");
  });

  it("reads anything other than true as not runnable", () => {
    const odd = structuredClone(CATALOG);
    odd.categories[0].plugins[0].runnable = "yes";
    odd.categories[0].plugins[1].runnable = null;
    odd.categories[1].plugins[0].runnable = 1;
    delete odd.runnable_total;
    odd.categories.forEach(category => { delete category.runnable_count; });
    const data = validateCatalog(odd);
    expect(data.categories.flatMap(category => category.plugins).map(p => p.runnable)).toEqual([false, false, false]);
    expect(data.runnable_total).toBe(0);
  });

  it("prefers the cards over a count that disagrees with them", () => {
    const wrong = structuredClone(CATALOG);
    wrong.runnable_total = 99;
    wrong.categories[0].runnable_count = 42;
    const data = validateCatalog(wrong);
    expect(data.runnable_total).toBe(2);
    expect(data.categories[0].runnable_count).toBe(1);
  });
});
