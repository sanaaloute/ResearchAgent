# API Contract — Deep Research SaaS (v1)

Base URL: `/api/v1`. Auth: `Authorization: Bearer <access_token>` or `X-API-Key: <key>`.
All list endpoints support `?limit=&offset=` and return `{items: [...], total: n}`.
IDs are UUID strings. Errors: `{"detail": "..."}` with proper HTTP codes.

## Auth (`/auth`)
- `POST /auth/register` `{email, password, full_name, organization_name?}` → `{user, tokens}` (creates org if name given)
- `POST /auth/login` `{email, password}` → `{user, tokens}`
- `POST /auth/refresh` `{refresh_token}` → `{tokens}` (rotating)
- `POST /auth/logout` `{refresh_token}` → 204
- `GET /auth/me` → `User`
- `GET /auth/oauth/{google|github}` → 302 redirect; `GET /auth/oauth/{provider}/callback?code=...` → `{user, tokens}`

`tokens = {access_token, refresh_token, token_type: "bearer", expires_in: int}`
`User = {id, email, full_name, is_active, is_superadmin, created_at}`

## Organizations (`/orgs`)
- `GET /orgs` (mine), `POST /orgs {name, slug?}`, `GET /orgs/{id}`, `PATCH /orgs/{id}`
- `GET /orgs/{id}/members`, `POST /orgs/{id}/members {user_email, role}`, `PATCH /orgs/{id}/members/{user_id} {role}`, `DELETE /orgs/{id}/members/{user_id}`
- Org roles: `owner | admin | member | viewer`
- `GET /orgs/{id}/teams`, `POST /orgs/{id}/teams {name}`, `POST /orgs/{id}/teams/{tid}/members {user_id}`, `DELETE .../members/{user_id}`
- `POST /orgs/{id}/invitations {email, role}` → invite token; `POST /auth/accept-invite {token, password, full_name}`

## Workspaces (`/workspaces`)
- `GET /workspaces?org_id=`, `POST /workspaces {org_id, name, description?}`, `GET/PATCH/DELETE /workspaces/{id}`
- `GET/POST /workspaces/{id}/members`, `DELETE /workspaces/{id}/members/{user_id}`
- Workspace roles: `owner | editor | viewer`

## Documents (`/workspaces/{wid}/documents`)
- `POST /workspaces/{wid}/documents` multipart `file` → `Document` (async ingestion; status transitions `uploaded → parsing → ready | failed`)
- `GET /workspaces/{wid}/documents?folder_id=&q=&sort=` — `folder_id=root` = unfiled documents (omitted = all), `q` = case-insensitive filename substring, `sort` ∈ `created_at_desc|name_asc|size_desc` (default `created_at_desc`)
- `POST /workspaces/{wid}/documents/move {document_ids: [...], folder_id: string|null}` → `{moved: n}` (`folder_id: null` = workspace root)
- `GET /documents/{id}`, `GET /documents/{id}/preview` (parsed markdown text + chunks)
- `POST /documents/{id}/reindex`, `DELETE /documents/{id}`
- `Document = {id, workspace_id, folder_id?, filename, content_type, size_bytes, status, error?, page_count?, chunk_count, created_at}`

## Folders (`/workspaces/{wid}/folders`)
- `GET /workspaces/{wid}/folders` → flat array of all folders in the workspace (the root view is "My documents")
- `POST /workspaces/{wid}/folders {name, parent_id?}` → 201 `Folder` (409 on duplicate sibling name)
- `PATCH /folders/{id} {name?, parent_id?}` — rename and/or move (`parent_id: null` = root; 400 when the move would create a cycle)
- `DELETE /folders/{id}` → 204 (409 while the folder holds documents or subfolders)
- `Folder = {id, workspace_id, parent_id?, name, created_at}`

