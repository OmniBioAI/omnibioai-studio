import { isElectron } from "../lib/session";

const BASE = "/_svc/workbench";
const APPLICATION_PATH = /^\/(?:plugins|ops|dashboard|admin)\/(?:[A-Za-z0-9_-]+\/)*$/;

function serviceUrl(path, { electron = isElectron(), development = import.meta.env.DEV } = {}) {
  // Match Studio's existing ServiceViewer localhost transport in Electron.
  const origin = electron ? (development ? "http://localhost:5174" : "http://localhost") : "";
  return `${origin}${BASE}${path}`;
}

export function applicationUrl(path, options) {
  if (typeof path !== "string" || !APPLICATION_PATH.test(path) || /\s/.test(path)) {
    throw new Error("Invalid application destination.");
  }
  return serviceUrl(path, options);
}

export function legacyWorkbenchUrl(options) {
  return serviceUrl("/", options);
}

export function validateCatalog(data) {
  const invalid = () => { throw new Error("Workbench returned an invalid catalog."); };
  if (data?.schema_version !== 1 || !Array.isArray(data.categories)) invalid();
  const keys = new Set();
  let total = 0;
  for (const category of data.categories) {
    if (typeof category?.key !== "string" || !category.key || keys.has(category.key)
        || typeof category.title !== "string" || !Array.isArray(category.plugins)
        || category.count !== category.plugins.length) invalid();
    keys.add(category.key);
    for (const plugin of category.plugins) {
      if (!["slug", "title", "description", "version", "category", "launch_path"]
        .every(key => typeof plugin?.[key] === "string")) invalid();
      applicationUrl(plugin.launch_path, { electron: false });
      // "Runnable" is optional: a Workbench that predates it sends no such key, and the catalog
      // then renders exactly as before, with no badge and no error. Anything other than true --
      // missing, null, a string, a number -- reads as not runnable rather than as invalid, so an
      // unexpected value can never break the page.
      plugin.runnable = plugin.runnable === true;
    }
    // Counts are derived from the cards when absent, so the filter and the summary have a number
    // to show whichever Workbench is answering.
    category.runnable_count = countRunnable(category.plugins, category.runnable_count);
    total += category.count;
  }
  if (data.total_count !== total) invalid();
  data.runnable_total = countRunnable(
    data.categories.flatMap(category => category.plugins), data.runnable_total);
  return data;
}

function countRunnable(plugins, provided) {
  const counted = plugins.filter(plugin => plugin.runnable).length;
  // Trust the service's own figure only when it is a plausible count and agrees with the cards;
  // otherwise count what is actually on the page, which is what the UI goes on to render.
  return Number.isInteger(provided) && provided === counted ? provided : counted;
}

export async function loadWorkbenchCatalog({ signal } = {}) {
  // This endpoint exposes the same public metadata as the legacy catalog.
  // Preserve normal cookies, but do not create an authentication bridge or
  // clear Studio's session in response to a Workbench service error.
  const response = await fetch(serviceUrl("/home/catalog/"), {
    headers: { Accept: "application/json" }, credentials: "same-origin", cache: "no-store", signal,
  });
  if (!response.ok) throw new Error(`Unable to load Workbench catalog (${response.status}).`);
  let data;
  try { data = await response.json(); }
  catch { throw new Error("Workbench returned an invalid catalog."); }
  return validateCatalog(data);
}
