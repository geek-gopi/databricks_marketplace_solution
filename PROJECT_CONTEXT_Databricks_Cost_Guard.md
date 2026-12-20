# Databricks Cost Guard --- POC Scope, Jira Backlog & Cursor Handover

**Working title:** Databricks Cost Guard --- Data Engineering Workload
Efficiency & Prevention\
**Document status:** Draft for manager discussion\
**Target duration:** 3--4 weeks\
**Delivery approach:** Simulation-first, then live workspace
integration\
**Primary goal:** Demonstrate that the solution can identify inefficient
Databricks workload/resource usage, explain why it matters, estimate
potential savings, and recommend safe actions --- with one narrowly
scoped automated remediation.

------------------------------------------------------------------------

## 1. Executive summary

Databricks Cost Guard is a workspace-native Data Engineering FinOps POC.
It analyses compute, SQL, jobs, notebooks and Lakeflow pipeline usage to
identify avoidable resource consumption and workload-efficiency
regressions.

The POC will combine: - Workspace resource discovery and historical
usage/cost telemetry. - Workload-specific efficiency rules and
historical baselines. - Configurable YAML policies and severity
levels. - Findings with evidence, ownership, estimated impact and
recommended actions. - Dry-run-first remediation with an audit trail. -
A basic dashboard to review resources, findings and potential savings.

### Proposed MVP boundary

**Detection and recommendations across all five workload categories;
deep implementation and one safe automated action for idle interactive
clusters only.**

This keeps the product story broad enough to demonstrate a unified
engine, while keeping the first implementation achievable and safe.

### Success statement

Given synthetic data and, where access permits, real workspace
telemetry, the POC can identify a defined set of waste/efficiency
patterns, produce explainable findings, estimate indicative savings,
apply configurable policies, and demonstrate a controlled remediation
workflow without unexpectedly affecting production workloads.

------------------------------------------------------------------------

## 2. Problem statement and product hypothesis

Databricks provides usage, billing and operational information, but
teams still need to interpret it and translate it into workload-specific
actions. Cost dashboards primarily help explain consumption after it has
occurred. Engineering teams also need help identifying inefficient
patterns, understanding the likely impact, and deciding what to change.

**Hypothesis:** A workload-aware, policy-driven assistant can help Data
Engineering teams detect avoidable consumption earlier, prioritise
issues by impact and risk, and guide engineers toward safer, measurable
improvements.

This POC does **not** claim universal real-time prevention or perfectly
accurate pre-execution cost prediction. System Tables are historical
analytical sources and some data may be delayed. The initial product is
an efficiency detection and prevention-assistance layer, not a
replacement for Databricks billing or monitoring.

------------------------------------------------------------------------

## 3. Proposed workload coverage

  --------------------------------------------------------------------------------------
  Workload category MVP detection            MVP recommendation        Automated action
                                                                       in POC
  ----------------- ------------------------ ------------------------- -----------------
  All-purpose /     Idle duration,           Configure                 **Yes, one use
  interactive       missing/weak             auto-termination,         case:** terminate
  compute           auto-termination         right-size, review usage  explicitly
                    configuration, eligible                            allowlisted idle
                    resource state                                     non-production
                                                                       cluster, dry-run
                                                                       by default

  SQL warehouses    Warehouse idle           Auto-stop/configuration   No
  and SQL workloads periods/configuration;   review, investigate       
                    available query history  expensive or inefficient  
                    indicators such as       queries                   
                    duration and scan volume                           

  Scheduled jobs /  Failed/retried runs,     Investigate retries,      No
  batch ETL         duration anomalies,      input growth, skew,       
                    DBU-per-GB or comparable code/config changes and   
                    efficiency regression    compute sizing            
                    where data exists                                  

  Interactive       Reuse interactive        Detach/stop unused        No separate
  notebooks         compute signals; detect  compute, optimise         notebook
                    idle attached compute    expensive queries         execution agent;
                    where available; query                             reuse compute and
                    indicators where                                   query signals
                    available                                          

  Lakeflow          Pipeline mode and        Review continuous vs      No
  Declarative       available update         triggered/scheduled mode, 
  Pipelines /       history; low throughput  sizing and pipeline       
  streaming         or high resource use     behaviour                 
                    relative to processed                              
                    data where measurable                              
  --------------------------------------------------------------------------------------

