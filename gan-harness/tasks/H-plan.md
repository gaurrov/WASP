# Task H plan (ECC planner + architect): mock government integrations (NSWS, DigiLocker, eSign, Sandes)

## Overview
- **Package.** A new `backend/app/integrations/` with four adapters.
- **Per adapter.** A Protocol and a deterministic offline mock. Every mock response is labelled `"mock": true`.
- **Shared remote stub.** One stub serves the sandbox and production modes of every adapter.
  - With no settings it raises NotConfigured.
  - With settings it raises "contract not implemented, pending onboarding".
  - There are no real endpoints. We must not claim real access.
- **One wrapper, `call()`.** Every adapter call goes through it.
  - It applies a rate limit.
  - It catches every error.
  - It writes an `integration_call` event with `adapter`, `mode`, `request_id`, `outcome` and `error`.
  - Callers get a result or None, so the core workflow never fails because of an integration.
- **Storage.** No new tables and no migration.

## Facts from the code
- **No decision letter exists.** Only `application.decision` JSONB is set (`graph.py` ~267-273).
- **PDF tools.** There is no reportlab or pypdf. pymupdf and httpx are available. The layout helper is `synthetic.Page` (~61-96).
- **Synthetic documents.** `synthetic.fire_noc(today)` (~223) and `land_document()` (~268) produce deterministic PDFs.
- **Outbox.** It creates one row per channel (`notifications/core.py` ~269/293, `notify_email` ~350/352). A failing channel backs off and then goes dead without touching the other rows (`delivery.py` ~55-95).
- **Rate limiting.** `ratelimit._store.hit(key, window)`, with MemoryStore in tests.
- **Audit.** `record_event()`. Events with no case use the global chain.

## Step 1: settings (`app/config.py`)
- **Modes.**
  - `nsws_mode`, `digilocker_mode`, `esign_mode`: `Literal["mock","sandbox","production"] = "mock"`.
  - `sandes_mode`: `Literal["off","mock","sandbox","production"] = "off"`.
- **Per-adapter connection settings.** `<name>_base_url = ""` and `<name>_api_key = ""`, never defaulted. Document them in `.env.example` if it exists.
- **Limits.**
  - `integration_calls_per_minute = 30`.
  - `integration_timeout_seconds = 10`, documented for future real clients.

## Step 2: `app/integrations/` (~150 lines)
- **`__init__.py`.**
  - `IntegrationError`, and `NotConfigured(IntegrationError)` with a message such as "NSWS sandbox is not configured: set WASP_NSWS_BASE_URL and WASP_NSWS_API_KEY".
  - `mode(adapter)`.
  - `call(db, adapter, op, fn, *, application_id=None, actor_id=None, **req) -> dict | None`:
    - create a `request_id`;
    - rate-limit with `ratelimit._store.hit(f"wasp:integ:{adapter}:{minute}", 60)`; going over the limit gives outcome `rate_limited`;
    - pick the mock or the stub;
    - catch `Exception` (log it, outcome `error`);
    - call `record_event(db, "integration_call", ...)` in the caller's transaction.
  - `status(db)`: for each adapter, its mode, whether it is configured, and its last `integration_call` event, read from the audit log.
- **`nsws.py`.**
  - `lookup(nsws_id)`: the mock returns `{"mock": True, "nsws_id", "project": f"MOCK project {sha[:6]}"}`.
  - `push_status(nsws_id, status, case_ref)`: the mock returns `{"mock": True, "ack": "MOCK-ACK-"+sha[:10]}`.
- **`digilocker.py`.** `fetch(uri) -> (bytes, issuer, doc_type)`.
  - The mock accepts `digilocker://mock/<issuer>/fire_noc|land_document`, using `synthetic.fire_noc(date(2026,1,1))` or `land_document()`.
  - The issuer is "MOCK <issuer>". An unknown URI raises IntegrationError.
- **`esign.py`.** `sign(payload_sha256, signer)`: the mock returns:
  - `signature`: `hmac_sha256(b"wasp-mock-esign-not-a-secret", sha)`;
  - `certificate`: `{subject: f"MOCK eSign - {signer} - not legally valid", serial: sha[:16], issuer: "WASP mock CA"}`.
  
  It has no clock, so it is deterministic.
