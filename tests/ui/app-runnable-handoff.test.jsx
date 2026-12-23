import React from "react";
vi.mock("../../src/ui/components/PreferencesProvider", () => ({ default: ({ children }) => <>{children}</> }));
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { getCurrentUser, getIdentity, onSessionChange, consumeOAuthRedirectParams, openExternal } = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  getIdentity: vi.fn().mockResolvedValue({ organizations: [] }),
  onSessionChange: vi.fn(() => () => {}),
  consumeOAuthRedirectParams: vi.fn(() => null),
  openExternal: vi.fn(),
}));

vi.mock("../../src/ui/lib/session", () => ({
  getCurrentUser, getIdentity, onSessionChange, consumeOAuthRedirectParams,
  isElectron: () => false, refresh: vi.fn(), getRefreshToken: () => null, logout: vi.fn(),
}));
vi.mock("../../src/ui/lib/externalLink", () => ({ openExternal }));

vi.mock("../../src/ui/components/LicenseGate", () => ({ default: ({ children }) => <>{children}</> }));
vi.mock("../../src/ui/components/Login", () => ({ default: () => <div>Login screen</div> }));
vi.mock("../../src/ui/components/BugReport", () => ({ default: () => null }));
vi.mock("../../src/ui/components/UpdateBanner", () => ({ default: () => null }));
vi.mock("../../src/ui/components/MobileNav", () => ({ default: () => null }));
vi.mock("../../src/ui/components/OAuthLinkConfirm", () => ({ default: () => null }));
vi.mock("../../src/ui/components/GrafanaViewer", () => ({ GrafanaViewer: () => <div>Grafana</div> }));

vi.mock("../../src/ui/pages/Mode", () => ({ default: () => <div>Mode page</div> }));
vi.mock("../../src/ui/pages/LLM", () => ({ default: () => <div>LLM page</div> }));
vi.mock("../../src/ui/pages/Cloud", () => ({ default: () => <div>Cloud page</div> }));
vi.mock("../../src/ui/pages/HPC", () => ({ default: () => <div>HPC page</div> }));
vi.mock("../../src/ui/pages/Launch", () => ({ default: () => <div>Launch page</div> }));
vi.mock("../../src/ui/pages/Services", () => ({ default: () => <div>Services page</div> }));
vi.mock("../../src/ui/pages/Logs", () => ({ default: () => <div>Logs page</div> }));
vi.mock("../../src/ui/pages/Studio", () => ({ default: () => <div>Studio page</div> }));
vi.mock("../../src/ui/pages/Home", () => ({ default: () => <div>Studio page</div> }));
vi.mock("../../src/ui/pages/Tools", () => ({ default: () => <div>Tools page</div> }));
vi.mock("../../src/ui/pages/DataHub", () => ({ default: () => <div>Data page</div> }));
vi.mock("../../src/ui/pages/SettingsHub", () => ({ default: () => <div>Settings hub page</div> }));
vi.mock("../../src/ui/pages/AllServices", () => ({ default: () => <div>All services page</div> }));
vi.mock("../../src/ui/pages/Settings", () => ({ default: () => <div>Settings page</div> }));
vi.mock("../../src/ui/pages/Jobs", () => ({ default: () => <div>Jobs page</div> }));
vi.mock("../../src/ui/pages/RoleManagement", () => ({ default: () => <div>Roles page</div> }));
vi.mock("../../src/ui/pages/ServiceViewer", () => ({ default: ({ url }) => <iframe title="Service page" src={url} /> }));
vi.mock("../../src/ui/pages/AIChatHub", () => ({ default: ({ initialMode = "ask", onBack }) => <div data-testid="ai-chat-hub" data-initial-mode={initialMode}><button type="button" onClick={onBack}>Back to Studio</button>{initialMode === "agent" ? <div data-testid="agent-react-ui" /> : <iframe title="AI service" src="/_svc/devhub?view=chat" />}</div> }));
vi.mock("../../src/ui/pages/StandaloneAppLaunch", () => ({ default: () => <div>Standalone Admin launch page</div> }));
vi.mock("../../src/ui/pages/PluginPage", () => ({ default: ({ slug, label, runnable }) => <div data-testid="plugin-page" data-slug={slug} data-runnable={String(runnable)}>{label}</div> }));
vi.mock("../../src/ui/pages/Videos", () => ({ default: () => <div>Videos page</div> }));
vi.mock("../../src/ui/pages/Profile", () => ({ default: () => <div>Profile page</div> }));
vi.mock("../../src/ui/pages/AccountSecurity", () => ({ default: () => <div>Security page</div> }));