### Important measurement caveats

-   DBU/GB, DBU/million rows and DBU/hour are **efficiency indicators**,
    not universal measures of waste. Compare like-for-like workloads and
    account for input size, workload type, data freshness and legitimate
    business changes.
-   Query History and other System Tables may be delayed and do not
    represent every notebook command or every execution event.
-   Serverless and classic compute expose different lifecycle and
    telemetry characteristics.
-   Pipeline recommendations must respect freshness SLAs and streaming
    semantics. Do not assume every pipeline can be changed to an
    AvailableNow or triggered pattern.
-   Estimated savings are indicative. Show the calculation, assumptions
    and confidence rather than presenting estimates as guaranteed
    savings.

------------------------------------------------------------------------

## 4. MVP capabilities and acceptance criteria

### C1. Workspace resource discovery

Discover and normalise supported resources: - Clusters / interactive
compute. - SQL warehouses. - Jobs and task/run metadata. - Pipelines and
update metadata. - Relevant owners, tags and configuration attributes
where permissions and APIs expose them.

**Acceptance criteria** - A workspace validation command reports
authentication status and accessible resource APIs. - Resource discovery
handles pagination and partial permissions. - Each discovered resource
is mapped to a common internal resource model. - Missing fields or
inaccessible resource types are reported as coverage gaps, not silently
treated as zero. - Mock provider supports the same interface for offline
development.

### C2. Usage and cost data ingestion

Use relevant System Tables and supported APIs, subject to workspace
access: - `system.billing.usage` - `system.billing.list_prices` -
`system.compute.clusters` - `system.compute.warehouses` -
`system.compute.warehouse_events` - `system.query.history` -
`system.lakeflow.job_run_timeline` -
`system.lakeflow.job_task_run_timeline` -
`system.lakeflow.pipeline_update_timeline`

**Acceptance criteria** - The solution checks table existence and SELECT
permissions before attempting analysis. - Data freshness and the time
range analysed are visible. - Usage is attributed to resources/workloads
only where the available identifiers support it. - The cost calculation
uses applicable price records and documents assumptions. - No missing
telemetry is interpreted as zero consumption.

### C3. Detection and efficiency engine

Implement deterministic, explainable rules for: 1. Idle interactive
compute. 2. Interactive compute without appropriate auto-termination
settings. 3. SQL warehouse idle/low-activity patterns based on available
events and query data. 4. Job retry/failure patterns. 5. Job duration or
DBU-per-data-volume regression against a comparable baseline. 6.
Expensive SQL query indicators where query history provides sufficient
evidence. 7. Pipeline continuous/triggered mode and
throughput-efficiency observations where measurable. 8. Missing owner /
missing required tags. 9. Production or protected-resource exclusions.

**Acceptance criteria** - Each rule has a unique ID, description,
required input fields, threshold, severity and recommended action. -
Each finding includes evidence, observation window, rule ID and
reason. - Baselines compare comparable workloads and include a minimum
sample requirement. - Rules return `insufficient_data` / `not_evaluated`
when telemetry is missing or insufficient. - Unit tests cover normal,
anomalous, boundary and missing-data scenarios.

### C4. Policy engine

Policies are configured in YAML and separate detection from action
permissions.

Example policy shape:

``` yaml
policies:
  - id: idle-nonprod-cluster
    enabled: true
    resource_type: interactive_cluster
    rule: idle_duration
    severity: medium
    parameters:
      idle_minutes: 120
    exclusions:
      environments: [production]
      tags:
        cost_guard_protected: "true"
    action:
      type: terminate
      mode: dry_run
      requires_approval: true
```

