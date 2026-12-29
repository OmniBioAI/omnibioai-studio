import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import PluginPage from "../../src/ui/pages/PluginPage";
import { validatePluginDescriptor } from "../../src/ui/lib/pluginApi";

// An application whose query page can also run the application's own bundled sample. The section
// is optional and additive: without it the page is exactly what it was.
//
// Every page below is rendered the way Studio renders it: PluginPage loads the descriptor, checks
// it, and picks the renderer with resolveWorkbenchRenderer. Only fetch is stubbed. Rendering
// QueryRenderer directly would skip that lookup, and with it every application whose query page
// is its own renderer.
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

function queryDescriptor(slug, overrides = {}) {
  return {
    schema_version: 2,
    plugin: { slug, name: `Application ${slug}`, version: "1", description: "", category: "ml" },
    renderer: "query",
    native_supported: true,
    inputs: [{ id: "term", component: "text", label: "Term", description: "Search", required: false, format: "text" }],
    outputs: [],
    capabilities: { query: true },
    endpoints: { query: `/plugins/${slug}/api/ui-query/` },
    result: { presentation: "table", rows_path: "results", row_key: "id", columns: [{ key: "id", label: "ID" }] },
    ...overrides,
  };
}

// A query application with no page of its own, so the lookup falls through to QueryRenderer.
const GENERIC = "query_sample_generic";
const descriptor = queryDescriptor(GENERIC);
const withSample = { ...descriptor, sample };

// The shape the real query applications use: schema 2 in operations mode -- a list of operations
// and a default, with each operation's inputs and result inside it, and no top-level inputs or
// result. Same top-level keys as theirs; synthetic values.
function operationsDescriptor(slug, overrides = {}) {
  return {
    schema_version: 2,
    plugin: { slug, name: `Application ${slug}`, version: "1", description: "", category: "ml" },
    renderer: "query",
    native_supported: true,
    outputs: [],
    capabilities: { query: true },
    endpoints: { query: `/plugins/${slug}/api/ui-query/` },
    operations: [
      {
        id: "search", label: "Search",
        inputs: [{ id: "term", component: "text", format: "text", label: "Term", description: "Search", required: false }],
        result: { presentation: "table", rows_path: "results", row_key: "id", columns: [{ key: "id", label: "ID" }] },
      },
      {
        id: "lookup", label: "Lookup",
        inputs: [{ id: "accession", component: "text", format: "text", label: "Accession", description: "Lookup", required: true }],
        result: { presentation: "table", rows_path: "results", row_key: "id", columns: [{ key: "id", label: "ID" }] },
      },
    ],
    default_operation: "search",
    ...overrides,
  };
}

// The query applications that ship a runnable sample today. Each resolves to a renderer of its own
// (by slug) rather than to QueryRenderer, except multiqc_wrapper, whose page wraps QueryRenderer.
const SAMPLE_APPLICATIONS = ["bio_agent", "drug_target_intelligence", "histopathology_cv", "multiqc_wrapper"];

// Serves the descriptor to PluginPage, answers the sample route with `sampleResponse`, the query
// route with `queryResponse`, and anything a renderer asks for on its own with an empty success.
function serve(served, { sampleResponse, queryResponse } = {}) {
  fetch.mockImplementation(async (url, options = {}) => {
    const path = String(url);
    if (path.includes("/api/ui-schema/")) return new Response(JSON.stringify(served), { status: 200 });
    if (path.includes("/api/ui-sample/") && options.method === "POST") {
      return sampleResponse ?? { ok: true, json: async () => ({ run_id: "abc123" }) };
    }
    if (path.includes("/api/ui-query/") && queryResponse) return queryResponse;
    return new Response("{}", { status: 200 });
  });
}

function sampleCalls() {
  return fetch.mock.calls.filter(([url, options]) => String(url).includes("/api/ui-sample/") && options?.method === "POST");
}

