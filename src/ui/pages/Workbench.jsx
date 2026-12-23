import React, { useEffect, useRef, useState } from "react";
import { Card, Input, Badge, Spinner, Button } from "@omnibioai/ui";
import { Panel, PanelHeader, PanelBody } from "../components/UI";
import { applicationUrl, legacyWorkbenchUrl, loadWorkbenchCatalog } from "../lib/workbenchApi";
import { safeErrorMessage } from "../lib/safeErrorMessage";
import WorkbenchBase from "../components/WorkbenchBase";
import OmniPage from "../components/OmniPage";

const INTEGRATION_CATEGORIES = new Set(["integration", "reference_db"]);
const OMICS_ANALYSIS_CATEGORIES = new Set([
  "analysis", "genomics", "epigenomics", "metabolomics", "single_cell",
  "proteomics", "spatial", "microbiome", "circrna",
]);
const APP_CATEGORY_VISUALS = {
  analysis: ["#5ad7c2", "◉"], chemoinformatics: ["#f2a65a", "⚗"], circrna: ["#df83d7", "⟳"],
  clinical: ["#ff7e8a", "✚"], crispr: ["#a9cf65", "✂"], dashboard: ["#62b6ff", "▥"],
  drug_discovery: ["#ff9a62", "✦"], epigenomics: ["#ad91ff", "◈"], genomics: ["#5ecbe8", "⌘"],
  metabolomics: ["#f2c45f", "⚛"], microbiome: ["#78d59a", "◌"], ml: ["#b18cff", "✧"],
  pipeline: ["#ff9e72", "⤳"], proteomics: ["#5dd4ae", "⧖"], search: ["#75a9ff", "⌕"],
  single_cell: ["#ed85a5", "◎"], spatial: ["#91c66b", "⌖"], structure: ["#f1b35c", "⬡"],
  utilities: ["#8fa8ff", "⚙"], utility: ["#8fa8ff", "⚙"],
};

const OMICS_CATEGORY_EMOJI = {
  analysis: "📊",
  genomics: "🧬",
  epigenomics: "🧫",
  metabolomics: "⚗️",
  single_cell: "🔬",
  proteomics: "🧪",
  spatial: "🗺️",
  microbiome: "🦠",
  circrna: "🌀",
};
const PLUGIN_CATEGORY_EMOJI = {
  chemoinformatics: "⚛️",
  clinical: "🩺",
  crispr: "✂️",
  dashboard: "📈",
  drug_discovery: "💊",
  ml: "🧠",
  pipeline: "🔀",
  search: "🔎",
  structure: "🧩",
  utilities: "🧰",
  utility: "🛠️",
};

export const RUNNABLE_TOOLTIP = "Verified with a sample run in this release";

export function RunnableBadge({ plugin, className = "" }) {
  if (!plugin?.runnable) return null;
  // Text with an icon rather than colour alone, and the same wording in the tooltip and the
  // accessible name, so the meaning is available to a screen reader and on hover alike.
  return (
    <span className={`native-runnable-badge ${className}`.trim()} title={RUNNABLE_TOOLTIP}>
      <span aria-hidden="true">✓</span> Runnable
      <span className="native-visually-hidden">: {RUNNABLE_TOOLTIP}</span>
    </span>
  );
}

export function appVisual(category) {
  const [accent, icon] = APP_CATEGORY_VISUALS[category] || ["#7d9cff", "✦"];
  return { accent, icon: OMICS_CATEGORY_EMOJI[category] || PLUGIN_CATEGORY_EMOJI[category] || icon };
}

const AGENTIC_PALETTE = ["#ad8cff", "#67a7ff", "#e08cff", "#69d6ce"];
const AGENTIC_PLUGIN_EMOJI = {
  onboardai: "📚",
  ai_evidence: "🧾",
  bio_narrator_ai: "📝",
  bio_hypothesis_ai: "💡",
  agent_workflow_studio: "🗺️",
  multi_agent_bio_orchestrator: "🕸️",
  bio_agent: "🤖",
  infra_ai_copilot: "🛠️",
  llm_fine_tuner: "🎛️",
  clinical_bert_finetuner: "🩺",
  literature_summarizer: "📖",
  literature_evidence_agent: "🔎",
  experimental_design_agent: "🧪",
  biomarker_discovery_agent: "🎯",
  variant_interpretation_agent: "🧬",
  multiomics_reasoning_agent: "🧩",
  pathway_reasoning_agent: "🛤️",
  protocol_generation_agent: "📋",
  hypothesis_evaluation_agent: "⚖️",
  omninotebook_ai: "📓",
};
export function agenticVisual(plugin) {
  const icon = AGENTIC_PLUGIN_EMOJI[plugin.slug] || "✧";
  const paletteIndex = [...plugin.slug].reduce((sum, char) => sum + char.charCodeAt(0), 0) % AGENTIC_PALETTE.length;
  return { accent: AGENTIC_PALETTE[paletteIndex], icon };
}

