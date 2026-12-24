import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import QueryRenderer from "../../src/ui/components/workbench/QueryRenderer";
import { validatePluginDescriptor } from "../../src/ui/lib/pluginApi";

// An application whose query page can also run the application's own bundled sample. The section
// is optional and additive: without it the page is exactly what it was.
const sample = {
  available: true,
  reason: null,
  code: null,
  label: "Bundled sample",
  description: "Synthetic inputs shipped with this application.",
  provenance: "synthetic",
  licence: "Synthetic data generated in this repository",
  runtime_restrictions: [],
  synthetic_fixture: false,
  requires: { gpu: false, network: false },
  total_bytes: 1994,
  inputs: {
    image_path: { pasteable: false, format: "png", bytes: 1920, file_count: 1, file_names: ["tile.png"] },
  },
  params: { mode: "hypothesis" },
};

const descriptor = {
  schema_version: 2,
  plugin: { slug: "histopathology_cv", name: "Histopathology CV", version: "1", description: "", category: "ml" },
  renderer: "query",
  native_supported: true,
  inputs: [{ id: "term", component: "text", label: "Term", description: "Search", required: false, format: "text" }],
  outputs: [],
  capabilities: { query: true },
  endpoints: { query: "/plugins/histopathology_cv/api/ui-query/" },
  result: { presentation: "table", rows_path: "results", row_key: "id", columns: [{ key: "id", label: "ID" }] },
};

const withSample = { ...descriptor, sample };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  document.cookie = "csrftoken=token-value";
});
afterEach(() => vi.unstubAllGlobals());

describe("Run sample on a query page", () => {
  it("offers the action when the application ships a runnable sample", () => {
    render(<QueryRenderer descriptor={withSample} />);
    expect(screen.getByRole("button", { name: "Run sample" })).toBeEnabled();
    expect(screen.getByText(/Synthetic inputs shipped with this application\./)).toBeInTheDocument();
  });

  it("offers nothing when the descriptor carries no sample section", () => {
    render(<QueryRenderer descriptor={descriptor} />);
    expect(screen.queryByRole("button", { name: "Run sample" })).toBeNull();
    expect(screen.queryByText("Sample run")).toBeNull();
  });

  it("keeps the query page: the form and its results survive a sample run", async () => {
    fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ results: [{ id: "row-1" }] }) });
    render(<QueryRenderer descriptor={withSample} />);

    fireEvent.change(screen.getByLabelText(/Term/), { target: { value: "kidney" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(screen.getByText("row-1")).toBeInTheDocument());

    fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ run_id: "abc123", sample: true }) });
    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(screen.getByText("abc123")).toBeInTheDocument());

    // The point of the whole feature: nothing was replaced.
    expect(screen.getByText("row-1")).toBeInTheDocument();
    expect(screen.getByLabelText(/Term/)).toHaveValue("kidney");
    expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
  });

  it("posts to the application's own sample route with the CSRF token", async () => {
    fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ run_id: "abc123" }) });
    render(<QueryRenderer descriptor={withSample} />);
    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(fetch).toHaveBeenCalled());

    const [url, options] = fetch.mock.calls[0];
    expect(url).toContain("/plugins/histopathology_cv/api/ui-sample/");
    expect(options.method).toBe("POST");
    expect(options.headers["X-CSRFToken"]).toBe("token-value");
    expect(options.credentials).toBe("same-origin");
    expect(options.body).toBeUndefined();
  });

  it("disables the action and states the reason when the sample cannot run", () => {
    const blocked = {
      ...descriptor,
      sample: { ...sample, available: false, reason: "Sign in to run the sample.", code: "unauthenticated" },
    };
    render(<QueryRenderer descriptor={blocked} />);
    const button = screen.getByRole("button", { name: "Run sample" });
    expect(button).toBeDisabled();
    expect(screen.getByText("Sign in to run the sample.")).toBeInTheDocument();
    expect(button).toHaveAttribute("aria-describedby");
  });

  it("reports a refusal without taking the query page down", async () => {
    fetch.mockResolvedValueOnce({ ok: false, status: 429, json: async () => ({ error: "Too many sample runs; try again later." }) });
    render(<QueryRenderer descriptor={withSample} />);
    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/Too many sample runs/));
    expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
  });

  it("reports a response with no run id rather than claiming a run started", async () => {
    fetch.mockResolvedValueOnce({ ok: true, json: async () => ({}) });
    render(<QueryRenderer descriptor={withSample} />);
    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("the sample section on a query descriptor", () => {
  it("is accepted beside the query contract", () => {
    const parsed = validatePluginDescriptor(structuredClone(withSample), "histopathology_cv");
    expect(parsed.sample.available).toBe(true);
  });

  it("does not require the sample ids to be the query's fields", () => {
    // The sample's ids are the RUN's inputs and parameters; the query page's fields are its own.
    // On a run form the two must match, because the panel fills the form in. Here nothing is
    // filled in, so a sample naming image_path and mode is valid on a page whose only field is
    // "term" -- which is exactly the descriptor above.
    const parsed = validatePluginDescriptor(structuredClone(withSample), "histopathology_cv");
    expect(Object.keys(parsed.sample.inputs)).toEqual(["image_path"]);
    expect(Object.keys(parsed.sample.params)).toEqual(["mode"]);
  });

  it("is dropped, not thrown, when it is malformed", () => {
    const broken = { ...descriptor, sample: { available: "yes" } };
    const parsed = validatePluginDescriptor(structuredClone(broken), "histopathology_cv");
    expect(parsed.sample).toBeUndefined();
    // The query contract itself is untouched, so the page still renders.
    expect(parsed.result.rows_path).toBe("results");
  });

  it("still refuses a descriptor whose query contract is wrong", () => {
    const broken = { ...withSample, capabilities: { query: true, submit: true } };
    expect(() => validatePluginDescriptor(structuredClone(broken), "histopathology_cv")).toThrow();
  });

  it("refuses an unknown top-level key, sample or not", () => {
    const broken = { ...withSample, run: { endpoint: "/plugins/histopathology_cv/api/run/" } };
    expect(() => validatePluginDescriptor(structuredClone(broken), "histopathology_cv")).toThrow();
  });
});