**Acceptance criteria** - Policies can be loaded and validated with
clear errors. - A policy can be enabled/disabled without code changes. -
Thresholds, exclusions, severity and action mode are configurable. -
Production/protected resources are excluded by default. - Dry-run is the
default for every action.

### C5. Findings, impact and recommendations

Every finding should show: - Resource/workload identity and owner (if
known). - Workload category and environment. - Severity and
confidence. - Rule that triggered. - Evidence and observation window. -
Estimated current/avoidable cost where calculable. - Savings estimate
and calculation assumptions. - Recommended action and whether it is
advisory, approval-required or executable.

**Acceptance criteria** - Findings are deduplicated across repeated
scans using a stable identity. - Potential savings are not
double-counted across overlapping findings. - Unknown
owner/cost/telemetry is explicitly labelled. - A user can distinguish
observed cost from estimated avoidable cost.

### C6. Remediation and audit

**Only automated action in MVP:** terminate an idle, explicitly
allowlisted, non-production interactive cluster after policy checks. The
initial mode is dry-run.

**Acceptance criteria** - Dry-run produces the proposed action without
calling a destructive API. - Live execution requires explicit
configuration/approval and a second safety validation immediately before
execution. - Production, protected, tagged-excluded and
unknown-environment resources cannot be terminated. - The action is
idempotent and handles already-terminated resources safely. - Audit
record captures finding ID, resource ID, requested action, actor/service
principal, timestamp, result and reason. - No automatic warehouse
shutdown, SQL cancellation, job disabling or pipeline modification in
this POC.

### C7. Basic user interface and reporting

A small Databricks App or local development UI should provide: - Summary
counts by workload category and severity. - Findings list with
filters. - Finding detail and evidence. - Potential savings summary with
assumptions. - Policy visibility and dry-run action status. - Last scan
time and telemetry coverage.

**Acceptance criteria** - UI can run against mock data locally. - The
same UI can be configured to use live workspace data when credentials
and permissions are available. - Empty states and partial data coverage
are handled clearly. - The UI does not expose secrets or privileged
credentials.

------------------------------------------------------------------------

## 5. Explicitly out of scope for this POC

-   Universal real-time monitoring or prevention of every workload.
-   Guaranteed or exact pre-execution cost prediction.
-   Automatic termination/cancellation of SQL queries, warehouses, jobs
    or pipelines.
-   Automatic changes to production cluster, warehouse, job or pipeline
    configurations.
-   Automatic conversion of continuous pipelines to triggered/scheduled
    execution.
-   Full Slack/Teams approval workflow.
-   Automated GitHub/Azure DevOps pull requests or Terraform/Databricks
    Asset Bundle changes.
-   ML-based anomaly detection or LLM-generated recommendations in the
    first release.
-   Full multi-workspace, multi-cloud enterprise administration.
-   Complete Unity Catalog lineage-based impact analysis.
-   Commercial Marketplace publishing as part of the POC.

These may become follow-on roadmap items after validating customer
value, data availability and security requirements.

------------------------------------------------------------------------

## 6. Proposed technical approach

### Architecture principles

1.  **Simulation-first:** build and test the engine with synthetic
    fixtures before requiring a Databricks workspace.
2.  **Provider abstraction:** use a common provider interface with
    `MockProvider` and `DatabricksProvider`.
3.  **Normalised model:** collectors translate Databricks-specific
    payloads into stable internal models.
4.  **Deterministic rules first:** avoid introducing LLM/ML dependencies
    until rule quality and data coverage are proven.
5.  **Read-only by default:** separate discovery, detection and
    remediation permissions.
6.  **Dry-run by default:** no destructive action without explicit
    opt-in and safety checks.
7.  **Explainability:** every finding must show the evidence and
    calculation behind it.

### Suggested stack