## Research (`/workspaces/{wid}/research`)
- `POST /workspaces/{wid}/research {question, use_internet?: bool, document_ids?: [...], folder_ids?: [...]}` → `ResearchRun` (folder ids expand to their descendant folders' ready documents; both unset = whole workspace)
- `GET /research/{run_id}` → run with `status: pending|running|awaiting_review|completed|partial|failed`, `report_markdown?`, `claims?`, `limitations?`, `document_selection?: {document_ids, filenames}`
- `GET /research/{run_id}/events` (SSE: `{type: "node", node, status, ts}` progress events, `{type: "report_token", text, ts}` live draft-streaming tokens, plus run lifecycle events)
- `POST /research/{run_id}/resume {action: "approve"|"reject", feedback?: string}`
- `GET /research/{run_id}/trace` → execution trace

## Chat (`/workspaces/{wid}/conversations`)
- `POST /workspaces/{wid}/conversations {title?, document_ids?: [...]}` → `Conversation` (optional retrieval scope)
- `GET /workspaces/{wid}/conversations`, `GET /conversations/{id}` (with messages)
- `POST /conversations/{id}/messages {content, document_ids?: [...]}` → SSE stream `{type: token|citations|done}` (answer always cited; a per-message scope overrides the conversation scope, both unset = whole workspace)
- `DELETE /conversations/{id}`

## Capabilities (`/documents/{id}/...`, async → returns result object)
- `POST /documents/{id}/summarize {style?: brief|detailed}`
- `POST /workspaces/{wid}/compare {document_ids: [..], aspects?: [..]}`
- `POST /documents/{id}/key-points`, `POST /documents/{id}/timeline`
- `POST /documents/{id}/translate {target_language}`
- `POST /documents/{id}/convert {target_format: markdown|docx|pdf}` → download URL

## Reports
- `GET /workspaces/{wid}/reports`, `GET /reports/{id}`
- `GET /reports/{id}/export?format=markdown|json|html|pdf|docx` → file download

## Settings (`/settings`)
- `GET /settings/llm` → `{provider, model}` — the user's selection from the platform-managed catalog
- `PUT /settings/llm {provider, model}` — providers come from the catalog (`openai|anthropic|gemini|openrouter|deepseek|groq|mistral|ollama|tokenfree|kimi`); 403 when the model's tier exceeds the caller's plan
- `GET /settings/providers` → `[{id, label, models: [{id, label, tier}]}]` — the catalog filtered to the caller's plan tier (`basic|standard|professional`); credentials stay server-side (configured via `API_LLM_CATALOG_JSON`) and are never returned

## API Keys (`/api-keys`)
- `POST /api-keys {name, scopes?: [..]}` → `{id, key}` (key shown once)
- `GET /api-keys`, `DELETE /api-keys/{id}`

## Billing (`/billing`)
- `GET /billing/plans` → `[{id, name, price_monthly, max_llm_tier: basic|standard|professional, quotas: {documents, storage_mb, research_runs_monthly, tokens_monthly, seats}}]`
- `GET /billing/subscription`, `POST /billing/subscription {plan_id}` (internal plan change — the no-Paddle fallback)
- `GET /billing/usage` → current-period usage vs quotas
- `POST /billing/checkout {plan_id, org_id?}` (owner) → `{checkout_url}` — Paddle hosted checkout (transaction); 503 when Paddle is unconfigured, 400 when the plan has no Paddle price
- `POST /billing/portal {org_id?}` (owner) → `{portal_url}` — Paddle customer portal; 503 when unconfigured
- `POST /billing/webhook` — unauthenticated, verified via the `Paddle-Signature` header (400 on failure); handles `transaction.completed`, `subscription.updated`, `subscription.canceled`; idempotent

## SAML SSO (`/auth/saml`, per-organization, requires the optional `python3-saml` package; 503 when unavailable)
- `GET /auth/saml/{org_slug}/login` → 302 redirect to the org's IdP
- `POST /auth/saml/{org_slug}/acs` → `{user, tokens}` (find-or-create user, ensures org membership: configured default role, first user in an empty org becomes admin)
- `GET /auth/saml/{org_slug}/metadata` → SP metadata XML
- `PUT /orgs/{id}/saml`, `GET /orgs/{id}/saml` (owner) — manage the org's IdP config (`idp_entity_id`, `idp_sso_url`, `idp_slo_url?`, `idp_x509_cert`, `sp_entity_id?`, `sp_acs_url?`, `default_role`, `is_active`)

## Admin (superadmin only, `/admin`)
- `GET /admin/users`, `PATCH /admin/users/{id} {is_active, is_superadmin}`
- `GET /admin/organizations`, `GET /admin/audit-logs?org_id=`, `GET /admin/usage`

## Ops
- `GET /health` (liveness), `GET /ready` (postgres/redis/milvus probes), `GET /metrics` (Prometheus)
