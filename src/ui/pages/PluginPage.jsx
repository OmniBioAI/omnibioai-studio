import React, { useEffect, useState } from "react";
import { Button, Spinner } from "@omnibioai/ui";
import { resolveWorkbenchRenderer } from "../components/workbench/rendererRegistry";
import { loadPluginDescriptor, querySampleIsValid } from "../lib/pluginApi";
import { loadWorkbenchCatalog } from "../lib/workbenchApi";
import { RunnableBadge } from "./Workbench";
import WorkbenchBase from "../components/WorkbenchBase";
import OmniPage from "../components/OmniPage";
import { safeErrorMessage } from "../lib/safeErrorMessage";
import ExistingRunRenderer from "../components/workbench/ExistingRunRenderer";
import QuerySampleRun from "../components/workbench/QuerySampleRun";

export default function PluginPage({ slug, label, initialRunId = "", onBack, backLabel = "Back to Workbench", runnable: runnableProp }) {
  const [descriptor, setDescriptor] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  // The plugin's own descriptor does not carry the badge, so the detail page needs it from
  // elsewhere. A caller that came from the catalog already has the card and passes `runnable`,
  // which costs nothing; only a direct link has to ask the catalog, and then only once the plugin
  // itself has loaded, so an error page still makes the single request it always made.
  // Deliberately silent: no catalog, or a catalog without the field, means no badge and no other
  // change to the page.
  const [looked, setLooked] = useState(false);
  const runnable = runnableProp === true || looked;

  useEffect(() => {
    setLooked(false);
    if (runnableProp !== undefined || !descriptor) return undefined;
    const controller = new AbortController();
    loadWorkbenchCatalog({ signal: controller.signal })
      .then(catalog => {
        if (controller.signal.aborted) return;
        const card = catalog.categories
          .flatMap(category => category.plugins)
          .find(plugin => plugin.slug === slug);
        setLooked(card?.runnable === true);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [slug, descriptor, runnableProp]);

  useEffect(() => {
    const controller = new AbortController();
    setDescriptor(null); setError(null);
    loadPluginDescriptor(slug, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setDescriptor(data); })
      .catch(nextError => { if (!controller.signal.aborted) setError(nextError); });
    return () => controller.abort();
  }, [slug, attempt]);

  const Renderer = descriptor ? resolveWorkbenchRenderer(descriptor.renderer, descriptor.plugin?.slug || slug) : null;
  const renderError = error || (descriptor && !Renderer
    ? new Error("This plugin does not expose a supported React interface.")
    : null);
  if (renderError) {
    return <WorkbenchBase className="native-plugin-error">
      <OmniPage title={label} error={safeErrorMessage(renderError, "Unable to load plugin UI. Please try again.")}>
        <Button onClick={() => setAttempt(value => value + 1)}>Retry</Button>
      </OmniPage>
    </WorkbenchBase>;
  }
  if (!descriptor) return <WorkbenchBase className="native-plugin-loading"><div role="status"><Spinner /> Loading plugin…</div></WorkbenchBase>;
  return (
    <WorkbenchBase className="native-plugin-shell">
      <OmniPage title={descriptor.plugin.name} subtitle={descriptor.plugin.description}
        meta={<><span className="plugin-meta">v{descriptor.plugin.version}</span><span className="plugin-meta">{descriptor.plugin.category}</span><RunnableBadge plugin={{ runnable }} className="plugin-meta" /></>}
        actions={<Button onClick={onBack}>{backLabel}</Button>}>
        {initialRunId
          ? <ExistingRunRenderer descriptor={descriptor} slug={slug} runId={initialRunId} />
          : <>
            {/* Here, not inside the renderer: a query application may have a page of its own
                (resolveWorkbenchRenderer picks it by slug), and the sample run must not depend on
                which one. Query pages only -- a run form shows its sample in its own panel. The
                descriptor check has already dropped a malformed sample; checking again here keeps
                the panel from ever reading one that did not come through it. */}
            {descriptor.renderer === "query" && descriptor.sample && querySampleIsValid(descriptor.sample)
              ? <div className="plugin-page-sample"><QuerySampleRun slug={descriptor.plugin.slug} sample={descriptor.sample} /></div>
              : null}
            <Renderer descriptor={descriptor} />
          </>}
      </OmniPage>
    </WorkbenchBase>
  );
}