-   Python 3.11+
-   Databricks SDK for Python
-   Databricks SQL Connector where appropriate
-   Pydantic for models and validation
-   PyYAML for policies
-   Pandas only where useful for analysis
-   SQLite for local POC storage; Delta/Unity Catalog tables can be
    evaluated for workspace deployment
-   Streamlit for a quick UI, or the supported Databricks Apps framework
    after validating the deployment path
-   Pytest for automated tests
-   Cursor for scaffolding, implementation assistance, test generation
    and documentation

Avoid adding MLflow, LangChain, vector databases or LLM services in the
first POC unless a specific validated requirement emerges.

### Suggested repository structure

``` text
databricks-cost-guard/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── providers/
│   │   ├── base.py
│   │   ├── mock_provider.py
│   │   └── databricks_provider.py
│   ├── collectors/
│   │   ├── compute_collector.py
│   │   ├── warehouse_collector.py
│   │   ├── job_collector.py
│   │   ├── query_collector.py
│   │   └── pipeline_collector.py
│   ├── engine/
│   │   ├── normalizer.py
│   │   ├── detection.py
│   │   ├── baseline.py
│   │   ├── cost_calculator.py
│   │   ├── policy_engine.py
│   │   └── severity.py
│   ├── remediation/
│   │   ├── executor.py
│   │   ├── safety.py
│   │   └── audit.py
│   ├── models/
│   ├── storage/
│   └── ui/
├── config/
│   ├── policies.yaml
│   └── settings.yaml
├── mock_data/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
├── scripts/
│   ├── validate_workspace.py
│   ├── inspect_system_tables.py
│   └── inspect_workspace_resources.py
├── docs/
│   ├── architecture.md
│   ├── prerequisites.md
│   ├── api_inventory.md
│   └── feasibility_report.md
├── requirements.txt
├── .env.example
├── .gitignore
├── app.yaml
└── README.md
```

------------------------------------------------------------------------

## 7. Jira backlog proposal

Create one Jira Epic for the POC and the following child tasks/stories.
The order below is the recommended implementation sequence. Adjust story
points to your team's estimation scale.

### EPIC: Databricks Cost Guard --- Workload Efficiency POC

**Epic goal:** Build a simulation-first, workspace-integrated POC that
detects Databricks workload inefficiencies, estimates potential savings
and provides policy-governed recommendations with one safe remediation
path.

**Epic acceptance criteria** - All five workload categories have at
least one defined detection/recommendation path or a documented
telemetry limitation. - Mock mode demonstrates end-to-end detection,
policy evaluation, findings and reporting. - Live workspace mode
validates access and collects available telemetry. - At least one
controlled remediation is demonstrated in dry-run; live execution is
optional and only with explicit approval in a safe non-production
environment. - Demo includes test evidence, known limitations and a
follow-on roadmap.