export function categoriesForDiscoveryView(categories, view = "all") {
  if (view === "all") return categories;
  return categories
    .map(category => ({
      ...category,
      plugins: category.plugins.filter(plugin => {
        if (view === "integrations") return INTEGRATION_CATEGORIES.has(plugin.category);
        if (view === "plugins-integrations") return INTEGRATION_CATEGORIES.has(plugin.category)
          || (plugin.category !== "ai" && !OMICS_ANALYSIS_CATEGORIES.has(plugin.category));
        if (view === "agentic") return plugin.category === "ai";
        if (view === "omics") return OMICS_ANALYSIS_CATEGORIES.has(plugin.category);
        return !INTEGRATION_CATEGORIES.has(plugin.category) && plugin.category !== "ai" && !OMICS_ANALYSIS_CATEGORIES.has(plugin.category);
      }),
    }))
    .filter(category => category.plugins.length > 0);
}

// State lives in App so a ServiceViewer round trip preserves the user's place.
export default function Workbench({ state, onStateChange, onOpen, view = "all" }) {
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const cards = useRef({});

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    loadWorkbenchCatalog({ signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setCatalog(data); })
      .catch(err => { if (!controller.signal.aborted) setError(safeErrorMessage(err, "Could not load the Workbench catalog. Please try again.")); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!loading && !error && state.focusSlug) cards.current[state.focusSlug]?.focus();
  }, [loading, error]);

  const query = state.query.trim().toLowerCase();
  const categories = categoriesForDiscoveryView(catalog?.categories || [], view);
  const available = categories.reduce((sum, category) => sum + category.plugins.length, 0);
  const title = view === "agentic" ? "Agentic" : view === "omics" ? "Omics & Analysis" : ["plugins", "plugins-integrations", "integrations"].includes(view) ? "Plugins and integrations" : "Workbench";
  const panelTitle = view === "all" ? "Plugins" : title;
  // Preserve legacy search fields and its temporary all-category search mode.
  // Filtering never grants permission; launch destinations come from Django.
  const runnableOnly = state.runnableOnly === true;
  const offered = runnableOnly
    ? categories.map(category => ({ ...category, plugins: category.plugins.filter(plugin => plugin.runnable) }))
    : categories;
  const runnableAvailable = categories.reduce(
    (sum, category) => sum + category.plugins.filter(plugin => plugin.runnable).length, 0);
  const searched = offered.map(category => ({ ...category, plugins: category.plugins.filter(plugin =>
    !query || `${plugin.title} ${plugin.slug} ${plugin.category}`.toLowerCase().includes(query)
  ) }));
  const active = query ? "__all__" : state.category;
  const visible = searched.filter(category => active === "__all__" || category.key === active);
  const matched = searched.reduce((sum, category) => sum + category.plugins.length, 0);
  const shown = visible.reduce((sum, category) => sum + category.plugins.length, 0);
  const selectCategory = category => onStateChange({ ...state, category, query: "", focusSlug: null });

  function openPlugin(plugin) {
    onStateChange({ ...state, focusSlug: plugin.slug });
    onOpen(applicationUrl(plugin.launch_path), plugin.title, plugin);
  }

  return (
    <WorkbenchBase className="native-workbench">
      <OmniPage
        title={title}
        subtitle={catalog ? (view === "all" ? `${catalog.total_count} bioinformatics applications` : `${available} bioinformatics plugins`) : "Loading applications…"}
        className={`native-workbench-page${["plugins", "plugins-integrations", "integrations", "omics"].includes(view) ? " native-workbench-page--apps" : ""}${view === "agentic" ? " native-workbench-page--agentic" : ""}`}
      >

      {loading ? <div role="status" className="native-workbench-message"><Spinner /> Loading applications…</div>
        : error ? <Panel><PanelBody>
          <p role="alert">{error}</p>
          <Button onClick={() => setAttempt(value => value + 1)}>Retry</Button>
          <Button variant="ghost" onClick={() => onOpen(legacyWorkbenchUrl(), "Workbench Dashboard")}>Use legacy Workbench catalog</Button>
        </PanelBody></Panel>
        : <>
          {view === "agentic" && <section className="native-agentic-intro" aria-label="Agentic AI catalog introduction">
            <div className="native-agentic-intro-mark" aria-hidden="true"><span>✧</span><i /><i /><i /></div>
            <div className="native-agentic-intro-copy">
              <span className="native-agentic-eyebrow">AGENTIC AI · BIOINFORMATICS</span>
              <h2>Tools that reason, plan, and act</h2>
              <p>Explore AI agents and coordinated workflows for scientific discovery, evidence, and analysis.</p>
            </div>
            <div className="native-agentic-count"><strong>{available}</strong><span>AI tools</span></div>
          </section>}
          <Panel>
            <PanelHeader title={panelTitle} />
            <PanelBody>
              <label className="native-workbench-search" onKeyDown={event => {
                if (event.key === "Escape") onStateChange({ ...state, query: "", focusSlug: null });
              }}>
                {view === "all" ? "Search applications" : `Search ${view === "agentic" ? "agentic plugins" : view === "omics" ? "omics & analysis plugins" : "plugins"}`}
                <Input id="workbench-search" value={state.query} placeholder={view === "all" ? "Search applications…" : `Search ${view === "agentic" ? "agentic plugins" : view === "omics" ? "omics & analysis plugins" : "plugins"}…`}
                  onChange={event => onStateChange({ ...state, query: event.target.value, focusSlug: null })} />
              </label>
              <label className="native-workbench-runnable-filter">
                <input type="checkbox" checked={runnableOnly}
                  onChange={event => onStateChange({ ...state, runnableOnly: event.target.checked, focusSlug: null })} />
                Runnable only
                <Badge>{runnableAvailable}</Badge>
              </label>
              <div role="group" aria-label="Plugin categories" className="native-workbench-filters">
                <button type="button" aria-pressed={active === "__all__"} onClick={() => selectCategory("__all__")}>
                  All <Badge>{matched}</Badge>
                </button>
                {searched.map(category => (
                  <button key={category.key} type="button" aria-pressed={active === category.key}
                    onClick={() => selectCategory(category.key)}>
                    {category.title} <Badge>{category.plugins.length}</Badge>
                  </button>
                ))}
              </div>
              <p role="status" className="native-workbench-summary">Showing {shown} of {view === "all" ? catalog.total_count : available} {view === "all" ? "applications" : "plugins"}</p>
            </PanelBody>
          </Panel>
          {shown === 0 ? <p className="native-workbench-message">
            {available === 0
              ? (view === "all" ? "No applications are available." : "No plugins are available in this category.")
              : runnableOnly && runnableAvailable === 0
                ? "No applications have a verified sample run in this release."
                : (view === "all" ? "No applications match your search or category." : "No plugins match your search or category.")}
          </p> : visible.filter(category => category.plugins.length).map(category => (
            <section key={category.key} aria-label={category.title}>
              <h2 className="native-workbench-category">{category.title} <Badge>{category.plugins.length}</Badge></h2>
              <div className="native-workbench-grid">
                {category.plugins.map(plugin => (
                  view === "agentic" ? (() => {
                    const { accent, icon } = agenticVisual(plugin);
                    return <div key={plugin.slug} className="native-agentic-card-shell" style={{ "--agent-accent": accent }}>
                      <Card className="native-workbench-card native-agentic-card">
                        <button type="button" className="native-agentic-launch" aria-label={`Open ${plugin.title}`}
                          ref={element => { cards.current[plugin.slug] = element; }}
                          onClick={() => openPlugin(plugin)}>
                          <span className="native-agentic-card-top"><span className="native-agentic-card-icon" aria-hidden="true">{icon}</span><span className="native-agentic-type"><i /> AI AGENT</span></span>
                          <span className="native-agentic-card-title">{plugin.title}</span>
                          <span className="native-agentic-card-description">{plugin.description || "An AI-powered tool for scientific workflows."}</span>
                          <span className="native-agentic-card-meta"><span>Agentic workflow</span>{plugin.version && <span>v{plugin.version}</span>}<RunnableBadge plugin={plugin} /></span>
                        </button>
                      </Card>
                    </div>;
                  })() : ["plugins", "plugins-integrations", "integrations", "omics"].includes(view) ? (() => {
                    const { accent, icon } = appVisual(plugin.category);
                    return <div key={plugin.slug} className="native-workbench-app-shell" style={{ "--plugin-accent": accent }}>
                      <Card className="native-workbench-card native-workbench-app-card">
                        <button type="button" className="native-workbench-app-launch" aria-label={`Open ${plugin.title}`}
                          ref={element => { cards.current[plugin.slug] = element; }}
                          onClick={() => openPlugin(plugin)}>
                          <span className="native-workbench-app-icon" aria-hidden="true">{icon}</span>
                          <span className="native-workbench-app-copy">
                            <span className="native-workbench-app-title">{plugin.title}</span>
                            <span className="native-workbench-app-description">{plugin.description || "Open this Workbench plugin."}</span>
                            <span className="native-workbench-app-meta"><span>{category.title}</span>{plugin.version && <span>v{plugin.version}</span>}<RunnableBadge plugin={plugin} /></span>
                          </span>
                        </button>
                      </Card>
                    </div>;
                  })() : <Card key={plugin.slug} className="native-workbench-card">
                    <h3><button type="button" className="native-workbench-launch" aria-label={`Open ${plugin.title}`}
                      ref={element => { cards.current[plugin.slug] = element; }}
                      onClick={() => openPlugin(plugin)}>{plugin.title}</button></h3>
                    <p>{plugin.description}</p>
                    <div className="native-workbench-meta"><Badge>v{plugin.version}</Badge><span>{plugin.category}</span><RunnableBadge plugin={plugin} /></div>
                  </Card>
                ))}
              </div>
            </section>
          ))}
        </>}
      </OmniPage>
    </WorkbenchBase>
  );
}
