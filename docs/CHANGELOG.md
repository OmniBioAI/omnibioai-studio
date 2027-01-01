# Changelog

All notable changes to OmniBioAI Studio are documented here.
Format: [Keep a Changelog](https://keepachangelog.com)

---
## [Unreleased]

---
## [1.0.0] — 2027-01-02

### Added

- 198 plugins with verified sample runs, up from 179. Each carries a
  "Verified with a sample run in this release" badge in the application
  catalogue, and the catalogue's "Runnable only" filter lists exactly those.
- Alternative splicing comparison (rMATS) is available in the Workbench. It
  takes a PSI table and a two-column groups file and reports, per event, the
  difference in mean PSI between the two groups, a Welch t-test and
  Benjamini-Hochberg adjusted q-values. Sample data ships with it, so it runs
  from the sample button without an upload.
- Differential splicing (SUPPA2) is available in the Workbench. It reports
  per-event ΔPSI between two groups with a Welch t-test and
  Benjamini-Hochberg adjusted q-values, and ships with sample data so it runs
  without an upload. Group labels are taken as given; a sample with no group
  is left out of the table rather than placed in one.
- Differential binding analysis is available in the Workbench. It takes a
  counts table, a peak set, a groups file and a contrast, and reports per peak
  a log2 fold change, a Welch t-test on log2 counts and Benjamini-Hochberg
  adjusted q-values. It is not a negative-binomial count model, so results are
  not comparable with DESeq2 or edgeR output.
- Coordinate liftover is available in the Workbench. It takes a VCF and a
  chain file and rewrites each variant's position according to the chain,
  reporting the variants it could not place rather than carrying them over.
- Protein intensity analysis is available in the Workbench. It takes a protein
  intensity matrix and, optionally, sample group metadata, and returns a log2
  and median-normalised matrix, the top differential proteins by log2 fold
  change with a Welch t-test and Benjamini-Hochberg adjusted q-values, and a
  volcano plot.
- Gene-based rare variant analysis is available in the Workbench. It takes a
  multi-sample VCF and reports per-gene rare variant carrier counts; given a
  case/control phenotype table it adds a collapsing burden test — carrier
  status against case/control in a 2x2 table, a two-sided Fisher's exact test,
  the odds ratio and Benjamini-Hochberg adjusted q-values. An optional gene
  list restricts the report.
- Model feature explanation is available in the Workbench. It takes a feature
  matrix and sample labels, fits a random forest over stratified folds, and
  reports per-feature permutation importance — the drop in held-out balanced
  accuracy when that feature is shuffled — as a table, a chart and a report,
  with each fold's held-out accuracy alongside. These are permutation
  importances, not SHAP values.
- Molecular descriptor analysis is available in the Workbench. It takes an
  SDF or MOL file and returns per-molecule molecular weight, LogP, hydrogen
  bond donors and acceptors, a Lipinski verdict and a structure image, with a
  summary of how many molecules pass. A run without RDKit available stops with
  that reason rather than returning placeholder descriptors.
- Metabolomics file import is available in the Workbench. It reads mzML files,
  validates them and records a per-sample manifest. Vendor formats are listed
  in the manifest as requiring conversion; the import does not convert them.
- Four query applications now include a sample run, offered on the
  application's own page.
- RNA velocity analysis runs in its own published plugin image, with scvelo
  and a pinned dependency set, so a run reproduces the same environment every
  time.
- OmniBioAI Studio ships as a desktop application. The Windows installer and
  the Linux builds — AppImage, `.deb` and `.rpm`, for x64 and ARM64 — are
  attached when the release is published. The macOS builds (`.dmg`, Apple
  Silicon and Intel) are attached after the release is published, by a separate
  job. If no macOS runner is available, that job is skipped and the builds are
  attached when it is re-run. It needs Docker Desktop, which it prompts for on
  first launch.
- The desktop installers are not code-signed. Windows shows a SmartScreen
  warning before it will run the installer, and macOS blocks the first open
  until the application is allowed through Gatekeeper (right-click, then Open).
- The desktop application is opened with a license key. Activate the key
  against the email address it was issued to, then sign in to start a session —
  activation and sign-in are separate steps. A key is issued for one platform,
  so a desktop key does not activate the web application.

### Changed

- Tables are read as written in the splicing comparisons: a sample named
  `01` or `NA` stays that text rather than being reinterpreted. An input that
  cannot be analysed is refused with a message naming the samples, columns or
  groups concerned.
- The variant classifier finetuner runs from a published multi-architecture
  image, so it starts on both Intel and ARM machines.
- The variant classifier finetuner's built-in sample uses the same feature
  columns the model trains on, so running the sample exercises the same
  contract as your own data.
- The protein language model finetuner runs from a published
  multi-architecture image with the 8M and 35M ESM-2 backbones included, so a
  run on either of those needs no model download. The two larger backbones are
  downloaded on first use.
- On the Tools page, "Runnable only" lists only tools that have passed an
  end-to-end run, and the header's runnable count and the list agree. The
  backend strip shows only backends that have a configured server or at least
  one tool. Tools outside end-to-end verification carry a "Not verified"
  badge with an explanatory tooltip.
- A "Not verified" tool's detail page notes that the tool has not passed an
  end-to-end run yet and may fail.
- Connector descriptions across the integration and reference catalogue state
  what each connector sends and what it retrieves, which inputs each action
  accepts, and which of its results are served from a cache.
- Plugin manifest versions are aligned across the catalogue.

### Known issues

- protein_language_model_finetuner requires a GPU despite declaring `"gpu": "none"`, and fails at `docker run` without the NVIDIA runtime.

---
## [0.9.7-beta] — 2026-12-23
### Added
- Native run forms and "Use sample data" for many more plugins; 179 plugins now have verified sample runs.
- Sample data for plugins that had none, and directory inputs delivered as a single archive.
- Molecular docking runs in its own image with AutoDock Vina 1.2.7.
- Drug–target binding affinity and enzyme EC classifier ship their model weights in the image, so runs need no download.
- "Run selected node" in the workflow builder now runs on the server.
- Test verdicts for six GPU plugins.
### Changed
- scanpy import and QC filter run through the shared run form and accept uploaded files.
- New images for histopath nuclei segmentation, microbiome taxonomic classifier and nanopore methylation caller.
### Fixed
- Executors use the resolved inputs; run forms carry the executor parameters; eqtl_linker and gwas_popgen write the manifest the artifact API reads.
- Three classifier test verdicts.
### Security
- Security and input-handling improvements.

---
## [0.9.6-beta] — 2026-12-19 — Plugins that run

### Added
- "Load sample" fills a plugin's run form with a small synthetic sample; 129 of 249 plugins have a runnable sample, and the rest show the button disabled with the reason.
- Plugin images for linux/amd64 and linux/arm64: four shared plugin images and 17 classifier plugins on new CPU images, all running as non-root.
- The Scientific Lakehouse is listed as a preview (not yet configured); the service itself is planned for a later release.

### Fixed
- Plugins that reported success without doing the work, or returned missing or placeholder output, now produce checked results or fail visibly.

### Security
- Security hardening of run-file access and file serving.
- Container launcher hardening: services using the container-control proxy can see and manage only containers created through it, and workspace IDE start, stop and restart use dedicated operations (#323, #324, #325, #328).
- Ollama is bound to localhost in the default compose files; reach it from the Docker network or from the host itself (#330).

### Known issues
- Some plugins can't run their sample yet or have open result-quality issues; see "Known issues" in the v0.9.6-beta release notes.

---
## [0.9.5-beta] — 2026-12-06 — Sample data, shared uploads

### Added
- "Use sample data", "Paste example" and "Fill example values" on native plugin run forms; shown disabled with the reason when a plugin has no usable sample (omnibioai-workbench#990) (#308).
- Persistent uploads directory shared by Workbench and its Celery worker, so staged files survive restarts and worker runs see them (#309).
- Workflow runs can read the shared test-data tree read-only (#319).
- ECG AI Workbench is listed; runs are refused until OMNIBIOAI_ECG_DATA_DIR is configured (planned follow-up).

### Changed
- 🌐 Public web domain moved from app.omnibioai.org to webstudio.omnibioai.org (old domain kept working during the transition period)
- TES waits for a healthy ToolServer on `docker compose up` (#310).
- Redis repairs a damaged append-only-file tail once at start, with a backup and an alert, instead of crash-looping (#311).

### Security
- The retired app.omnibioai.org domain is removed from the Auth and LIMS CORS lists (#312).
- Some legacy plugin endpoints are restricted at the router until the Workbench fix (omnibioai-workbench#1002) is live (#317).
- The authentication service's port is published on loopback only (#318).
- Reference genomes are read-only for task containers started through the socket proxy (#320).

---
## [0.9.4-beta] — MCP audit producer Redis user

### Security
- Dedicated Redis ACL user for the MCP audit producer, limited to appending audit events; the existing audit producer can no longer switch databases (#307).

## [0.9.3-beta] — 2026-12-03 — Authorization hardening (track A)

### Security
- **Starting a workflow now needs the `workflow.execute` permission on every path**: the orchestrator, agent graphs, Bio Agent "Execute DAG", workflow builder, workflow runner, the workflow scheduler, and the launch actions of the external engine, CI and cluster integrations (Cromwell, Airflow, Argo, HealthOmics, Terra, Galaxy, DNAnexus, Seven Bridges, Illumina ICA, BaseSpace, KNIME, Kubernetes, Jenkins, dbt, Databricks, Azure DevOps, GitHub/GitLab triggers). Without it the answer is 403 and nothing is started; when omnibioai-auth can't be asked the answer is 503 (omnibioai-workbench#988).
- **Scheduled runs re-check the owner's permission when they fire.** If the owner no longer holds `workflow.execute`, the run is skipped and the schedule is paused with the reason "permission missing"; resuming it needs the permission again (omnibioai-workbench#988).
- **API-key callers are checked too.** An API key acts as its user, so an automation account needs a verified primary email and `workflow.execute` to start workflows; otherwise it now gets 403. Grant the role before upgrading (omnibioai-workbench#988).
- Bearer tokens are checked against omnibioai-auth for revocation (short positive cache, fail closed with 503 when auth can't answer, including a rate-limited answer) (omnibioai-workbench#986, omnibioai-auth#106).
- Agent and orchestrator runs are readable only by their owner, in the same organization context; staff no longer see other users' runs (omnibioai-workbench#987).
- "Refresh capabilities" in the catalog is shown only to callers allowed to refresh (#306).

---
## v0.9.1-beta (unreleased) — BioRepository, Plugin Correctness & Log Hygiene

### Added
- **BioRepository (Phase 1)**: versioned datasets with a SHA-256 checksum per file, verified on ingest; genomics/transcriptomics/generic dataset types that validate their files; lineage from a dataset version back to the run that produced it; GA4GH DRS v1 identifiers and read API on their own host; signed, expiring per-request downloads; uploads and register-in-place for data that should stay where it is; projects and project membership as the access boundary (omnibioai-workbench#905-#912, #937-#943, #946; router host omnibioai-studio#296).
- BioRepository backups: hourly binary-log copies and a restore drill that replays into a throwaway container, optionally stopping at an exact log position so a point-in-time restore can be verified (omnibioai-workbench#939, #941, #942, #943, #940).
- Samples follow project membership and the datasets a user can read (omnibioai-workbench#946); `ProjectMember` and a members API (#909).

### Changed
- **The ADMET and toxicity plugins no longer issue safety verdicts.** The predicted toxicity endpoints (hERG, Ames, drug-induced liver injury, skin sensitisation, carcinogenicity) and the `SAFE`/`REVIEW`/`UNSAFE` and ADMET `PASS`/`REVIEW` flags are removed: checked against a well-characterised reference compound they disagreed with the published facts in both directions. The plugins now report each named physicochemical rule's outcome with the rule stated, and which structural alerts matched, with an explicit note that these are screening heuristics and not a safety assessment. The mechanism-analysis and report plugins were updated with them, and the report has no safety-verdict row (omnibioai-workbench#944; follow-up #953).
- **Four plugins now compute from their input or fail**, where they previously returned output that did not depend on it: polygenic risk score (real genotype dosages, allele-aware weights, PLINK-style mean imputation), GWAS (per-variant OLS or logistic regression; phenotype file now required), phenotype association (scored only with gene annotations, otherwise reported unscored) and eQTL linking (no built-in example-data fallback) (omnibioai-workbench#944).
- Studio's ADMET and toxicity plugin cards describe the rules and alerts these plugins produce instead of models and predictions (#302).
- Statistical and behavioural corrections in six more plugins, each with a regression test on its testkit data: IC50 is reported only when it is identifiable within the tested concentration range; conservation is normalised by the maximum entropy over 20 residues; a binding pocket is called by local density relative to the structure rather than always flagging a fixed fraction; Fst refuses to split samples by column order when population labels are missing (omnibioai-workbench#944).
- User-facing text calls the feature "Biorepository" (#298, #300); a 403 on the repository says access is missing rather than showing an empty page (#297).
- `MYSQL_BACKUP_DUMP_EXTRA_ARGS` allows `--source-data=2` for the binary-log backup job (#283).

### Removed
- One ADMET workflow bundle is disabled: all four of its prediction steps added a pseudo-random term to a formula over computed properties, so its numbers were not reproducible for the same molecule and could fall on either side of a threshold between runs (omnibioai-workflow-bundles#78, #77).
- The Slurm, munge and Singularity host mounts are gone from the TES and local-runner services (#276, #299).

### Security
- Router: BioRepository signed-download tokens are redacted from the access log, and router logs are rotated with a size and retention limit (#301).
- BioRepository reads require the `biorepo.read` permission; search and listings answer 403 without it instead of returning a filtered page (omnibioai-workbench#937).
- TES runs as a non-root user with its state directories on local storage (#278, omnibioai-tes non-root deploy).
- The platform signing-key rotation announced in v0.9.0-beta (2026-11-16) remains in effect. No new rotation ships in this release.

### Known issues
- **The BioRepository is not ready for protected health information**: no encryption at rest, no TLS to the database, no read auditing and no identifier validation (omnibioai-workbench#947).
- LIMS signing-key rotation, the move to RS256 for platform authentication and rotation of the remaining internal service credentials are scheduled and not yet done.
- Several plugins still have no runnable published image and cannot reach a verified state until one is built.

---
## v0.9.0-beta — Literature on RAG v6, Plugin Correctness & Hardening

### Security
- Router: format converter and workflow builder APIs read-only (#282); multi-agent orchestrator plugin read-only (#280); Benchling API closed and ServiceNow API GET-only (#290); genome viewer `api/tracks` denied (#292), all until each has per-user authentication.
- Router: restrict the audit service routes (#277); deny the dataset_catalog intelligence API until it is authenticated, later lifted once it was (#287, #288).
- Pass the record-integrity key and key id to the audit worker, required at compose time, and cap its logs (#261).
- Platform signing keys rotated (2026-11-16); every user signs in again once.
- Elsewhere in the platform: deployment tooling redacts secret values from output and logs (omnibioai-ecosystem#111); the Bio Agent no longer logs query text (omnibioai-workbench#923, #926).

### Literature search
- Literature search moves to the PubMed RAG v6 per-study indexes: Lit AI page (omnibioai-rag#48, #51), API Gateway `/v1/literature/*` routes (omnibioai-api-gateway#37) and the Bio Agent literature mode (omnibioai-workbench#926). A study is required for every search; legacy ingest, embed, benchmark and RAG+LLM answer paths are disabled.

### Plugins
- Plugins report missing inputs and failed container steps as failures instead of placeholder results; corrected Benjamini–Hochberg adjustment, outlier detection, imputation, matching and run manifests, each with a regression test on its testkit data (omnibioai-workbench#927, #931).

### Studio UI
- All services: grouped directory with search, live status and single-link cards, pinned above Settings in the sidebar (#270, #271, #272).
- Tools: redesigned page with a tool detail page and run form, Runnable badges from TES verification, unavailable tools hidden by default (#265, #268, #269).
- Dataset Catalog: reference-manifest rows shown read-only and grouped under assemblies (#289, #291).
- Account: My files on Membership & storage; storage usage never shows 0% or rounds sizes up (#263, #264).

### Services and compose
- Healthchecks for the 26 services that had none (#275).
- Pass `SKILLS_SHADOW_VALIDATION` to celery-worker, default off (#262).

### Backups
- MySQL dumps are encrypted to an age recipient, with no plaintext mode (#273); optional encrypted accounts and grants dump (#274); per-job extra mysqldump flags (#279); dump the live MySQL instance with a read-only account and a password file (#266).

### Docs
- v0.8.2 known issues: only the two ARM64 builds are qualified (#259); architecture diagram in the README.

### Release metadata
- Bump the Studio application version and Sentry release identifiers to 0.9.0.

---
## v0.8.2-beta — Edge Hardening, IDE Access & Stability

### Security
- Enforce P0 admin route gates, gate P1 operator proxies and guard P2 operator pages (#238, #240).
- Router: deny the public agent-run API and Workbench self-signup/email pages (Workbench #784, #785) (#246); commit the live OPA closure so `/_svc/opa` returns 404 (#247); serve `workbench.omnibioai.org` with the Workbench deny rules (#248).
- docker-socket-proxy: deny `VolumesFrom`, `container:`/named networks, `EndpointsConfig`, sysctls, host cgroupns and socket/daemon-state binds (#229).
- Require `RSTUDIO_PASSWORD` instead of falling back to a fixed password; ignore `.env` backup files (#232, #235).

### IDE access
- Gate the IDE routes on a Studio session with IDE permission; keep IDE redirects on HTTPS behind cloudflared (#224).
- Serve JupyterLab under `/jupyter/` with a server-side token (#226); open VS Code (#230) and RStudio (#232) without their own logins, with RStudio reachable only through the router and `data/` mounted read-only.
- Persist the Jupyter, RStudio and VS Code home directories in named volumes (#226).

### Studio UI
- Redesign navigation and home, add a browser routing layer and a runtime tool-outage notice (#237).
- Put Data Manager and Dataset Ingest on the home page and point the Auth Service tile at its health page (#233).
- Rename the Agent mode to "Run analyses" (#242).
- 44px touch targets for the ADMIN toggle, Settings entry and footer links (#256).
- Display the Studio version in the footer and Logs page (#222).

### Services and compose
- Run Workbench with gunicorn and add Workbench and celery-worker healthchecks; requires a Workbench image with Workbench #790 (#251).
- Give celery-worker the bio-agent service credential, fixing `auth_unavailable` for BioQueryAI analyses (#252).
- Refresh and retry TES requests on 401 (#236); validate web licenses through the Auth endpoint (#234); canonicalize Auth license wiring (#241).
- Persist launcher workspace manifests in a named volume (#223); configure tenant provisioning services (#231); mount reference data and populate the dataset catalog.

### Tests, CI and docs
- Update UI tests for the collapsed ADMIN nav and gated Metrics route; serve `/__studio-runtime-config.js` from the test servers (#255, #257).
- Local CI runs the P0/P1 admin route authorization steps like `ci.yml` (#253).
- Route labelled issues, milestones and releases to the Discord router (#243, #244).
- Docker API proxy profiles design (#228); mark v0.2.0-beta withdrawn (#239).

### Release metadata
- Bump the Studio application version and Sentry release identifiers to 0.8.2.

---
## v0.8.1-beta (2026-10-31) — Desktop Authentication & Electron Hardening

### Fixed
- Display the Studio application version consistently as v0.8.1 in the sidebar, header, login, and Settings About view.
- Correct the UI renderer test to import the omics renderer registry from its owning module.

### Release metadata
- Align the documented current Studio version and Sentry release identifiers with v0.8.1.
- Publish checksum-verified Linux ARM64 AppImage and DEB beta artifacts.

---
## v0.8.0-beta (2026-09-27) — Platform Consolidation & Security Hardening

This release consolidates the ecosystem and hardens its security foundation.
It is HIPAA-aligned technical-readiness hardening, not a HIPAA compliance or
certification claim.

### Platform consolidation
- All ecosystem repositories consolidated onto clean `main` branches

### Security and identity
- Fail-closed behavior when token-revocation state is unavailable (Auth, Control Center)
- HMAC-signed IAM identity caches (API Gateway, Billing, LIMS, Model Registry)
- Workbench plugin API authorization and run-ownership enforcement; insecure dev object routes removed; sensitive-data egress gate for external LLMs
- Dedicated service-only credentials for delegated TES → ToolServer execution and registration
- Owner-scoped TES personal runs and fail-closed TES work-dir isolation
- RStudio and VS Code host ports restricted to loopback; Dev Hub RAG router bypass closed
- Frontend builds guarded against secret-bearing `VITE_` variables; RAG/Jupyter/Launcher build-time token exposure removed

### Audit and integrity
- Auth audit integrity signing and audit-atomic Auth mutations
- Least-privilege `audit_reader` / `audit_writer` database identities for security-audit
- Audit-delivery failures made observable instead of silent

### Redis and runtime
- Per-service least-privilege Redis identities across TES, API Gateway, Control Center, Workbench, LIMS, and audit health reader
- Canonical Redis ACL bootstrap (`redis-acl-init`) and finalized ACL startup topology
- Protected Redis backup workflow with ACL-state verification and restore verification; Redis exporter `CONFIG` access removed
- Encrypted MySQL backups with restore proof; least-privilege interaction DB identity

### Tools, workflows, and plugins
- Scaffold reference-db plugins replaced with real implementations; plugin registry duplicates repaired
- Plugin READMEs standardized across the Workbench plugin catalog
- Licensed reference-db credentials passed to Workbench; Neo4j Browser embedded securely

### Documentation and operations
- Test-suite documentation improved across repositories
- Service catalog (`docs/SYSTEM_ARCHITECTURE.md`) updated for `redis-acl-init`
- CI placeholder environment updated for the compose variables introduced by the Redis ACL, audit, and delegated-execution work, restoring the release pipeline

### Known / deferred to v0.9.0
Remaining Trusted Tool Catalog verification, multi-tenant production
validation, and HIPAA-aligned technical-readiness evidence closure are
intentionally carried forward to v0.9.0, tracked in
[#100](https://github.com/OmniBioAI/omnibioai-studio/issues/100).

---
## v0.7.1 erratum (2026-09-14)

A post-release audit verified every v0.7.1 claim below against real evidence
(merged PRs, live container state, running code, passing tests). One claim
did not hold up as originally written:

- **"Hardened Neo4j: credential rotation, ..."** — the network-restriction
  and tile-gating parts (below) were genuinely done for the v0.7.1 release.
  The **credential-rotation part was not actually true when originally
  published**: `NEO4J_PASSWORD` had been added to `.env.example` and the
  container's env, but nothing had ever executed the rotation against the
  already-initialized data volume (`NEO4J_AUTH` only takes effect on a
  fresh volume), and the live instance's real credential no longer matched
  *any* documented value — old default or "new" placeholder. **This has
  now been genuinely rotated** (2026-09-14): the stale system/auth database
  was reset, a newly generated strong password was set, verified live (old
  credentials confirmed rejected, new one confirmed accepted, real graph
  data — 138,621 nodes — confirmed intact throughout), and propagated to
  every consumer (`rag`, `control-center`). Access-gated remote entry via
  Cloudflare Access could not be verified either way from this repo — it's
  infra-level, tracked for follow-up.

Everything else in v0.7.1 (SSRF fix, info-disclosure fix, the nginx fixes,
the 6 admin views, the documentation rewrite) was independently verified
against real merged commits, running code, and passing tests, and stands
as originally written.

---
## v0.7.1 (2026-09-12)

### Security
- Closed an SSRF exposure in toolserver by routing outbound calls through the authenticated gateway
- Closed an information-disclosure surface in Control Center
- Hardened Neo4j: network access restriction, tile gating on `platform.manage_infra` — credential rotation was documented but not actually executed at release time; see the 2026-09-14 erratum above

### Added
- Compliance Center, Audit Explorer, Audit Logs, API Keys & Service Accounts, Security Posture, and Billing (Usage/Overview) admin views — each backed by real API clients and real backend routes/services (verified 2026-09-14: real proxying to omnibioai-security-audit, a real SQLAlchemy-backed compliance service, 69 passing backend tests)

### Fixed
- Fixed recurring nginx proxy bugs affecting RAG, Jupyter, RStudio, and VS Code
- Found and fixed real correctness bugs in the plugin execution layer

### Documentation
- Rewrote documentation for 28+ plugins and core services to reflect verified, not assumed, behavior

---
## v0.7.0 (2026-08-07)

### New Features
- 🔐 Unified license key system (OMNI-XXXX-XXXX-XXXX-XXXX)
  → One key works for web + desktop
  → Auto-creates user on first validation
  → Same JWT as OAuth login
- 🌐 webstudio.omnibioai.org fully working
  → License key login enforced
  → All workbench pages loading correctly
  → Service worker fixed
  → nginx routes fixed (/license/, /roles/)
  → Control Center JWT cookie fallback
- 👥 Team expansion
  → Dr. Rajnish Kumar (Scientific Consultant, SR University)
  → Praveen C.V. Raghavulu (Scientific Advisor, KUMC)
  → About page restructured as company team page
- 🛠 12,110 bioinformatics tools (up from 11,577)
  → 100+ new HTTP API tools added
  → All tools validated (100% clean)
  → 0 duplicates, 0 ToolSpec errors
- 🤖 Tool selection AI improved
  → GPU enabled for Ollama (57x faster: 120s → 2.1s)
  → Accuracy: 0% → 60%
  → Recall@K: 60% → 85%
- 📦 1,000 ARM64 SIF images
- 🔧 Control Center web service added
- 💰 Billing service integrated
- 🔧 Admin Console at admin.omnibioai.org

---
## v0.6.0-beta (2026-07-18)

### New Features
- 🌐 Web version at app.omnibioai.org
- 🔐 SSO/OAuth2 (Google, GitHub, Microsoft)
- 🛡 Cloudflare Access email whitelist
- 🤗 HuggingFace Push button in Model Registry
- 📦 800 ARM64 SIF images
- 🛠 12,000+ bioinformatics tools
- 90 Kubernetes tool definitions
- 1,200 HTTP API tools
- YAML validation fixes

## [0.5.0-beta] - 2026-07-19
### Added
- 225+ bioinformatics/ML plugins updated and tested — full coverage across scRNA-seq, WGS, WES, proteomics, spatial
- 36M PubMed abstracts indexed for RAG pipeline — 150-domain coverage with PubMedBERT FAISS, BM25 + vector retrieval, RRF reranking, Neo4j knowledge graph
- Enhanced literature AI with full corpus coverage
- 1,025 container images migrated to `ghcr.io/omnibioai` — 225 Docker + 800 ARM64 SIF
- 600+ workflow bundles across Nextflow, WDL, CWL, Snakemake
- Live platform metrics dashboard publicly available at control.omnibioai.org — architecture, codebase stats, and service health
- `omnibioai-dev-hub` RAG index now rebuilds automatically on each Studio release via `check_and_reindex.sh` (hourly cron on spark-70f0)
- Sudoers rule for passwordless dev-hub service restarts post-reindex

### Fixed
- `build_index.py` no longer silently exits 0 on zero-vector runs — now exits non-zero so failed reindex attempts are never mistaken for success
- Dev Hub reindex now runs via `docker exec` inside the container (correct `REPO_BASE=/repos` and `ollama` DNS resolution), rather than on the bare host where neither resolved correctly
- Auth Service port corrected in documentation (was incorrectly listed as :8081, actually :8001)

### Changed
- Beta launch date moved to July 15, 2026, full release July 19, 2026
- README overhauled with corrected port mappings, reconciled tool/service counts, and a live-proof stats link
- Roadmap table updated — v0.5.0-beta marked Current

---

## [0.4.0-beta] - 2026-07-03
### Added
- Screenshots added to README (Mode, Workbench, LLM, Cloud, HPC, Launch, Services, IDE Services, Logs, Jobs, Settings, Bug Report)
- `packages/` directory — design-tokens and ui bundled as regular files for CI reproducibility
- `package-lock.json` now tracked in git for deterministic CI installs
- `exports` field added to `@man4ish/design-tokens` package.json for vite/rolldown subpath resolution
- Dummy `.env` creation step in CI lint job to fix docker compose validation
- `npx cross-env` used in CI build:ui step for cross-platform compatibility
### Fixed
- Version strings unified across all UI components (was v0.1.0/v0.2.0, now v0.4.0 everywhere)
  - `src/ui/App.jsx` — top-right badge
  - `src/ui/components/Sidebar.jsx` — sidebar logo
  - `src/ui/pages/Settings.jsx` — About panel Studio Version
  - `src/ui/pages/Logs.jsx` — startup log message
- CI lint job failing due to missing `.env` (MACHINE_DIR, DB_INIT_DIR, DATA_DIR, WORK_DIR blank)
- CI build-ui failing with `cross-env: command not found`
- CI build-ui failing with rolldown native binding error (ARM64 lock file used on x64 runner)
- `@man4ish/design-tokens/tokens.css` unresolvable in CI (packages were git submodules, not regular files)
- X11 forwarding for Electron app over SSH — XQuartz + ForwardX11Trusted + XAuthLocation in ~/.ssh/config
- Electron GPU errors over X11 (`--disable-gpu --disable-software-rasterizer --in-process-gpu` flags added to dev script)
### Changed
- `npm run dev` now includes `--disable-gpu --disable-software-rasterizer --in-process-gpu` for X11 remote dev
- `packages/omnibioai-design-tokens` and `packages/omnibioai-ui` moved into repo (were external `file:../` references)
- README.md fully regenerated from actual app screenshots and live service data
- `docs/screenshots/` directory added with 15 annotated screenshots

---
## [0.3.0-beta] - 2026-06-10

### Added
- Auto-updater (electron-updater) — in-app update banner and one-click restart to install
- CI/CD across all 28 ecosystem repos
- docker-compose-release.yml and .env.example attached to every release
- SHA256SUMS.txt for all release artifacts
- WDL validation in workflow-bundles CI
- Linux ARM64 builds (AppImage, DEB, RPM) for DGX/Graviton
- Windows NSIS installer now live (was waitlist)
- Screenshots in README (Control Center, Health, Coverage, Tool Images)
- License card and ATAC-seq card on landing page
- sync-version GitHub Actions workflow on landing page

### Fixed
- Stray `cd` instruction in launcher Dockerfile
- docker-compose-release.yml using MACHINE_DIR (now portable)
- macOS DMG build failing due to npm socket hang up (added caching)
- Compose validation in CI failing due to missing env vars
- .env committed to git history (purged + secrets rotated)

### Changed
- All download links on omnibioai.org updated to v0.3.0-beta exact filenames
- Release workflow now uses --publish onTag for auto-updater manifests
- jupyter/rstudio/vscode added to release compose (were missing)
- license-server added to release compose

---

## [0.2.0-beta] - 2026-05-28

### Added
- License key system (OMNI-XXXX-XXXX-XXXX-XXXX, 30-day trial)
- Sentry error tracking + in-app bug report button
- Cython IP protection (.so compiled binaries)
- MySQL-backed license server
- Zero-trust security control plane (JWT + RBAC/ABAC)
- API Gateway — single enforced entry point
- HPC Policy Engine — GPU/CPU quota governance
- Security Audit Service — async audit via Redis Streams
- Redis token caching (TTL=300s) with pub/sub invalidation
- RAG V6 FAISS index — persistent vector store
- 500+ bioinformatics tools (350 HTTP API + 144 Slurm)
- Windows NSIS .exe installer

---

## [0.1.0-beta.1] - 2026-05-01

### Added
- Full local stack launch with containerized services
- Live service health monitoring (Control Center)
- Docker image dashboard
- Dev Hub with knowledge graph + RAG UI
- SDK Launcher for OmniBioAI Python SDK
- Mode-aware startup: Local / HPC / Cloud / Hybrid
- LLM configuration: Ollama + Claude API + OpenAI
- Cloud execution: AWS/Azure/GCP Batch + Kubernetes
- HPC execution: Slurm / PBS / LSF via TES