### Suggested Jira tasks, in sequence

  -----------------------------------------------------------------------------------
              Order Jira issue title        Type          Priority      Estimate
  ----------------- ----------------------- ------------- ------------- -------------
                  1 Finalise MVP scope,     Task          Highest       0.5--1 day
                    assumptions and success                             
                    metrics                                             

                  2 Validate Databricks     Task          Highest       0.5--1 day
                    workspace prerequisites                             
                    and permissions                                     

                  3 Create repository,      Task          Highest       0.5 day
                    Python environment and                              
                    project scaffolding                                 

                  4 Define architecture,    Story         Highest       1 day
                    provider interface and                              
                    normalised data models                              

                  5 Create synthetic        Task          Highest       0.5--1 day
                    fixtures for clusters,                              
                    warehouses, jobs,                                   
                    queries and pipelines                               

                  6 Implement MockProvider  Story         Highest       0.5--1 day
                    and data-loading                                    
                    pipeline                                            

                  7 Implement idle          Story         Highest       1 day
                    interactive compute                                 
                    detection                                           

                  8 Implement YAML policy   Story         Highest       1 day
                    schema, validation and                              
                    exclusions                                          

                  9 Implement findings      Story         High          1 day
                    model, severity,                                    
                    evidence and                                        
                    deduplication                                       

                 10 Implement indicative    Story         High          1 day
                    cost and savings                                    
                    calculator                                          

                 11 Implement SQL warehouse Story         High          1 day
                    idle and                                            
                    query-efficiency checks                             

                 12 Implement job           Story         High          1--1.5 days
                    retry/failure and                                   
                    efficiency-regression                               
                    checks                                              

                 13 Implement notebook      Task          Medium        0.5 day
                    signals using shared                                
                    compute/query telemetry                             

                 14 Implement Lakeflow      Story         Medium        1 day
                    pipeline efficiency                                 
                    observations                                        

                 15 Build workspace         Task          Highest       1 day
                    validation and System                               
                    Tables inspection                                   
                    scripts                                             

                 16 Implement               Story         High          1--2 days
                    DatabricksProvider and                              
                    resource discovery                                  
                    collectors                                          

                 17 Integrate available     Story         High          1--2 days
                    System Tables and cost                              
                    attribution                                         

                 18 Implement remediation   Story         Highest       1 day
                    safety checks and                                   
                    dry-run executor                                    

                 19 Implement allowlisted   Story         Medium        1 day
                    idle non-production                                 
                    cluster termination                                 

                 20 Implement audit logging Story         High          0.5--1 day
                    for findings and                                    
                    remediation attempts                                

                 21 Build basic dashboard   Story         High          1--2 days
                    and findings view                                   

                 22 Run end-to-end tests    Task          Highest       1--2 days
                    and validate                                        
                    false-positive/safety                               
                    cases                                               

                 23 Deploy/run in target    Task          High          1 day
                    Databricks workspace                                
                    and document gaps                                   

                 24 Prepare demo, results,  Task          High          0.5--1 day
                    limitations and                                     
                    next-phase proposal                                 
  -----------------------------------------------------------------------------------

**Note:** Estimates are indicative engineering effort, not committed
dates. Some tasks can run in parallel after the model/provider
interfaces are agreed. If the timeline is only three weeks, prioritise
tasks 1--12, 15--20, 21--22; keep pipeline/notebook coverage advisory
and defer live remediation if the workspace is not ready.

### Key Jira story acceptance criteria

**Story: Idle interactive compute detection** - Given a resource with
sufficient activity/lifecycle telemetry, detect when it exceeds the
configured idle threshold. - Include resource ID, name, owner/tags if
available, last activity/observation evidence and threshold. - Exclude
production and protected resources. - Do not create a finding if
required telemetry is missing; report insufficient data. - Unit tests
cover below threshold, above threshold, missing activity and exclusions.

**Story: YAML policy engine** - Load and validate policies at
application startup or scan time. - Reject invalid resource types, rule
names, parameters and action modes with actionable errors. - Apply
environment/tag exclusions before action eligibility. - Default every
action to dry-run. - Unit tests cover valid, invalid, disabled and
excluded policies.

**Story: Cost and savings calculator** - Use available usage and price
records with a documented attribution method. - Separate observed cost
from estimated avoidable cost. - Show time window, assumptions and
confidence/limitations. - Avoid double-counting overlapping findings. -
Return unknown/not-calculable when required data is missing.

**Story: Databricks workspace validation** - Validate workspace
authentication and current identity. - Check the
availability/permissions of required APIs and System Tables. - Record
workspace cloud/region and relevant feature availability. - Produce a
human-readable report listing passed checks, failed checks and
permission gaps. - Never print tokens, secrets or sensitive
configuration values.

**Story: Safe cluster remediation** - Only target explicitly allowlisted
non-production interactive clusters. - Require configured idle threshold
and all safety checks to pass. - Dry-run is the default. - Live action
requires explicit opt-in and approval. - Record the action request and
result in the audit log. - Tests prove production/protected resources
cannot be targeted.

------------------------------------------------------------------------

## 8. 3--4 week delivery plan

### Week 1 --- Foundation and simulation