- **`sandes.py`.** `Sandes` channel, `name="sandes"`. `send()` raises ChannelError when the mode is not mock, or when the shared outage flag is set (the dev mailbox's switch).
- **`remote.py`.** `RemoteStub(adapter)`:
  - Empty base URL or key: NotConfigured.
  - Otherwise: `IntegrationError("<adapter> <mode> client not implemented - contract pending onboarding")`.
  - No hard-coded endpoints.

## Step 3: Sandes channel (`notifications/channels.py` `enabled_channels`)
- Return email, plus `Sandes()` when `sandes_mode != "off"`.
- Email has its own outbox row, so a dead Sandes row never blocks it.
- Sandes delivery events come from the outbox (`channel="sandes"`).
- Add the comment `# shortcut: no mobile number on User; Sandes mock addresses the email; add a mobile field when Sandes is real`.

## Step 4: NSWS
- **`api/applications.py` `DeclaredValues`.** Add `nsws_id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{6,32}$")`, stored in `declared` with no migration. Check that nothing iterates over `declared` keys generically.
- **`create_application`.** After `route_assigned`, if `nsws_id` is set, call `call(db, "nsws", "lookup", ...)`. Create never fails because of it.
- **New `app/integrations/tasks.py`.**
  - `push_nsws_status(application_id)`: open a session, `call(... "push_status")`, commit.
  - Add it to the worker `include` list.
- **`graph.py`.** After the commit in `finalize` and in `decide_appeal`, call `request_nsws_push(application.id)`.
  - It works like `request_delivery`: `.delay()` in try/except.
  - These are not interrupt nodes, and the decision is never rolled back.

## Step 5: DigiLocker fetch
- **New `POST /applications/{id}/documents/digilocker {uri, doc_type}`** in `api/applications.py`.
  - Call `call(db, "digilocker", "fetch", ...)`. A None result returns 502 with the error.
  - Otherwise reuse `upload_document(application_id, user, db, file=UploadFile(BytesIO(data), filename=f"digilocker_{issuer_slug}_{doc_type}.pdf"), doc_type=doc_type)`. That keeps every check, the storage, the event and the processing.
- **Provenance** (no column):
  - the filename prefix;
  - the `integration_call` payload, which carries `document_id` and `issuer`.
- **`DocumentOut.source`.** Derived from the prefix: "Fetched from MOCK <issuer> (DigiLocker mock)".

## Step 6: approval order and eSign
- **New `app/approval_order.py`.** `render(application) -> bytes`, built with pymupdf and `synthetic.Page`.
  - Contents: the case reference (`public.case_reference`), the decision and its date, and the conditions count.
  - Header: "Approval order - demonstration, not an official AICTE record".
  - Call `doc.set_metadata({})` so the bytes are deterministic, and verify that they are.
- **`api/workflow.py`.**
  - **`GET /applications/{id}/approval-order.pdf`.** Staff and the case's institution, only when the case is APPROVED.
  - **`POST /applications/{id}/approval-order/esign`.** Competent authority only.
    - Sign `sha256(canonical json of decision)`.
    - Store it as `application.decision = {**decision, "esign": result}` (reassign, never mutate in place).
    - Record `integration_call`.
  - eSign never changes the status.

## Step 7: health and admin page
- **`api/health.py`.** `GET /integrations/status` (admin) returns `status(db)` and `"notice": "Mock integrations - no real government access"`.
- **Frontend.**
  - `notifications.ts`: `getIntegrations()`.
  - `NotificationsPage.tsx`: an admin "Integrations" tab with a table of adapter, mode (a mock badge), last call and outcome.
  - `NewApplication.tsx`: an optional "NSWS reference (optional)" input.
  - `ApplicationDetail.tsx` ChecklistGroup: a "Fetch from DigiLocker (mock)" button for fire_noc and land_document while the case is editable. DocumentRow shows `source`.
  - `WorkflowPanel.tsx` CaseNotice: an "Approval order (PDF)" link, "eSign (mock)" for the authority, and the signer subject once signed.
  - Sentence case and tokens throughout.

## Tests (`tests/test_integrations.py`)
- **Mock determinism.** `lookup`, `push_status`, `sign` and `fetch` give the same output twice, and the same sha256.
- **Modes.** Monkeypatch `nsws_mode="sandbox"`:
  - with no settings, `call()` returns None and the event says error "not configured";
  - with settings, the error is "not implemented";
  - `NotConfigured` is raised directly by the stub.
- **Audit.** Every call writes one `integration_call` event with `request_id`, `mode` and `outcome`.
- **Rate limit.** With `integration_calls_per_minute=1`, the second call is `rate_limited`.
- **Isolation.**
  - Create with `nsws_id` while NSWS is broken still returns 201.
  - A decision under a broken NSWS still reaches APPROVED.
  - In mock mode the push event exists.
- **Outbox fallback.** `sandes_mode="mock"` with the outage on: notify creates two deliveries; the email is sent; Sandes fails, then goes dead after `notify_max_attempts`.
- **DigiLocker endpoint.**
  - It creates a document with `source`, and processing runs.
  - A bad URI returns 502 and writes no document.
  - A non-editable case returns 409.
- **eSign.** A non-approved case returns 409, only the authority can sign, and the signature is stable.
- **Approval order.** The PDF bytes are identical across two renders.

## Docs
- **README.**
  - A `## Government integrations (mock only)` section before Configuration. Its first line: "Mock only - WASP has no access to NSWS, DigiLocker, eSign or Sandes. Sandbox and production modes raise 'not configured' and contain no real clients."
  - Add the settings to the configuration table and `integrations/` to the module reference.
- **DEMO.md.** "Optional: mock government integrations (~2 min)":
  1. NSWS id on create.
  2. DigiLocker fetch.
  3. Approve, then eSign.
  4. The admin Integrations tab.
  5. A Sandes outage, and the email still arrives.

## Risks
- `nsws_id` lives in `declared`.
- Document provenance comes from the filename.
- The timeout setting is unused until real clients exist.
- The Sandes mock addresses the email.