import App from "../../src/ui/App";
// The catalog page, reduced to one button that opens a plugin exactly as the real cards do:
// onOpen(url, label, plugin), with the card's own runnable flag on the plugin object.
vi.mock("../../src/ui/pages/Workbench", () => ({
  default: ({ onOpen }) => (
    <div>
      Workbench page
      <button type="button" onClick={() => onOpen("/_svc/workbench/plugins/rna/", "RNA Analysis", { slug: "rna", title: "RNA Analysis", runnable: true })}>
        Open runnable card
      </button>
      <button type="button" onClick={() => onOpen("/_svc/workbench/plugins/qc/", "Quality Control", { slug: "qc", title: "Quality Control", runnable: false })}>
        Open other card
      </button>
    </div>
  ),
}));

const { loadWorkbenchCatalog } = vi.hoisted(() => ({ loadWorkbenchCatalog: vi.fn() }));
vi.mock("../../src/ui/lib/workbenchApi", async importOriginal => ({
  ...(await importOriginal()), loadWorkbenchCatalog,
}));


async function openFromCatalog(name) {
  getCurrentUser.mockResolvedValueOnce({ userId: 1, email: "user@test", permissions: [] });
  render(<App />);
  await waitFor(() => expect(screen.getByText("Studio page")).toBeInTheDocument());
  window.dispatchEvent(new CustomEvent("navigate", { detail: 13 }));
  await waitFor(() => expect(screen.getByText("Workbench page")).toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name }));
  return waitFor(() => screen.getByTestId("plugin-page"));
}

async function openByPath(pathname) {
  window.history.replaceState({}, "", pathname);
  getCurrentUser.mockResolvedValueOnce({ userId: 1, email: "user@test", permissions: [] });
  render(<App />);
  return waitFor(() => screen.getByTestId("plugin-page"));
}

describe("opening a plugin by its own address", () => {
  // A direct link, a deep link and back/forward all build the service without a card, so the page
  // has to be told nothing rather than told "false": undefined is what sends it to the catalog.
  it("leaves the flag unset for a direct /studio/plugins/<slug> path", async () => {
    const page = await openByPath("/studio/plugins/rna");
    expect(page).toHaveAttribute("data-slug", "rna");
    expect(page).toHaveAttribute("data-runnable", "undefined");
  });

  it("leaves the flag unset for a deep link", async () => {
    const page = await openByPath("/studio?plugin=rna");
    expect(page).toHaveAttribute("data-slug", "rna");
    expect(page).toHaveAttribute("data-runnable", "undefined");
  });
});

describe("opening a plugin from the catalog", () => {
  it("hands the card's flag to the plugin page without asking for the catalog again", async () => {
    const page = await openFromCatalog("Open runnable card");
    expect(page).toHaveAttribute("data-slug", "rna");
    expect(page).toHaveAttribute("data-runnable", "true");
    expect(loadWorkbenchCatalog).not.toHaveBeenCalled();
  });

  it("hands over a false flag just as explicitly, so the page does not look it up", async () => {
    const page = await openFromCatalog("Open other card");
    expect(page).toHaveAttribute("data-slug", "qc");
    expect(page).toHaveAttribute("data-runnable", "false");
    expect(loadWorkbenchCatalog).not.toHaveBeenCalled();
  });
});