-   Confirm scope and acceptance criteria with manager.
-   Validate workspace availability, Unity Catalog, System Tables and
    permissions.
-   Create repository, environment, architecture and normalised models.
-   Create synthetic fixtures and MockProvider.
-   Implement first vertical slice: idle cluster → finding → policy →
    savings estimate → dry-run action.

**Milestone:** Working local simulation with explainable idle-compute
findings.

### Week 2 --- Detection and cost intelligence

-   Add warehouse and SQL checks.
-   Add job retries/failures and comparable-workload efficiency
    baselines.
-   Add notebook signals through shared telemetry.
-   Add pipeline advisory checks where data is available.
-   Implement cost attribution and savings assumptions.
-   Add unit tests and missing-data handling.

**Milestone:** Mock mode covers all five workload categories at the
agreed depth.

### Week 3 --- Databricks integration and safety

-   Configure CLI/SDK authentication.
-   Run workspace validation and System Tables inspection.
-   Implement live resource discovery and available telemetry
    collectors.
-   Compare live output against mock model.
-   Implement remediation safety, dry-run and audit.
-   Only if safe test resources and permissions exist, demonstrate
    allowlisted non-production cluster termination.

**Milestone:** Live read-only integration plus a verified dry-run
remediation flow.

### Week 4 --- UI, validation and demo

-   Build basic dashboard and findings details.
-   Run end-to-end tests and test safety exclusions.
-   Validate cost attribution and telemetry coverage.
-   Document limitations and unsupported data sources.
-   Prepare demo and next-phase recommendations.

**Milestone:** Demonstrable POC with test evidence, coverage report and
roadmap.

------------------------------------------------------------------------

## 9. Prerequisites and dependencies

### Required to start local development

-   Cursor access.
-   Python 3.11+.
-   Git repository.
-   Ability to install Python dependencies.
-   No Databricks workspace is required for the simulation-first phase.

### Required for live integration

Ask the workspace/account administrator to confirm: - Workspace URL,
cloud and region. - User or service principal identity for the POC. -
Permission to list/read relevant compute, warehouse, job and pipeline
resources. - Unity Catalog availability and access to the `system`
catalog. - SELECT access to relevant System Tables, especially billing,
compute, query and Lakeflow tables where available. - Permission to use
an SQL warehouse for validation queries. - Availability and permission
model for Databricks Apps if deploying the UI there. - A safe
non-production test cluster and approval for the one proposed
remediation, if live remediation is to be demonstrated. - Approved
secret management and service principal approach for deployment.

### Important Free Edition limitation

If the only available environment is Databricks Free Edition, use it for
learning, SQL exploration and supported simulation/integration checks.
Do not assume it can validate classic all-purpose cluster
lifecycle/remediation, enterprise permissions, all workload types or
commercial Marketplace publication. Confirm current edition capabilities
in the actual workspace before committing those tests. A paid or
organisation-managed non-production workspace may be needed for full
validation.

### Security requirements

-   Never hardcode tokens, passwords or client secrets.
-   Do not commit `.env` or credential files.
-   Use least privilege.
-   Keep live collection read-only initially.
-   Keep remediation disabled by default.
-   Do not test destructive actions on shared or production resources.
-   Log actions and outcomes without logging secrets.

------------------------------------------------------------------------

## 10. Risks, assumptions and decision points for manager

  -----------------------------------------------------------------------
  Topic                   Risk / question         Proposed handling
  ----------------------- ----------------------- -----------------------
  System Tables           Tables may be           Validate in Week 1;
  availability            unavailable, restricted build mock mode
                          or delayed              independently

  Workspace permissions   Read or action APIs may Start read-only;
                          require admin approval  request least-privilege
                                                  access

  Cost attribution        Usage may not map       Show attribution
                          cleanly to every        confidence and unknown
                          workload                values

  Baseline quality        Workloads may not be    Compare by job/task and
                          comparable              similar workload shape;
                                                  minimum sample size

  False positives         Normal workload changes Explain evidence,
                          can look inefficient    configurable thresholds
                                                  and exclusions

  Remediation risk        Stopping compute can    One allowlisted
                          interrupt work          non-production action;
                                                  dry-run first

  Free Edition            May not expose required Treat as development
  restrictions            compute types or admin  environment, not full
                          controls                acceptance environment

  Scope creep             Five workload types can One shared engine and
                          become five separate    common finding model;
                          products                advisory depth varies

  Marketplace viability   POC success does not    Validate with internal
                          prove buyer demand      delivery teams and
                                                  potential customers
                                                  before productisation
  -----------------------------------------------------------------------