async function openPage(served, slug = served.plugin.slug, props = {}) {
  render(<PluginPage slug={slug} label={slug} onBack={() => {}} runnable {...props} />);
  await screen.findByText(served.plugin.name);
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  document.cookie = "csrftoken=token-value";
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Run sample on a query application's page", () => {
  for (const slug of SAMPLE_APPLICATIONS) {
    it(`offers it once on ${slug}'s own page, and runs that application's sample`, async () => {
      const served = operationsDescriptor(slug, { sample });
      serve(served);
      await openPage(served);
      const buttons = screen.getAllByRole("button", { name: "Run sample" });
      expect(buttons).toHaveLength(1);
      expect(buttons[0]).toBeEnabled();
      fireEvent.click(buttons[0]);
      await waitFor(() => expect(sampleCalls()).toHaveLength(1));
      expect(sampleCalls()[0][0]).toContain(`/plugins/${slug}/api/ui-sample/`);
    });
  }

  it("offers it once on an operations-mode query page with no renderer of its own", async () => {
    const served = operationsDescriptor(GENERIC, { sample });
    serve(served);
    await openPage(served);
    expect(screen.getAllByRole("button", { name: "Run sample" })).toHaveLength(1);
    expect(screen.getByLabelText(/Operation/)).toBeInTheDocument();
  });

  it("offers it once on a query page with no renderer of its own", async () => {
    serve(withSample);
    await openPage(withSample);
    expect(screen.getAllByRole("button", { name: "Run sample" })).toHaveLength(1);
    expect(screen.getByText(/Synthetic inputs shipped with this application\./)).toBeInTheDocument();
  });

  it("offers nothing when the descriptor carries no sample section", async () => {
    serve(descriptor);
    await openPage(descriptor);
    expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run sample" })).toBeNull();
    expect(screen.queryByText("Sample run")).toBeNull();
  });

  it("leaves a run form's sample to the form's own panel", async () => {
    const runForm = {
      schema_version: 1,
      plugin: { slug: "pilot", name: "Pilot", version: "1", description: "desc", category: "analysis" },
      renderer: "async_analysis",
      native_supported: true,
      inputs: [{ id: "input_file", label: "Input File", description: "TSV", required: true, format: "tsv", component: "file", multiple: false, accept: ".tsv" }],
      outputs: [{ id: "output", label: "Output", description: "artifact", format: "tsv" }],
      capabilities: { submit: true, status: true, logs: true, artifacts: true, downloads: true },
      endpoints: {
        submit: "/plugins/pilot/api/run/",
        status: "/plugins/pilot/api/status/{run_id}/",
        logs: "/plugins/pilot/api/log/{run_id}/",
        artifacts: "/plugins/pilot/api/artifacts/{run_id}/",
        download: "/plugins/pilot/api/ui-artifacts/{run_id}/{artifact_id}/download/",
      },
      artifacts: { presentation: "list", max_items: 100 },
      sample: { ...sample, inputs: { input_file: { format: "tsv", file_names: ["table.tsv"], file_count: 1, bytes: 2048, pasteable: false } }, params: {} },
    };
    serve(runForm);
    await openPage(runForm);
    expect(screen.getByRole("region", { name: "Sample data" })).toBeInTheDocument();
    expect(screen.queryByText("Sample run")).toBeNull();
  });

  it("offers nothing on a past run's page", async () => {
    serve(withSample);
    render(<PluginPage slug={GENERIC} label={GENERIC} onBack={() => {}} runnable initialRunId="run-1" />);
    await screen.findByText(withSample.plugin.name);
    expect(screen.queryByRole("button", { name: "Run sample" })).toBeNull();
  });

  it("keeps the query page: the form and its results survive a sample run", async () => {
    serve(withSample, { queryResponse: { ok: true, json: async () => ({ results: [{ id: "row-1" }] }) } });
    await openPage(withSample);

    fireEvent.change(screen.getByLabelText(/Term/), { target: { value: "kidney" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(screen.getByText("row-1")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(screen.getByText("abc123")).toBeInTheDocument());

    // The point of the whole feature: nothing was replaced.
    expect(screen.getByText("row-1")).toBeInTheDocument();
    expect(screen.getByLabelText(/Term/)).toHaveValue("kidney");
    expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
  });

  it("posts to the application's own sample route with the CSRF token", async () => {
    serve(withSample);
    await openPage(withSample);
    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(sampleCalls()).toHaveLength(1));

    const [url, options] = sampleCalls()[0];
    expect(url).toContain(`/plugins/${GENERIC}/api/ui-sample/`);
    expect(options.method).toBe("POST");
    expect(options.headers["X-CSRFToken"]).toBe("token-value");
    expect(options.credentials).toBe("same-origin");
    expect(options.body).toBeUndefined();
  });

  it("disables the action and states the reason when the sample cannot run", async () => {
    const blocked = { ...descriptor, sample: { ...sample, available: false, reason: "Sign in to run the sample.", code: "unauthenticated" } };
    serve(blocked);
    await openPage(blocked);
    const button = screen.getByRole("button", { name: "Run sample" });
    expect(button).toBeDisabled();
    expect(screen.getByText("Sign in to run the sample.")).toBeInTheDocument();
    expect(button).toHaveAttribute("aria-describedby");
  });

  it("reports a refusal without taking the query page down", async () => {
    serve(withSample, { sampleResponse: { ok: false, status: 429, json: async () => ({ error: "Too many sample runs; try again later." }) } });
    await openPage(withSample);
    fireEvent.click(screen.getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(screen.getByText(/Too many sample runs/)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
  });

  it("reports a response with no run id rather than claiming a run started", async () => {
    serve(withSample, { sampleResponse: { ok: true, json: async () => ({}) } });
    await openPage(withSample);
    const panel = screen.getByText("Sample run").closest(".plugin-page-sample");
    fireEvent.click(within(panel).getByRole("button", { name: "Run sample" }));
    await waitFor(() => expect(within(panel).getByRole("alert")).toBeInTheDocument());
    expect(within(panel).queryByRole("status")).toBeNull();
  });
});

describe("the sample section on a query descriptor", () => {
  it("is accepted beside the query contract", () => {
    const parsed = validatePluginDescriptor(structuredClone(withSample), GENERIC);
    expect(parsed.sample.available).toBe(true);
  });

  it("does not require the sample ids to be the query's fields", () => {
    // The sample's ids are the RUN's inputs and parameters; the query page's fields are its own.
    // On a run form the two must match, because the panel fills the form in. Here nothing is
    // filled in, so a sample naming image_path and mode is valid on a page whose only field is
    // "term" -- which is exactly the descriptor above.
    const parsed = validatePluginDescriptor(structuredClone(withSample), GENERIC);
    expect(Object.keys(parsed.sample.inputs)).toEqual(["image_path"]);
    expect(Object.keys(parsed.sample.params)).toEqual(["mode"]);
  });

  it("is dropped, not thrown, when it is malformed", () => {
    const broken = { ...descriptor, sample: { available: "yes" } };
    const parsed = validatePluginDescriptor(structuredClone(broken), GENERIC);
    expect(parsed.sample).toBeUndefined();
    // The query contract itself is untouched, so the page still renders.
    expect(parsed.result.rows_path).toBe("results");
  });

  it("still refuses a descriptor whose query contract is wrong", () => {
    const broken = { ...withSample, capabilities: { query: true, submit: true } };
    expect(() => validatePluginDescriptor(structuredClone(broken), GENERIC)).toThrow();
  });

  it("refuses an unknown top-level key, sample or not", () => {
    const broken = { ...withSample, run: { endpoint: `/plugins/${GENERIC}/api/run/` } };
    expect(() => validatePluginDescriptor(structuredClone(broken), GENERIC)).toThrow();
  });
});

// Every way validatePluginDescriptor can accept a descriptor, each with a sample section that is
// well-formed for it. A run form's sample has to name the form's own fields; the others need not.
const plugin = { slug: GENERIC, name: `Application ${GENERIC}`, version: "1", description: "", category: "ml" };
const runFormSample = {
  ...sample,
  inputs: { input_file: { format: "tsv", file_names: ["table.tsv"], file_count: 1, bytes: 2048, pasteable: false } },
  params: {},
};
const PATHS = {
  "schema 2, single query": { build: () => queryDescriptor(GENERIC), good: sample },
  "schema 2, operations": { build: () => operationsDescriptor(GENERIC), good: sample },
  "schema 1, query": {
    build: () => ({
      schema_version: 1, plugin, renderer: "query", native_supported: true,
      inputs: [{ id: "term", component: "text", label: "Term", description: "Search", required: false, format: "text" }],
      outputs: [],
      capabilities: { query: true },
      endpoints: { query: `/plugins/${GENERIC}/api/ui-query/` },
      result: { presentation: "table", rows_path: "results", columns: [{ key: "id", label: "ID" }] },
    }),
    good: sample,
  },
  "schema 1, not native": { build: () => ({ schema_version: 1, plugin, renderer: "query", native_supported: false }), good: sample },
  "schema 1, informational": {
    build: () => ({
      schema_version: 1, plugin, renderer: "informational", native_supported: true,
      inputs: [], outputs: [], capabilities: { read_only: true },
      content: { summary: "Read-only records.", sections: [] },
    }),
    good: sample,
  },
  "schema 1, run form": {
    build: () => ({
      schema_version: 1, plugin, renderer: "async_analysis", native_supported: true,
      inputs: [{ id: "input_file", label: "Input File", description: "TSV", required: true, format: "tsv", component: "file", multiple: false, accept: ".tsv" }],
      outputs: [{ id: "output", label: "Output", description: "artifact", format: "tsv" }],
      capabilities: { submit: true, status: true, logs: true, artifacts: true, downloads: true },
      endpoints: {
        submit: `/plugins/${GENERIC}/api/run/`,
        status: `/plugins/${GENERIC}/api/status/{run_id}/`,
        logs: `/plugins/${GENERIC}/api/log/{run_id}/`,
        artifacts: `/plugins/${GENERIC}/api/artifacts/{run_id}/`,
        download: `/plugins/${GENERIC}/api/ui-artifacts/{run_id}/{artifact_id}/download/`,
      },
    }),
    good: runFormSample,
  },
};

// The fields the sample panels read, each malformed on its own -- a bounded set, one case per
// field, plus the bounds of runtime_restrictions, whose items the panel renders one by one.
function without(good, key) { const copy = { ...good }; delete copy[key]; return copy; }
const MALFORMED = {
  available: good => ({ ...good, available: "yes" }),
  reason: good => ({ ...good, available: false, reason: null }),
  description: good => ({ ...good, description: 42 }),
  provenance: good => ({ ...good, provenance: {} }),
  licence: good => ({ ...good, licence: ["synthetic"] }),
  "total_bytes (not an integer)": good => ({ ...good, total_bytes: "1994" }),
  "total_bytes (negative)": good => ({ ...good, total_bytes: -5 }),
  "runtime_restrictions (missing)": good => without(good, "runtime_restrictions"),
  "runtime_restrictions (an item that is not text)": good => ({ ...good, runtime_restrictions: [{ x: 1 }] }),
  "runtime_restrictions (an item over 500 characters)": good => ({ ...good, runtime_restrictions: ["x".repeat(501)] }),
  "runtime_restrictions (more than 20 items)": good => ({ ...good, runtime_restrictions: Array.from({ length: 21 }, (_, i) => `r${i}`) }),
  "requires (missing)": good => without(good, "requires"),
  "requires (gpu not a boolean)": good => ({ ...good, requires: { gpu: "no", network: false } }),
};

describe("a malformed sample section is dropped on every path", () => {
  for (const [path, { build, good }] of Object.entries(PATHS)) {
    it(`keeps a well-formed one: ${path}`, () => {
      const parsed = validatePluginDescriptor({ ...build(), sample: structuredClone(good) }, GENERIC);
      expect(parsed.sample).toEqual(good);
    });
    for (const [field, bad] of Object.entries(MALFORMED)) {
      it(`drops it, and keeps the descriptor, when ${field} is malformed: ${path}`, () => {
        const parsed = validatePluginDescriptor({ ...build(), sample: structuredClone(bad(good)) }, GENERIC);
        expect(parsed.plugin.slug).toBe(GENERIC);
        expect(parsed).not.toHaveProperty("sample");
      });
    }
  }

  it("drops a run form's sample that names an input the form does not have", () => {
    const { build } = PATHS["schema 1, run form"];
    const parsed = validatePluginDescriptor({ ...build(), sample: structuredClone(sample) }, GENERIC);
    expect(parsed).not.toHaveProperty("sample");
  });

  // Through the page as well, on the query paths where the panel would otherwise render.
  for (const path of ["schema 1, query", "schema 2, single query", "schema 2, operations"]) {
    for (const [field, bad] of Object.entries(MALFORMED)) {
      it(`the page renders without a panel when ${field} is malformed: ${path}`, async () => {
        const served = { ...PATHS[path].build(), sample: bad(PATHS[path].good) };
        serve(served);
        render(<PluginPage slug={GENERIC} label={GENERIC} onBack={() => {}} runnable />);
        await waitFor(() => expect(fetch).toHaveBeenCalled());
        await waitFor(() => expect(screen.queryByText(/Loading plugin/)).toBeNull());
        expect(screen.getByRole("button", { name: "Search" })).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Run sample" })).toBeNull();
        expect(screen.queryByText("Sample run")).toBeNull();
      });
    }
  }
});

// A forbidden key is not a malformed section: it refuses the whole descriptor, on every path. The
// hostile-and-malformed cases are the ones that pin the order -- the forbidden-metadata check runs
// before a malformed sample is dropped. Were the sample dropped first, the key would go with it and
// the descriptor would be accepted.
describe("a forbidden key in the sample section refuses the whole descriptor", () => {
  for (const [path, { build, good }] of Object.entries(PATHS)) {
    it(`refuses a forbidden key in a well-formed sample: ${path}`, () => {
      expect(() => validatePluginDescriptor({ ...build(), sample: { ...structuredClone(good), token: "x" } }, GENERIC))
        .toThrow("Forbidden plugin metadata.");
    });
    it(`refuses a forbidden key nested inside the sample: ${path}`, () => {
      const nested = { ...structuredClone(good), requires: { gpu: false, network: false, api_key: "x" } };
      expect(() => validatePluginDescriptor({ ...build(), sample: nested }, GENERIC))
        .toThrow("Forbidden plugin metadata.");
    });
    it(`refuses a forbidden key that is also malformed, rather than dropping it: ${path}`, () => {
      expect(() => validatePluginDescriptor({ ...build(), sample: { available: "yes", secret: "x" } }, GENERIC))
        .toThrow("Forbidden plugin metadata.");
    });
  }
  it("refuses a forbidden key in a run form's sample that names an input the form does not have", () => {
    const { build } = PATHS["schema 1, run form"];
    expect(() => validatePluginDescriptor({ ...build(), sample: { ...structuredClone(sample), token: "x" } }, GENERIC))
      .toThrow("Forbidden plugin metadata.");
  });
});