### Questions to settle with manager

1.  Is the primary objective an internal FinOps accelerator, a reusable
    client solution, or a Databricks Marketplace product?
2.  Which customer/workspace profile should the POC target first?
3.  Can we get a non-production organisation-managed Databricks
    workspace with System Tables and API access?
4.  Is the five-category coverage acceptable if only interactive compute
    has a remediation demonstration?
5.  Should the first release focus on AWS Databricks, or should the
    design remain cloud-neutral while implementation targets one cloud?
6.  What measurable success metric matters most: findings accuracy,
    estimated savings, engineering time saved, reduced idle spend, or
    customer adoption?
7.  Who can validate the findings with real workloads and confirm that
    recommendations are operationally safe?
8.  Is there a potential client or internal project where we can test
    the solution after the POC?

------------------------------------------------------------------------

## 11. Suggested demo scenarios

Use synthetic fixtures first; only use live resources with permission.

1.  **Idle interactive cluster:** exceeds configured idle threshold;
    show evidence, estimated avoidable spend and dry-run termination.
2.  **Protected production cluster:** same idle signal but excluded by
    policy; show why action is blocked.
3.  **Idle SQL warehouse:** show idle-window evidence and auto-stop
    recommendation.
4.  **Job efficiency regression:** comparable job has increased DBU/GB
    or duration; show baseline and anomaly evidence.
5.  **Retry-heavy job:** show repeated failures/retries and
    recommendation to investigate.
6.  **Expensive query:** show query duration/scan evidence where query
    history supports it.
7.  **Continuous pipeline with low throughput:** show advisory
    recommendation to review operating mode and freshness SLA.
8.  **Missing telemetry/owner:** show that the engine reports unknown or
    insufficient data rather than inventing a finding.

------------------------------------------------------------------------

## 12. Product metrics for the POC

Track: - Number of resources discovered by category. - Percentage of
discovered resources with sufficient telemetry. - Number of findings by
rule and severity. - Finding precision based on manual review of test
cases. - Percentage of findings with owner and cost attribution. -
Estimated avoidable cost, clearly labelled as indicative. - Number of
recommendations accepted/rejected during review. - Number of remediation
attempts, dry-run outcomes and blocked actions. - False-positive cases
and reasons. - Time required to run a scan and produce a report.

Do not claim realised savings unless an action was actually performed
and the before/after consumption was measured over a fair comparison
window.

------------------------------------------------------------------------

## 13. Cursor handover: how to use this document

Place this file at the root of the repository as `PROJECT_CONTEXT.md`.
In Cursor, attach/reference the file and use the following prompt.

### Initial Cursor prompt

``` text
Read PROJECT_CONTEXT.md fully. Treat it as the project charter and source of truth for the Databricks Cost Guard POC.

You are acting as a senior Python engineer and solution architect. Help me implement this project incrementally, not as a one-shot code dump.

Before writing implementation code:
1. Summarise the proposed scope, architecture, key risks and dependencies.
2. Identify ambiguities or contradictions in the document. Do not silently invent answers.
3. Propose a small implementation plan for the first vertical slice:
   synthetic idle interactive cluster -> normalised resource -> detection finding -> YAML policy evaluation -> indicative savings calculation -> dry-run remediation -> audit record.
4. Propose the initial data models, provider interfaces and test cases.
5. List the files you intend to create or modify.

Engineering constraints:
- Python 3.11+.
- Use type hints, clear module boundaries, logging and configuration.
- Keep Databricks-specific API logic behind a provider/adapter interface.
- Implement MockProvider first so the project works without a Databricks workspace.
- Do not assume System Tables, APIs, fields or permissions exist until validated.
- Do not hardcode credentials, tokens, workspace URLs or secrets.
- Do not implement destructive actions in the first coding step.
- Dry-run must be the default for every remediation action.
- Production and protected resources must be excluded by default.
- Missing or delayed telemetry must produce an explicit unknown/insufficient-data state, not a zero value.
- Cost and savings calculations must expose assumptions and must not claim guaranteed savings.
- Prefer deterministic and explainable rules. Do not add an LLM, ML model, LangChain or vector database unless I explicitly approve it.
- Add unit tests with every meaningful implementation.
- Keep the code simple enough for a 3–4 week POC.

Work in small steps. For the first response, do not generate the entire application. Return the architecture review, questions, first-slice plan, proposed models/interfaces, test cases and file list. Wait for my approval before implementing.
```

### Follow-up prompts for Cursor

**After approving architecture**

``` text
Implement only the project skeleton, configuration loading, logging, core Pydantic models and provider interfaces described in PROJECT_CONTEXT.md. Do not implement Databricks API calls or remediation yet. Add tests and a README section explaining how to run the mock project.
```

**Implement the first vertical slice**

``` text
Implement the synthetic idle interactive cluster vertical slice only: load fixtures through MockProvider, normalise resources, evaluate the idle-duration rule, apply YAML policy and exclusions, calculate an indicative savings estimate, produce a dry-run action and persist an audit record. Add unit tests for threshold boundaries, missing telemetry, production exclusion, protected tags and repeated scans. Do not call any Databricks API.
```

**Validate Databricks feasibility**

``` text
Review the current Databricks integration plan against the actual workspace capabilities and official API/System Tables documentation. Do not assume a table or field exists. Create a feasibility checklist and an API inventory containing endpoint/table, purpose, required permissions, fields needed, pagination, expected delay, and validation query or test. Keep all integration read-only.
```

**Implement live integration after validation**

``` text
Implement only the Databricks provider collectors that were confirmed in the workspace feasibility report. Keep the normalised models and detection engine independent of Databricks response schemas. Add mocked API response tests, pagination handling, permission-error handling and safe logging. Do not implement remediation.
```

**Prepare demo**

``` text
Using PROJECT_CONTEXT.md and the implemented code, prepare a repeatable POC demo: seed mock data, run a scan, show findings and savings assumptions, demonstrate production exclusions and dry-run remediation, and export a concise validation report. Clearly distinguish simulated results from live workspace results.
```

------------------------------------------------------------------------

## 14. First actions before the manager meeting

1.  Create a Jira Epic using the title and goal in Section 7.
2.  Add the first five tasks only initially: scope confirmation,
    workspace validation, repo setup, architecture/models and synthetic
    fixtures.
3.  Take Sections 1--5 and 10 into the manager discussion.
4.  Confirm target workspace, business objective, success metric and
    remediation boundary.
5.  After agreement, create the remaining Jira stories and estimate them
    with the team.
6.  Start implementation with the mock idle-cluster vertical slice; do
    not wait for workspace access to begin.

## 15. Recommended decision to propose

Approve a 3--4 week POC with: - Five workload categories represented in
the common detection/recommendation framework. - Deep detection
implementation prioritised for interactive compute, SQL and batch
jobs. - Notebook coverage through shared compute/query telemetry. -
Pipeline coverage as advisory where telemetry supports it. - One safe,
allowlisted, non-production interactive-cluster remediation, dry-run by
default. - Simulation-first development with live read-only integration
once workspace access is validated. - No LLM/ML, full external
integrations or production automation in the first POC.

This is the recommended balance between a credible product
demonstration, practical delivery within the timebox, and operational
safety.
