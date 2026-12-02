# Two-way sync plan: ERPNext ↔ QuickBooks Online (US)

Status: **Phase 0 done** on branch `feature/two-way-transaction-sync` (decisions in §7, results in §8). Phase 1 starts on approval; slice 1d waits for multi-currency to be enabled in the sandbox.
Scope: `8848digital/quickbooks_connector`, Frappe/ERPNext v15, QuickBooks Online US sandbox (Automated Sales Tax on).

**Summary of the decisions** (details in §7):
- The system that creates a record owns it, and sync is fully two-way.
- Missing masters are created on either side on demand.
- Pulled transactions arrive Submitted.
- A financial edit in QBO becomes cancel + amend, payments included; a non-financial edit is updated in place.
- US tax is pulled per jurisdiction.
- Multi-currency is part of Phase 1.
- Phase 1 pulls with CDC polling; webhooks come in a later phase.
- Every failure becomes a **Sync Issue**.

---

## 1. Current state

### 1.1 Correction to the starting assumption

The sync today is **not purely one-way**. Here is what it already does:

- **ERPNext → QBO (push):**
  - Sales Invoice, credit note, Purchase Invoice and debit note.
  - Customer updates.
  - Missing Customers, Vendors and Items are linked or created on demand (`qb_masters.py`).
- **QBO → ERPNext (pull):**
  - Customers, Vendors, Items and the Account mapping.
  - Payments and BillPayments, but only when the matching ERPNext invoice or bill already exists.

Transactions created or changed in QBO are never pulled. That is the main gap this plan closes.

### 1.2 Architecture

| Part | How it works today | Where |
|---|---|---|
| Settings | `Quickbooks Setting`. It is a **normal DocType, not a Single**, and `get_settings()` takes the first record. It holds the client id/secret, realm id, environment and endpoints, company, region (UK/US), US tax code, AST flag, sync checkboxes, master-data options and default account. **Decision: all config stays on the first record** (§7 D8). | `api.get_settings` |
| OAuth 2.0 | Authorization-code flow with scopes `com.intuit.quickbooks.accounting openid profile email phone address`. The state is stored in Redis. The callback exchanges the code and saves the tokens. | `get_authorization_url`, `oauth_callback`, `save_tokens` |
| Token storage | Access, refresh and client secret are Password fields. `token_expiry` = now + `expires_in` − buffer. The rotated refresh token is saved on every refresh. **The refresh-token expiry is not stored.** | `save_tokens`, `refresh_tokens` |
| Token refresh | On demand when expired, plus an hourly scheduler job when less than 1 h is left. | `get_valid_access_token`, `scheduled_token_refresh` |
| API client | `QuickBooksAPI.make_request()`: `requests`, 60 s timeout; on 429 it sleeps 60 s and retries up to 3 times **in the calling thread**. The QBO Fault body is kept (`c86330a`). Several functions call `requests` directly. | `api.QuickBooksAPI` |
| API version | `minorversion=65` is hard-coded in about 24 places. Intuit serves v75 for anything below 75 (§2.1). **Phase 0 fix P0-1.** | all modules |
| doc_events | Sales and Purchase Invoice: `on_submit` (auto push if enabled), `on_cancel` (void/delete), `after_insert` (amend; never fires, P0-3). Payment Entry: `on_cancel` (void). Customer: `on_update` (push; skipped when `flags.from_quickbooks`). | `hooks.py`, `qb_*_hooks.py` |
| Scheduler | `hourly`: token refresh. `daily`: `sync_all` when `enable_auto_sync`. | `hooks.py` |
| Background jobs | Only the Two-way Master Sync is enqueued. All other syncs and the auto-push on submit run **inside the request / submit transaction**. | `api.two_way_master_sync` |
| Logging | `Quickbooks Sync Log` and Frappe Error Log. **`log_action()` calls `frappe.db.commit()`**, committing the caller's transaction part-way through (P0-2). | `api.log_action` |
| Tax | `qb_tax.py`: UK VAT codes; US `TAX`/`NON`, `TxnTaxCodeRef` and the AST `TotalTax` override; "Synced with Warning" on a mismatch. | `qb_tax.py` |
| Addresses | `qb_address.py`: US state codes, country normalisation, `bill_addr()`. | `qb_address.py` |

### 1.3 Entity coverage matrix

Legend: ✅ done · ⚠️ partial or buggy · ❌ not implemented.

| ERPNext DocType | QBO entity | Push | Pull | Update / cancel / delete handled? | File / function |
|---|---|---|---|---|---|
| Customer | Customer | ✅ create on demand and in bulk (link by name first); ✅ update on save (name, email, phone, BillAddr) | ✅ `sync_customers` (ID, then name) | Update: both ways. QBO inactive → disabled. ERPNext disable not pushed. Merge ❌ | `qb_masters`, `qb_customer_hooks`, `api.create_or_update_customer` |
| Supplier | Vendor | ✅ create on demand and in bulk | ✅ `sync_suppliers` | Updates in ERPNext not pushed. Inactive pulled. Merge ❌ | `qb_masters`, `api.create_or_update_supplier` |
| Address | `BillAddr` | ⚠️ BillAddr only | ⚠️ BillAddr → Address | ShipAddr ❌. Several addresses ❌ | `qb_address.bill_addr`, `api._update_party_address` |
| Contact | (fields on Customer/Vendor) | ⚠️ email/phone from Customer fields | ⚠️ written to Customer fields | No Contact doc | `create_or_update_customer` |
| Item: Service / NonInventory | Item | ✅ create on demand (stock → NonInventory) | ✅ `sync_items` | Pull updates only `disabled`. ERPNext edits not pushed | `qb_masters.item_payload`, `api.create_or_update_item` |
| Item: Inventory | Item (`Inventory`) | ❌ by design | ⚠️ as a stock item; no qty/valuation | Stock not synced | same |
| Item: Category | Item (`Category`) | ❌ | ⚠️ **imported as Items (P0-5)** | – | `create_or_update_item` |
| Item Group | – | ❌ | ❌ ("All Item Groups") | – | – |
| Account | Account | ❌ | ⚠️ maps by **account type only**; one QBO ID lands on several ERPNext accounts; never creates | – | `api.create_or_update_account` |
| Tax: TaxCode / TaxRate / Sales Taxes Template | TaxCode, TaxRate, TaxAgency | ⚠️ UK fixed VAT code IDs; US TAX/NON + `TxnTaxCodeRef` + `TotalTax` | ⚠️ TaxCode list read only for the settings picker | No template ↔ TaxCode mapping | `qb_tax.py`, `api.get_us_tax_codes` |
| Payment Terms Template | Term | ⚠️ matched by name to an existing QBO Term; never created | ❌ | – | `create_qb_invoice_from_sales_invoice` |
| Sales Invoice | Invoice | ✅ manual, bulk, auto on submit | ❌ | Cancel → void ✅. Amend → update ⚠️ (manual button only; P0-3) | `create_qb_invoice_from_sales_invoice`, `qb_invoice_hooks`, `manual_amend_invoice` |
| Sales Invoice (return) | CreditMemo | ✅ manual and auto | ❌ | Cancel ⚠️: GETs `invoice/<creditmemo id>`, so nothing is removed (P0-4) | `manual_create_credit_memo` |
| Payment Entry (Receive) | Payment | ❌ | ✅ only when the invoice exists; skips $0 credit-link payments; not re-linked after amend | ERPNext cancel → QBO void ✅ | `sync_payments`, `qb_payment_hooks` |
| Payment Entry (Pay) | BillPayment | ❌ | ✅ only when the bill exists | ERPNext cancel → void ✅ | `sync_bill_payments` |
| Purchase Invoice | Bill | ✅ manual, bulk, auto (account-based lines) | ❌ | Cancel ⚠️: sends `operation=void`, which QBO rejects **inside an HTTP 200** (§8), so the Bill is never removed (P0-6). Amend → update (manual) | `create_qb_bill_from_purchase_invoice`, `qb_purchase_hooks`, `manual_amend_bill` |
| Purchase Invoice (return) | VendorCredit | ⚠️ manual only (UK sends VAT code "12", flagged) | ❌ | Cancel ⚠️: wrong-entity bug (P0-4) | `manual_create_vendor_credit` |
| Journal Entry | JournalEntry | ❌ | ❌ | – | – |
| Quotation / Sales Order | Estimate | ❌ | ❌ | – | – |
| Sales Invoice (POS / paid) | SalesReceipt | ❌ | ❌ | – | – |
| Credit note with refund | RefundReceipt | ❌ | ❌ | – | – |
| Bank deposit | Deposit | ❌ | ❌ | – | – |
| Currency Exchange | Currency / ExchangeRate | ❌ (no `CurrencyRef` or `ExchangeRate` anywhere) | ❌ | – | – |
| Cost Center / Accounting Dimension | Class / Department | ❌ | ❌ | – | – |
| Mode of Payment | PaymentMethod | ❌ | ⚠️ created during payment pull | – | `get_or_create_mode_of_payment` |
| Purchase Order | PurchaseOrder | ❌ | ❌ | – | – |

### 1.4 How QBO IDs are stored

- There are custom fields `quickbooks_id` (Data, read-only, `no_copy`) on Customer, Supplier, Item, Account, Sales Invoice and Purchase Invoice.
  - Sales Invoice and Purchase Invoice also have `quickbooks_doc_number`, `quickbooks_last_sync`, `quickbooks_sync_status` and `quickbooks_sync_error`.
  - Payment Entry has `quickbooks_payment_id` / `quickbooks_bill_payment_id`, `quickbooks_sync_status` and `quickbooks_sync_timestamp`.
- **There is no mapping table.**
  - A credit note stores a CreditMemo ID in the same field an invoice uses for an Invoice ID, and nothing records which QBO entity it belongs to (P0-4 adds `quickbooks_entity`).
- **SyncToken is not stored**, so every update does a GET first and changes can't be detected.
- `realmId` is not stored per record.

### 1.5 Gaps and bugs

**Blocking two-way sync (closed in Phase 1):**
1. There is no pull of transactions.
2. There is no mapping or state model (entity type, SyncToken, timestamps, origin, financial hash).
3. Account mapping is type-only and many-to-one.
4. There is no tax pull model.
5. Work runs synchronously in requests and submit transactions.
6. There is no multi-currency handling (`CurrencyRef`/`ExchangeRate`).

**Correctness bugs (Phase 0):**
- **P0-1:** `minorversion=65` is hard-coded about 24 times.
- **P0-2:** `log_action()` commits the caller's transaction.
- **P0-3:** The amend hook never fires (`after_insert` on a draft), so amendments only sync through the manual button.
- **P0-4:** Cancelling a credit note or debit note doesn't remove the CreditMemo or VendorCredit (wrong entity endpoint).
- **P0-5:** Item pull imports QBO `Category` items.
- **P0-6:** Bill cancel uses `void`, which QBO doesn't support for Bills. The rejection arrives inside an HTTP 200, so the bill is marked "Voided" in ERPNext while it stays active in QBO.

**Kept for later phases:**
- Payment pull skips $0 credit-link payments and doesn't re-link after amend (slice 1j).
- ERPNext disable / Supplier / Item edits are not pushed (Phase 2).
- UK VAT code "12" on vendor credits and amended bills.
- UK default country and group.
- Silent `except Exception` returns.
- No 5010 handling, idempotency or refresh-token expiry alert.

### 1.6 US-specific checks

- **The sandbox uses AST.** "Sandbox Company US 6941" has `TaxPrefs.PartnerTaxEnabled = true` and `UsingSalesTax = true`, with TaxGroupCode `5`. Companies created after 10 Nov 2017 use AST [S6].
- **Push (implemented, sandbox-tested):**
  - Lines are `TAX`/`NON`.
  - `TxnTaxCodeRef` + `TotalTax` are sent together. Under AST, `TotalTax` is honoured and prorated across the code's rates [S6].
  - With no configured code, QBO's code is written back in a sparse update.
  - A mismatch above $0.01 gives "Synced with Warning".
- **Pull (decided, §7 D2): tax per jurisdiction.**
  - One ERPNext tax row per `TxnTaxDetail.TaxLine`, as "Actual" `Amount`.
  - The account comes from `TaxRateRef` via the Entity Map, auto-created if missing (e.g. "CA - Oakland City Tax"). The TaxAgency is recorded.
  - One Sales Taxes and Charges Template per QBO TaxCode.
  - The rows must add up to `TotalTax` within $0.01, otherwise the Sync Issue status is **Partial**.
  - TaxCode, TaxRate and TaxAgency have no webhooks, so they are pulled by the scheduled Query/CDC.
- **Multi-currency:**
  - **Decided for Phase 1** (§7 D7), but the sandbox currently has `CurrencyPrefs.MultiCurrencyEnabled = false` (checked 1 Dec 2026).
  - Multi-currency can only be switched on in the QBO UI (Settings → Advanced → Currency), and **can't be switched off once enabled**.
  - **The owner will enable it in sandbox "US 6941" (same realm). Slice 1d starts only after that is confirmed** (§7 D13).
- **minorversion:** the code sends 65, and Intuit has served 75 for anything lower since 1 Aug 2025 [S4][S5]. Phase 0 moves to one constant, `75`.

---

## 2. Research findings

Notes on the sources:
- Intuit's developer pages render with JavaScript and couldn't be read directly.
- Facts come from Intuit pages as shown in search results, Intuit's blog, and third-party integrator write-ups.
- Disagreements are listed and treated as **verify in sandbox**.

### 2.1 Intuit mechanisms

**Webhooks** [S1][S2][S3][S12]. Used in a **later phase** (§7 D8).
- **Payload formats:**
  - **Legacy** (`intuit-notification-schema-version: 1.0`, `application/json`):

    ```json
    {"eventNotifications":[{"realmId":"…","dataChangeEvent":{"entities":[
      {"id":"1234","operation":"Create","name":"Invoice","lastUpdated":"…"}]}}]}
    ```

  - **CloudEvents** (`2.0`, `application/cloudevents-batch+json`, a JSON array). Fields are `specversion, id, source, type, time, intuitentityid, intuitaccountid, data`, with types such as `qbo.invoice.created.v1`.
  - **Whether CloudEvents is mandatory is disputed.** Apideck says it has been mandatory since 31 Jul 2026 [S3]. Hookdeck's live test on 18 Nov 2026 saw a per-app toggle, off by default [S12].
- **Security:** `intuit-signature` = base64(HMAC-SHA256(raw body, verifier token)). There is one token per environment and no timestamp, so compare in constant time and dedupe.
- **Delivery:**
  - Answer 200 within about 3 s.
  - Retries back off: 10 s, 20 s, 30 s, 5 m, 20 m, 2 h, 4 h, 6 h, then every 6 h. An older page says 20/30/50 min.
  - Order is not guaranteed; delays of hours are possible.
  - Payloads carry only IDs [S2][S3][S12][S13].
- **Entities and operations:** Invoice, CreditMemo, Payment, SalesReceipt and RefundReceipt support Create/Update/Delete/Void/Emailed. Bill, VendorCredit, JournalEntry and Deposit support Create/Update/Delete. Customer, Vendor, Item, Account and Class support Create/Update/Delete/Merge. Currency and Term support Create/Update. **TaxCode and TaxRate have no webhooks** [S12].

**Change Data Capture (CDC)** [S7][S8]. **The primary pull mechanism in Phase 1.**
- **Request:** `GET /v3/company/<realm>/cdc?entities=…&changedSince=<ISO>`.
- **Limits:** 30-day look-back; at most 1,000 objects per response, so shorten the window.
- **Response:** grouped by type and ordered by `LastUpdatedTime`; deletes come back with `status: "Deleted"`.
- **Guidance:** Intuit recommends a CDC call per tracked entity plus a daily sweep as a safety net [S12], and webhooks over CDC-only polling for published apps [S9]. This is accepted for Phase 1 because the app is private.

**Query API** [S7][S14]
- `SELECT * FROM <Entity> WHERE MetaData.LastUpdatedTime >= '…' ORDER BY MetaData.LastUpdatedTime STARTPOSITION n MAXRESULTS 1000`.
- Used for the initial import, for gaps over 30 days, and for TaxCode, TaxRate, TaxAgency, Term and CompanyCurrency.
- It doesn't return deletes.

**Batch API** [S10]: 30 operations per batch, 40 batches/min per realm and app (one page says 120 in production).

**Rate limits** [S10][S11][S3]
- 500 requests/min per realm and about 10 concurrent; 429 when exceeded.
- CorePlus tiers may block reads above a monthly allowance on the free tier (Q8).

**OAuth** [S5][S15][S3]: 1 h access token; 100-day rolling refresh token that **rotates**. A 5-year hard cap is reported but unconfirmed.

**Optimistic locking** [S16][S17]: send the current `SyncToken`. A stale one fails with **5010**: re-read, reapply and retry, only for 5010.

**Idempotency:** a `requestid` query parameter on writes [S16].

### 2.2 How existing connectors handle it

| Product | Features worth copying |
|---|---|
| ERPNext **QuickBooks Migrator** (removed from develop in Jan 2025, PR #45240) [S18] | One-time import of accounts, customers, items, invoices and payments: a reference for transaction mapping |
| **Quickbooks Master Sync** (Frappe Cloud) [S19] | Imports tax rates and opening balances |
| Odoo **qbo_connect** [S20] | Event-driven fetch of only the changed ID |
| Odoo **QuickBooks Online Connector PRO** [S21] | Payments both ways, auto-applied to invoices; multi-currency in the original currency |
| Odoo **afi_quickbooks_connector** [S22] | Import start date; automatic reconciliation of imported payments |
| Odoo **TV QBO Connector** [S23] | Automatic retry queue |
| **Celigo** [S24] | Errors grouped per record (trace key); auto-retry with backoff; manual and bulk retry; dashboard of open vs resolved errors (the model for the Sync Issue DocType) |
| **Workato** [S25] | DisplayName is the unique key for Customer, Vendor and Employee |
| Intuit **OneSaas** [S26] | Appends "-1" on duplicate names |

### 2.3 Common problems and best practices

| Problem | Practice | Source |
|---|---|---|
| Echo loops | Flag sync writes, and compare the SyncToken/LastUpdatedTime of our own writes | [S16] |
| Conflicts | Ownership per record, stored SyncToken, 5010 refetch | [S16][S17] |
| Duplicates | Match by ID, then DisplayName, then DocNumber | [S25][S26] |
| Deletes and voids | CDC `Deleted`; voided invoices stay with a total of 0 | [S8][S12] |
| Ordering | Always GET the latest entity; daily sweep | [S12] |
| Partial failures | Persistent queue, backoff, grouping per record | [S24] |
| Initial sync | Query by `LastUpdatedTime` from a start date | [S7][S22] |

---

## 3. Pending work list

### Phase 0: bug fixes (before any pull work)
P0-1 to P0-6 from §1.5, each in its own commit with tests, then the push regression E1–E6 (§6) against the sandbox.

### Must-have (Phase 1)
1. **Entity Map** DocType with backfill from the existing `quickbooks_id` fields (1a).
2. **Accounts both ways:**
   - A one-to-one Account map.
   - Pulled accounts are auto-created under the parent group chosen by the QBO AccountType, using a settings child table.
   - On push, missing QBO Accounts are created on demand (1b).
3. **Sync Queue + worker** with retry/backoff (from research: Celigo, TV QBO [S23][S24]); **Sync Issue** DocType and **dashboard v1** (1c).
4. **CDC poller** (every 15 min) + Query fallback (over 30 days, initial import) + manual **Sync now** (from research: Intuit [S7][S8][S12]) (1d).
5. **Pull of Customer/Supplier** (+ Address + Contact + party account per currency) **and Item** through the queue (1d).
6. **TaxAgency, TaxRate, TaxCode and Currency pull:**
   - Tax accounts and Sales/Purchase Taxes and Charges Templates are auto-created.
   - Currencies are enabled.
   - (1e; from research: Quickbooks Master Sync [S19].)
7. **Sales Invoice create pull** with multi-currency and per-jurisdiction tax (1f).
8. **Loop prevention**, with a test proving no QBO calls during pulls (1g).
9. **Void and delete pull**, including invoices with payments (1h).
10. **Edit pull:**
    - The financial hash decides between cancel + amend + submit (payments re-pointed) and a `db_set` of the non-financial fields (1i).
11. **Payment and BillPayment pull:**
    - Unapplied payments become advances, applied later by reconciliation.
    - $0 credit-link payments, and exchange gain/loss.
    - (1j; from research: VentorTech, afi [S21][S22].)
12. **Purchase Invoice / Bill pull** (1k).
13. **Push side for multi-currency and masters:**
    - `CurrencyRef`/`ExchangeRate` on every pushed transaction.
    - Customer/Vendor `CurrencyRef` at creation.
    - Term created on demand (1b/1d/1f).
14. **Settings** additions (§4.8).

### Should-have (Phase 2)
15. **Webhooks:** endpoint with HMAC, both payload formats, and queue-only (from research [S1][S12]).
16. CreditMemo and VendorCredit pull.
17. Push of ERPNext Supplier/Item edits and disabled status.
18. Refresh-token expiry alert, 14 days ahead [S5][S15].
19. `requestid` idempotency on writes; 5010 refetch-and-retry everywhere [S16].
20. Dashboard v2: trends, bulk actions.

### Nice-to-have (Phase 4)
21. Class/Department ↔ Cost Center or Dimension.
22. Estimate, SalesReceipt, RefundReceipt, Deposit and JournalEntry.
23. Batch API for bulk push [S10].
24. Opening balances [S19].
25. Optional "-1" suffix on duplicate names [S26].
26. Inventory quantities.
27. Customer/Vendor merge.

---

## 4. Proposed design

### 4.1 Pull mechanism (Phase 1: polling)

```
scheduler (cron */15) ──▶ cdc_poll()                         also: "Sync now" button (enqueued)
    entities = enabled pull entities (Customer, Vendor, Item, Account, Term, Invoice, Payment,
               Bill, BillPayment, …)
    GET /cdc?entities=…&changedSince=<cursor − 5 min overlap>
        1,000 objects in the response → halve the window and repeat
        cursor older than 29 days      → Query API by MetaData.LastUpdatedTime (paged)
    each object → QuickBooks Sync Queue row (dedupe key); cursor = max(LastUpdatedTime)

scheduler (hourly) ──▶ reference_poll()                      no webhooks/CDC for these
    Query TaxAgency, TaxRate, TaxCode, CompanyCurrency  (changed since last run)

worker process_queue()  (queue="long", one job per realm at a time)
    take Pending rows: reference data → masters → transactions → payments, then by event time
    GET the current entity (never trust the event payload)
    echo check → ownership/hash check → resolve dependencies → apply → Entity Map update
    success → Done (+ resolve the open Sync Issue) · retryable → Pending + next_retry_at
    · permanent → Failed (+ Sync Issue)
```

- **Initial import** ("Import from QuickBooks since <sync_start_date>") uses the Query API page by page into the same queue.

**Later phase: webhooks.**
- Endpoint `quickbooks_connector.webhooks.receive` (allow_guest, POST): raw body, HMAC check, both payload formats, realm check.
- It inserts into the same Sync Queue and returns 200 in under 3 s.
- CDC stays as the reconciliation sweep.
- Only the settings fields are added in Phase 1; no endpoint and no tunnel.

### 4.2 DocTypes

**`QuickBooks Entity Map`**: one row per linked pair; the source of truth for links. The `quickbooks_id` custom fields stay for list views and are kept in step.

| Field | Type | Notes |
|---|---|---|
| `realm_id` | Data | part of every unique key |
| `reference_doctype` / `reference_name` | Link / Dynamic Link | ERPNext document; moves to the new name on amend |
| `qbo_entity` | Select | Customer, Vendor, Item, Account, Term, TaxAgency, TaxRate, TaxCode, Currency, PaymentMethod, Invoice, CreditMemo, Payment, Bill, VendorCredit, BillPayment |
| `qbo_id` | Data | unique with `realm_id` + `qbo_entity` |
| `qbo_doc_number` | Data | transactions |
| `qbo_parent_ref` | Data | e.g. the TaxAgency of a TaxRate, the TaxCode of a template |
| `sync_token` | Data | last SyncToken read or written |
| `qbo_last_updated` | Datetime | `MetaData.LastUpdatedTime` at the last sync |
| `erp_modified_at_sync` | Datetime | ERPNext `modified` at the last sync |
| `financial_hash` | Data | hash of the financial fields (§4.6), transactions only |
| `last_synced_at`, `last_direction` (Push/Pull) | | |
| `origin` | Select | ERPNext / QuickBooks: the **owner** (§4.4) |
| `status` | Select | Linked / Deleted in QBO / Cancelled |

**`QuickBooks Sync Queue`**: processing.

| Field | Notes |
|---|---|
| `realm_id`, `qbo_entity`, `qbo_id`, `operation` (Create/Update/Delete/Void/Merge), `event_time` | from CDC, Query or a later webhook |
| `source` | CDC / Query / Initial import / Manual / Webhook (later) |
| `dedupe_key` | `realm:entity:id:operation:event_time`, unique |
| `status` | Pending / Processing / Done / Skipped / Failed |
| `attempts`, `next_retry_at`, `last_error` | |
| `reference_doctype` / `reference_name`, `sync_issue` | result and the linked issue |

**`QuickBooks Sync Issue`**: the dashboard's source (decided, §7 D6).

| Field | Notes |
|---|---|
| `status` | Validation Error / Error / Partial / Skipped / Success |
| `resolution` | Open / Resolved / Ignored |
| `direction` | Push / Pull |
| `qbo_entity`, `qbo_id`, `qbo_doc_number` | |
| `reference_doctype`, `reference_name` | Dynamic Link to the ERPNext doc, if any |
| `queue_row` | Link → QuickBooks Sync Queue |
| `error_type` | Closed Period, Missing Mapping, Validation, Total Mismatch, API Error, Stale Object, Conflict, Rate Limit |
| `message` | readable reason |
| `details` | Code (JSON): QBO payload + traceback |
| `attempts`, `first_seen`, `last_seen` | |
| `resolved_by`, `resolved_on` | |

Rules:
- **One open issue per record:** dedupe on `direction + qbo_entity + qbo_id` (for a push with no QBO ID yet, on `reference_doctype + reference_name`). A repeat failure updates `last_seen`, `attempts`, `message` and `details`.
- **Auto-resolve:** a later successful sync of the same record sets `resolution = Resolved`, `resolved_by = "Administrator (auto)"` and `resolved_on`.
- **Traceability:** Success and Skipped rows are written, but the dashboard shows **only Open** issues.
- **Form actions:** Retry (re-queues the row, or re-runs the push), Mark Resolved, Ignore, Open ERPNext doc, View in QuickBooks (deep link by entity and ID).

**`QuickBooks Account Type Map`** (child table of `Quickbooks Setting`): `qbo_account_type` (Select: Bank, Accounts Receivable, Other Current Asset, Fixed Asset, Other Asset, Accounts Payable, Credit Card, Other Current Liability, Long Term Liability, Equity, Income, Other Income, Cost of Goods Sold, Expense, Other Expense) → `parent_account` (Link Account, group, company) + `erpnext_account_type` (Select, optional). Used by pull auto-create, and in reverse by push to pick the QBO AccountType for an ERPNext account.

**`Quickbooks Sync Log`** stays as the audit trail. `log_action()` no longer commits (P0-2); failed entries survive a rollback through `after_rollback`.

### 4.3 Loop prevention (hard rule)

1. **Flags on every pull write.** Every insert, save, cancel, amend and submit done by a pull sets `doc.flags.from_quickbooks = True` and runs under `frappe.flags.in_quickbooks_pull = True` (set by the worker for the whole job).
2. **One guard on all outbound paths.** `qb_guard.outbound_allowed(doc)` returns False if either flag is set. Every hook and push path calls it first:
   - invoice void and credit memo delete
   - bill delete and vendor credit delete
   - payment void
   - customer push
   - auto-push on submit
   - amend sync
   - `ensure_master`
3. **Echo suppression for our own pushes.** After a push, store the returned SyncToken and LastUpdatedTime in the Entity Map. When CDC later reports that entity with the same SyncToken, mark the row **Skipped**.
4. **No-op detection.** If the financial hash and the non-financial fields are unchanged, the row is Skipped.
5. **Required test:** cancelling a Payment Entry (and an invoice) during a pull makes **zero** QBO API calls (`QuickBooksAPI.make_request` and `requests.*` both asserted uncalled).

### 4.4 Ownership and conflicts (decided, §7 D1)

- **Owner:** the system that created the record (`Entity Map.origin`). Sync is fully two-way: changes made in either system are applied to the other.
- **Conflict:** both sides changed since the last sync (QBO `SyncToken` > stored and ERPNext `modified` > `erp_modified_at_sync`).
  - The **owner's version wins** and is written to the other side.
  - The overwritten change is recorded as a Sync Issue (`status = Partial`, `error_type = Conflict`, details = both versions, `resolution = Open`).
- **Push 5010 (stale object):** re-read, re-check for a conflict, retry once.
- **Fields ERPNext always keeps on pull:** Customer group, territory and credit limit; Item group, UOM, stock flag and valuation.

### 4.5 Dependency resolution and master auto-create

**Pull: resolve every reference before the document is built.** For each one: Entity Map lookup → else GET the entity and pull it (auto-create) → else a Sync Issue with `Missing Mapping`.

1. **Currency:** `CurrencyRef` → enable the ERPNext Currency; a Currency Exchange record for `ExchangeRate` on the posting date.
2. **Account:**
   - Lookup: `AccountRef`, `IncomeAccountRef`, `ExpenseAccountRef`, `DepositToAccountRef`, `ARAccountRef`/`APAccountRef`.
   - If missing, create it under `Account Type Map[AccountType].parent_account`, with `account_currency = CurrencyRef` and name = QBO `Name`.
   - QBO sub-accounts are flattened as "Parent:Child", because ERPNext can't turn a ledger that has entries into a group.
3. **TaxAgency → TaxRate → TaxCode:**
   - A TaxRate becomes an account "`<State> - <TaxRate Name>`" under `us_tax_parent_account` (type Tax, `tax_rate = RateValue`), with the agency in `qbo_parent_ref`.
   - A TaxCode becomes a **Sales Taxes and Charges Template** "QBO - `<TaxCode Name>`", one row per `SalesTaxRateList` rate. Purchase lists become a Purchase Taxes and Charges Template.
4. **Term:** `SalesTermRef` → Payment Terms Template (+ Payment Term) with `DueDays` / `DayOfMonthDue`.
5. **Customer / Supplier:**
   - Map lookup → else link by name → else create.
   - `default_currency = CurrencyRef`, plus a **party account per currency** in `accounts` (Receivable/Payable account in that currency, auto-created under the Account Type Map row for Accounts Receivable/Payable).
   - The primary **Address** comes from BillAddr, a shipping Address from ShipAddr, and a **Contact** from GivenName/FamilyName/PrimaryEmailAddr/PrimaryPhone.
6. **Item:** map lookup → else link by item code → else create; `Category` is skipped.
7. **Mode of Payment:** `PaymentMethodRef` → Mode of Payment with the default account for the company.
8. **The transaction** (§4.6).

**Push: create missing QBO masters on demand** (today: Customer, Vendor, Item).
- Add **Account**: AccountType from the reverse Account Type Map, and the ERPNext `account_currency`.
- Add **Term**, and `CurrencyRef` on new Customers/Vendors.

**Duplicate guard on pull:** a Sales or Purchase Invoice whose `name` or `quickbooks_doc_number` equals the QBO `DocNumber` is linked, not created. This catches invoices we pushed ourselves.

### 4.6 Transaction pull: states, edits, payments

**Field mapping for a pulled Sales Invoice:**
- Header:
  - `posting_date = TxnDate`, `due_date = DueDate`, `set_posting_time = 1`
  - `currency = CurrencyRef`, `conversion_rate = ExchangeRate`
  - `debit_to` = the party account for that currency
  - `quickbooks_doc_number = DocNumber`
  - `update_stock = 0`, `disable_rounded_total = 1`
- Items: `qty`, `rate` and `description` from `SalesItemLineDetail`. `DiscountLineDetail` → `discount_amount`. Shipping → a charge row on the mapped account.
- Taxes: per `TaxLine` (§1.6). The rows must sum to `TotalTax` ± 0.01, else Partial.
- Check: `grand_total == TotalAmt` ± 0.01, else a Sync Issue `Total Mismatch` (Partial; the document is still submitted).
- Pulled documents are **submitted** (§7 D3).

**Financial hash.** It is computed on both sides from a normalised projection, so the same document hashes the same in ERPNext and QBO:
- amounts, line qty/rate/item, taxes, discount
- party
- posting/due date
- currency and exchange rate

Everything else is **non-financial**: memo/`CustomerMemo`, `PrivateNote`, `EmailStatus`/`BillEmail`, `DocNumber` alone, print and delivery fields.

| QBO event | Not linked | Linked, Submitted |
|---|---|---|
| Create | create + submit | – (duplicate guard) |
| Update, **financial hash changed** | create | **cancel + amend + submit**, with payments (below) |
| Update, non-financial only | create | `db_set` the allowed fields (`remarks`, `quickbooks_doc_number`, `po_no`, email status). **No amend** |
| Void (CDC update with `TotalAmt = 0` and "Voided" in `PrivateNote`; webhook `Void` later) | ignore | cancel linked payments → cancel invoice → re-create the payments as **unallocated advances** (QBO leaves them as unapplied credit) → map status Cancelled |
| Delete (CDC `status: Deleted`) | ignore | as Void, then map status "Deleted in QBO" |

**Amend with linked payments** (decided, §7 D5; "Unlink Payment on Cancellation of Invoice" stays OFF). All steps run in **one DB transaction**, under the pull flags:
1. Cancel each submitted Payment Entry that references the invoice.
2. Cancel the invoice.
3. Amend the invoice from the QBO data and submit it.
4. Amend each Payment Entry, with its references re-pointed to the new invoice (same allocated amounts, capped at the new outstanding; any rest stays unallocated), then submit it.
5. Move the Entity Map rows (invoice and payments) to the new names, and store the new hash and SyncToken.

If any step fails, `frappe.db.rollback()` undoes everything. A Sync Issue is created (`error_type` from the exception, e.g. Closed Period), and the queue row is set to Failed.

**Payments (1j).** QBO Payment → Payment Entry (Receive); BillPayment → Payment Entry (Pay).
- `Line[].LinkedTxn` → references.
- `UnappliedAmt` → unallocated. A fully unapplied payment becomes an **advance**.
- When QBO later links an advance to an invoice, apply it with ERPNext reconciliation (`reconcile_against_document`), not by amending.
- A $0 "link credits to charges" payment (Invoice + CreditMemo) → reconcile the credit note against the invoice.
- Multi-currency: `paid_amount` in the party currency, `source_exchange_rate`/`target_exchange_rate` from `ExchangeRate`. The difference against the invoice rate is booked as **exchange gain/loss** on the company's Exchange Gain/Loss account.

### 4.7 Errors, retries, Sync Issue and dashboard

- **Retryable:** 429, 5xx, timeouts, 5010 (after refetch), and a pending dependency. Backoff 1 m, 5 m, 30 m, 2 h, 6 h, then Failed (Celigo-style [S24]).
- **Permanent (straight to Failed + Sync Issue):**
  - closed accounting period
  - missing mapping that can't be auto-created
  - ERPNext validation error
  - duplicate name
  - total mismatch (Partial)
- **Nothing is skipped silently** (§7 D6). Every Failed or Partial row has an open Sync Issue.
- **Rate limit:** the worker keeps below about 400 requests/min and 5 in parallel per realm, backs off on 429, and never sleeps in a web request.
- **Dashboard v1** (workspace "QuickBooks"):
  - Number cards: open issues by status, and by entity.
  - List: open issues.
  - Card: last CDC run, cursor, refresh-token expiry.
  - Buttons: **Retry all failed**, **Sync now**.

### 4.8 Settings additions

All config lives on the first `Quickbooks Setting` record (§7 D8).

| Field | Purpose |
|---|---|
| `enable_pull_<entity>` (Customer, Vendor, Item, Invoice, Payment, Bill, BillPayment; CreditMemo/VendorCredit in Phase 2) | pull per entity |
| `sync_start_date` | ignore QBO transactions before this date |
| `account_type_map` (Table → QuickBooks Account Type Map) | parent group per QBO AccountType |
| `us_tax_parent_account` (Link Account, group) | parent for auto-created tax accounts |
| `default_cost_center`, `default_warehouse` (exists), `default_income_account`, `default_expense_account` | defaults for pulled documents |
| `cdc_enabled`, `cdc_cursor` (read-only), `last_cdc_run` (read-only), `last_reference_poll` (read-only) | poller state |
| `refresh_token_expires_on` (read-only) | stored from `x_refresh_token_expires_in` |
| `webhooks_enabled`, `webhook_verifier_token` (Password), `last_webhook_at` (read-only) | **fields only in Phase 1** |
| `quickbooks_entity` custom field on Sales/Purchase Invoice (Phase 0, P0-4) | Invoice / CreditMemo / Bill / VendorCredit |

---

## 5. Roadmap

Effort is in developer-days for one developer who knows the codebase, including tests and sandbox runs.

### Phase 0: bug fixes (**2.5–3 d**)
P0-1 minorversion 75 constant · P0-2 `log_action` without commit · P0-3 amend sync on submit · P0-4 `quickbooks_entity` so credit/debit note cancel removes the right QBO record · P0-5 skip Category items · P0-6 Bill/VendorCredit/CreditMemo removal by `delete` (§8), plus HTTP 200 Fault detection. Then push regression E1–E6.

### Phase 1: two-way transactions, polling-based (**37–40 d**)

| Slice | Scope | Effort | Milestone |
|---|---|---|---|
| 1a | Entity Map DocType + backfill from `quickbooks_id` fields + keep in step on push | 2 d | M1 |
| 1b | Account Type Map child table; Account pull with auto-create (fixes the type-only mapping); Account push on demand | 3 d | M1 |
| 1c | Sync Queue + worker (ordering, backoff, rate limit); **Sync Issue** (dedupe, auto-resolve, actions); dashboard v1 | 5 d | M1 |
| 1d | CDC poller + Query fallback + initial import + Sync now; Customer/Supplier (+ Address, Contact, party account per currency) and Item pull through the queue; Customer/Vendor `CurrencyRef` on push | 4–5 d | M1 · **needs multi-currency on** |
| 1e | TaxAgency/TaxRate/TaxCode → accounts + tax templates; Currency pull; Term pull and push | 3 d | M1 |
| 1f | Sales Invoice create pull: multi-currency, per-jurisdiction tax, duplicate guard, totals check; `CurrencyRef`/`ExchangeRate` on pushed transactions | 5 d | M1 |
| 1g | Loop prevention guard on every outbound path + the zero-API-call test | 1.5 d | M1 |
| 1h | Void/delete pull, including invoices with payments (→ advances) | 2 d | M1 |
| 1i | Financial hash; non-financial `db_set`; cancel + amend + submit with payments in one transaction | 4–5 d | M1 |
| 1j | Payment/BillPayment pull: advances, later application by reconciliation, $0 credit links, exchange gain/loss | 4 d | M2 |
| 1k | Purchase Invoice / Bill pull (same machinery as 1f–1i) | 3–4 d | M3 |

**Milestones:**

| Milestone | Slices | Effort | What can be demoed |
|---|---|---|---|
| **M1: Sales Invoice two-way** | 1a–1i | **29.5–32 d** | An invoice created in QBO (new customer, item, CA city tax, EUR) appears in ERPNext submitted. A memo-only edit updates it in place, a qty edit cancel-amends it, a void cancels it. ERPNext pushes keep working with no echo, and failures show on the Sync Issue dashboard. Payments are left out of the demo. |
| M2: Payments | + 1j | 4 d | QBO payments (partial, unapplied, other currency) arrive as Payment Entries; amend with linked payments |
| M3: Purchase side | + 1k | 3–4 d | Bills from QBO arrive as Purchase Invoices |

### Phase 2: webhooks and remaining documents (**10–12 d**)
Webhook endpoint (both formats, HMAC, queue-only) · CreditMemo and VendorCredit pull · push of ERPNext Supplier/Item edits and disabled status · refresh-token alert · `requestid` idempotency · dashboard v2.

### Phase 3: hardening (**4–6 d**)
Enqueue auto-push after commit · load test at 500/min · full UK regression · error-message review.

### Phase 4: optional (**10–20 d**, per client need)
Class/Department · Estimate, SalesReceipt, RefundReceipt, Deposit, JournalEntry · Batch API · opening balances · inventory quantities · merges.

**Phase 1 exit criteria:**
- An invoice created, edited (financial and memo-only), voided or deleted in QBO, in USD or a foreign currency, arrives correctly in ERPNext within 15 minutes, or immediately with Sync now. Its customer, item, accounts and per-jurisdiction tax arrive with it.
- A push from ERPNext produces no echo.
- Every failure shows as an open Sync Issue.

---

## 6. Test plan (Intuit US sandbox, AST on, multi-currency on)

Setup:
- Sandbox company US 6941 and ERPNext "US Test Co".
- Multi-currency enabled in the sandbox (Q-MC).
- The CDC poller every 15 min, plus Sync now.
- Webhook scenarios move to Phase 2.

**ERPNext → QBO (push regression; run after Phase 0 and after every slice):**

| # | Scenario | Expected |
|---|---|---|
| E1 | Submit an SI with a new customer and a new item | customer, item and invoice created; tax = ERPNext |
| E2 | Cancel an SI | QBO Invoice voided |
| E3 | Amend and submit an SI | the same QBO Invoice updated **automatically on submit** (P0-3) |
| E4 | Cancel a credit note and a debit note | QBO CreditMemo and VendorCredit **deleted** (P0-4, §8) |
| E5 | Cancel a Purchase Invoice | QBO Bill **deleted** (P0-6, §8) |
| E6 | Edit a customer in ERPNext | pushed to QBO |

**QBO → ERPNext:**

| # | Scenario | Expected |
|---|---|---|
| Q1 | Create a customer (EUR) in QBO | Customer + Address + Contact; `default_currency` EUR; EUR receivable account created and set on the customer |
| Q2 | Create a customer whose name exists in ERPNext (unlinked) | linked, not duplicated |
| Q3 | Edit a customer's email and address in QBO | ERPNext updated; no push back (Skipped echo) |
| Q4 | Make a customer inactive | ERPNext disabled |
| Q5 | Create a Service item and a Category | item created; category ignored |
| Q6 | Taxed invoice for a **new** customer and **new** item | customer, item, accounts and SI created in order; submitted; totals match |
| Q7 | **Per-jurisdiction tax:** invoice shipped to Oakland, CA (state + county + city + district rates) | one tax row per TaxLine on auto-created accounts such as "CA - Oakland City Tax"; agency recorded; template "QBO - <TaxCode>" created and reused; rows sum to `TotalTax` |
| Q8 | Untaxed invoice | no tax rows |
| Q9 | Discount line, shipping line, Term "Net 30" | discount, charge and Payment Terms Template correct |
| Q10 | **Memo-only edit** (customer memo, private note) on a pulled invoice | fields updated with `db_set`; **no amendment**; docstatus unchanged |
| Q11 | Qty edit on an unpaid invoice | cancel + amend + submit; same QBO ID; Entity Map moved |
| Q12 | **Amend with linked payments:** qty edit on an invoice with 2 Payment Entries | PEs cancelled, invoice amended, PEs amended against the new invoice and submitted, all in one transaction; maps moved; **zero QBO API calls** during the cancels (mock assertion + sandbox call count) |
| Q13 | Amend fails midway (force a validation error on the 2nd PE) | everything rolled back; Sync Issue open; queue row Failed |
| Q14 | **Closed period:** edit an invoice dated in a closed period (Accounting Period closed or Period Closing Voucher) | Sync Issue `Closed Period` open; after reopening the period, Retry → succeeds → issue **Resolved** automatically |
| Q15 | Void a paid invoice | PEs cancelled, invoice cancelled, PEs re-created as unallocated advances; no void pushed back |
| Q16 | Delete an invoice | ERPNext cancelled; map "Deleted in QBO" |
| Q17 | **Multi-currency + partial payment:** EUR invoice at 1.10, a 50% payment at 1.12 | SI in EUR at 1.10; PE in EUR at 1.12; exchange gain booked; outstanding 50% |
| Q18 | Unapplied QBO payment, later applied to an invoice | advance PE, then reconciled to the invoice; no amend of the PE |
| Q19 | $0 credit-link payment (credit memo applied to an invoice) | credit note reconciled against the invoice |
| Q20 | Bill with a new vendor and an expense account missing in ERPNext | vendor and account auto-created under the mapped parent; PI submitted |
| Q21 | CDC: over 1,000 changes, and a cursor older than 30 days | window split; Query fallback; nothing lost |
| Q22 | Same change seen twice (overlap window) | processed once (dedupe key) |
| Q23 | Missing parent group in the Account Type Map | Sync Issue `Missing Mapping`; resolved after the mapping is added and Retry |

**Conflicts:**

| # | Scenario | Expected |
|---|---|---|
| C1 | ERPNext-created customer edited in both systems between two polls | ERPNext (owner) wins and is pushed; Sync Issue Conflict (Partial) with both versions |
| C2 | Stale SyncToken on push | 5010 → refetch → retry once |

**Automated (unit, mocked QBO):**
- Financial hash equality across both sides.
- The state table in §4.6.
- Amend-with-payments ordering and rollback.
- The loop guard: **zero calls**.
- Sync Issue dedupe and auto-resolve.
- Tax-line mapping.
- Multi-currency amounts.
- CDC window splitting.

---

## 7. Decisions and open questions

### Decided (1 Dec 2026)

| # | Decision |
|---|---|
| D1 | **Ownership:** the system that creates a record owns it; sync is fully two-way. **Push** creates missing QBO masters on demand: Customer + Address, Vendor, Item, Account, Term. **Pull** creates missing ERPNext masters: Customer/Supplier + Address + Contact, Item, Account, Payment Terms Template, Sales/Purchase Taxes and Charges Template, Mode of Payment, party accounts per currency. Pulled accounts are auto-created under a parent group chosen by QBO AccountType (settings child table, §4.2). |
| D2 | **US tax on pull, per jurisdiction:** one tax row per `TaxLine`; `TaxRateRef` → account via the Entity Map, auto-created (e.g. "CA - <City> City Tax") under a configured tax parent group; TaxAgency recorded; one Sales Taxes and Charges Template per TaxCode, created or reused; "Actual" amounts summing to `TotalTax` ± 0.01, else Partial; TaxCode/TaxRate/TaxAgency pulled by scheduled Query (no webhooks). |
| D3 | Pulled transactions arrive **Submitted**. |
| D4 | QBO edit to a submitted ERPNext document: **financial change** (amounts, qty, rate, items, taxes, discount, customer/vendor, posting/due date, currency, exchange rate) → automatic cancel + amend + submit. **Non-financial change** (memo, private note, email status, DocNumber-only, …) → `db_set` of the allowed fields, no amendment. Detected with a financial hash stored in the Entity Map. |
| D5 | **Amend with linked payments**, with "Unlink Payment on Cancellation of Invoice" kept **OFF**: cancel the PEs → cancel the invoice → amend + submit the invoice → amend each PE re-pointed to the new invoice + submit → move the Entity Map rows. One DB transaction; on any failure roll back everything and record a Sync Issue. **Hard rule:** all pull cancels, amends and submits set `flags.from_quickbooks` and run under `frappe.flags.in_quickbooks_pull`; no hook may call QBO while either is set; a test proves zero QBO calls. |
| D6 | **Validation failures are never skipped silently** (closed period, missing mapping, validation, total mismatch, …): each is a **QuickBooks Sync Issue** and its queue row is Failed. |
| D7 | **Multi-currency in Phase 1:** `CurrencyRef` + `ExchangeRate` on every transaction both ways; party currency fixed in QBO, so ERPNext party accounts per currency; Payment Entry exchange gain/loss; Currency pull. |
| D8 | **Webhooks postponed.** Phase 1 = CDC poller (15 min) + Query fallback + manual Sync now. The webhook design is kept for Phase 2; only its settings fields are added now. All config stays on the first `Quickbooks Setting` record. |
| D9 | **Unapplied QBO Payments/BillPayments** → unallocated advance Payment Entries, applied when QBO later links them to an invoice. |
| D10 | **Sync Issue** DocType as specified in §4.2: one open issue per record, auto-resolve on success, dashboard of open issues only. |
| D11 | **Amendments of already-synced documents sync even when auto-sync is off** (cancel already voids or deletes regardless of the setting). Amendments of never-synced documents follow the auto-sync setting. |
| D12 | **Delete on cancel** is accepted for CreditMemo, VendorCredit and Bill, the only removal QBO allows (§8). Before deleting, a Comment on the ERPNext document and a Sync Log entry record the QBO id, DocNumber, amount, currency and date. |
| D13 | **Multi-currency:** the owner enables it in sandbox "US 6941" (same realm). Wait for that confirmation before slice 1d. |
| D14 | (2 Dec 2026) **Expenses (QBO Purchase):** Vendor payee → paid Purchase Invoice; any other payee or none → Journal Entry. |
| D15 | **Bills pushed with item lines** when the row's item exists in QBO with an expense account; account lines otherwise. QBO Item Name = item_code, Description = item_name. |
| D16 | **Stock items on pulled bills:** the item's default expense account; "Stock Received But Not Billed" for stock items. |
| D17 | **Accounts missing on pull** are auto-created under a parent group chosen by QBO AccountType (settings table "Account Type Map", built-in defaults). No mapping UI. |
| D18 | Multi-currency is **on** in the sandbox (EUR active). Out of scope for the sandbox build: webhooks, load test, UK regression, real-data account mapping, VAT code 12. |

### Still open

| # | Question | Default if not answered |
|---|---|---|
| Q4 | `sync_start_date` for the first import | start of the current fiscal year |
| Q6 | One ERPNext company ↔ one QBO company? | yes (first settings record) |
| Q7 | Estimates, SalesReceipts, RefundReceipts, Deposits or JournalEntries before Phase 4? | no |
| Q8 | Intuit app tier for production (CorePlus read limits) | check before go-live |
| Q10 | Inventory quantities in QBO? | no, ERPNext owns stock |
| Q11 | Duplicate customer/vendor name across types: stop, or suffix "-1"? | stop (Sync Issue) |
| Q13 | Which non-financial fields may `db_set` update on a submitted document? | `remarks`, `quickbooks_doc_number`, `po_no`, email status |

---

## 8. Sandbox findings

Sandbox "US 6941", 1 Dec 2026, minorversion 75:

| Check | Result |
|---|---|
| `Preferences.CurrencyPrefs` | `MultiCurrencyEnabled: false`, HomeCurrency USD |
| `Preferences.TaxPrefs` | `UsingSalesTax: true`, `PartnerTaxEnabled: true` (AST), TaxGroupCode 5 |

**How each transaction can be removed** (P0-4, P0-6). Each record was created through the API, then removal was tried:

| Entity | `operation=void` | `operation=delete` | Used on ERPNext cancel |
|---|---|---|---|
| Invoice | ✅ (stays, total 0) | not tested | **void** (unchanged) |
| Bill | ❌ **HTTP 200** with `Fault` 10000 "System Failure Error: java.lang.UnsupportedOperationException" | ✅ `status: Deleted`; a later GET returns 400 / 610 "Object Not Found" | **delete** |
| VendorCredit | ❌ HTTP 200 with `Fault` 10000 (same as Bill) | ✅ | **delete** |
| CreditMemo | ❌ HTTP 400, code 500 "Operation void is not supported" | ✅ | **delete** |

What follows from these results:
- **Before P0-6, every Purchase Invoice cancel silently failed.** QBO answered 200 with a Fault, so ERPNext marked the bill "Voided" while it stayed active in QBO. `make_request()` now treats a `Fault` inside an HTTP 200 as an error.
- **Bills cancelled before this fix are still active in QBO** and need a manual check.
- **Amending a cancelled Purchase Invoice now creates a new Bill,** because the original was deleted (GET → 610). For bills cancelled before this fix, which still exist, the original Bill is updated as before.
- **Amending a cancelled credit or debit note creates a new CreditMemo / VendorCredit.**

**Push regression after Phase 0** (1 Dec 2026, auto-sync on for the run, real ERPNext documents and hooks):

| # | ERPNext | QBO | Result |
|---|---|---|---|
| E1 | ACC-SINV-2026-00021, new customer + new item | Invoice 182, Customer 64, Item 40 | ✅ total 108.25 and tax 8.25 = ERPNext |
| E2 | cancel 00021 | Invoice 182 | ✅ voided (total 0); status Voided |
| E3 | amend → 00021-1 (qty 3), submit | Invoice 182 | ✅ updated **by the submit hook**; 324.75 = ERPNext |
| E4 | credit note 00023, cancel | CreditMemo 184 | ✅ deleted (GET → 610); status Deleted |
| E4 | debit note ACC-PINV-2026-00019, cancel | VendorCredit 186 | ✅ deleted; status Deleted |
| E5 | cancel ACC-PINV-2026-00018 | Bill 185 | ✅ deleted (GET → 610) |
| E5 | amend → 00018-1 (server-side copy, old ID copied) | new Bill 187 | ✅ copied ID cleared; 100.00 = ERPNext |
| E5 | amend ACC-PINV-2026-00020 → -1 (Duplicate-style copy, no_copy respected) | Bill 188 deleted → new Bill 189 | ✅ 60.00 = ERPNext |
| E6 | rename customer, set CA address | Customer 64 | ✅ name and BillAddr (CA) updated |

**Correction: Amend copies `no_copy` fields.**
- Frappe's Amend copies `no_copy` fields: `create_new.js` `copy_doc` skips them only when not amending. So UI amendments carried the original's QuickBooks fields too, not only server-side copies.
- Since `4f3cfaf`, `before_insert` clears every `quickbooks_*` field on amendments of Sales Invoice, Purchase Invoice and Payment Entry. Pull amendments, which set `flags.from_quickbooks`, keep theirs.
- A patch sets `no_copy = 1` on every QuickBooks custom field, which protects Duplicate.

**Deleting a CreditMemo that is applied to an invoice** (invoice $50, CreditMemo $20, applied with a $0 "link" Payment):
- QBO **does not block** the delete. It returns `status: Deleted` and **un-applies the credit**: the invoice balance goes from $30 back to $50, and its `LinkedTxn` is emptied.
- The $0 link Payment stays behind as an empty shell (no lines, total 0).
- In ERPNext, cancelling the credit note also restores the original invoice's outstanding amount, so both sides match, **provided QBO applied the credit to the same invoice**. Credits QBO auto-applied to another invoice (seen on 00009-1) are handled in slice 1j.

**Re-run after the delete record and amend fixes** (1 Dec 2026): E1–E6 all ✅.
- Invoice 193 voided, then updated by amend (324.75 = ERPNext).
- CreditMemo 195, VendorCredit 197 and Bill 196 deleted, each with its Comment (id, DocNumber, amount, date).
- Amended bills went to new Bills 198 and 200.
- Gap found: vendor credits are pushed without a DocNumber, so their comment shows "-" (Phase 2).

**Check for cancelled documents still active in QBO** (read-only):
- Command: `bench --site <site> execute quickbooks_connector.patches.check_cancelled_bills.run`.
- On development.localhost: 6 checked, 0 still active.
- Run it on client sites; any listed record was cancelled before Phase 0 and needs a manual delete in QBO.

---

## 8a. Sandbox-complete build (2 Dec 2026, branch `feature/sandbox-complete`)

All 242 unit tests and push regression E1–E6 pass after every phase; each phase was also run live on sandbox "US 6941" with fresh demo data.

| Phase | Commit | Delivered | Sandbox evidence |
|---|---|---|---|
| 1 Tokens | `042c517` | Redis lock around refresh + re-check after the lock; tokens shared through Redis; `requestid` on every QBO write, reused on retry | 2 rounds × 6 parallel processes: all OK, exactly 1 refresh per round |
| 2 Paid edits / voids | `783a30a` | Edit of a paid invoice / bill: cancel payments → cancel → amend → submit → payments amended onto the new doc, one transaction, rollback + Sync Issue on failure. Void / delete: payments become unallocated advances, applied when QBO links them later. Payments and BillPayments pulled. Zero QBO calls (tested) | Invoice + $100 payment, qty edit → SINV-00067-1 with PAY-00030-1; void → $100 advance; linked in QBO to a new invoice → applied (SINV-00068). Bill + $80 payment: edit → PINV-00057-1, delete → $80 advance |
| 3 Purchase | `1443874` | Expenses per D14 (edit = amend, delete = cancel); credit memos / vendor credits applied in QBO → Credit / Debit Note JE against the invoice / bill; bills pushed with item lines (D15); vendor credits pushed with DocNumber; missing accounts auto-created (D17) | Card expense 310 → paid ACC-PINV-2026-00063 (Visa and Fuel accounts created), edit → -1. Cheque expense → JV-00002, delete → cancelled. Credit memo applied: invoice 240 → 190 = QBO. Vendor credit applied: bill 150 → 120. Bill 319 with item + account lines |
| 4 Multi-currency | `7f17dc5` | CurrencyRef + ExchangeRate both ways; Debtors / Creditors per currency auto-created; QBO party created in its currency; Payment Entries at the QBO rate with ERPNext exchange gain / loss; currency + rate pull | EUR invoice at 1.10 → SINV-00077 (€200 = $220, Debtors EUR); €120 paid at 1.12 → PAY-00032 + gain $2.40 (JV-00006); EUR invoice pushed at 1.09 → QB 332, customer created in EUR; EUR bill at 1.08 → PINV-00071 (Creditors EUR) |
| 5 Hardening | `035a168` | Supplier / Item edits and disabled status pushed; Customer disabled → Active false; Stale Object (5010) re-read + one retry | Vendor renamed + email + inactive; item description + inactive; customer inactive; vendor update sent with stale SyncToken 2 saved as token 4 after one retry. The sandbox sends **no code** for this error, only `Message: "StaleObjectError"`; both are matched |

### Final round (2 Dec 2026)

| Item | Commit | Result | Sandbox evidence |
|---|---|---|---|
| O3 tokens out of Redis | `694416f` | Tokens only in the Quickbooks Setting Password fields; Redis holds only the lock; after the lock the tokens are re-read with `frappe.db.get_value` / `get_decrypted_password` on a separate short-lived DB connection (fresh committed view without committing the caller's work, no locking reads); old Redis keys deleted (patch `clear_token_cache` + on every refresh) | 2 × 6 parallel processes, each inside an open transaction: 6/6 OK, 1 refresh per round, 0 token keys in Redis |
| O2 one HTTP path | `28dae49` | Manual credit memo, vendor credit, invoice / bill amend, payment void and `check_cancelled_bills` go through `make_request` (requestid, 5010 retry, timeouts); `qbo_post` removed; `make_request(missing_ok=True)` for expected 610s. A test fails on any `requests.` use outside `make_request` and the two OAuth token posts | E1–E6 pass; payment 367 voided via the manual action; check_cancelled_bills 73/73, 0 Error Logs |
| O4 EUR expense, no vendor | `3d33d87` | **Bug found and fixed:** EUR line amounts were posted unconverted to USD expense accounts, so the Journal Entry was refused (difference −7.25). Rows are now in their account currency, rounding absorbed, edits compared in company currency | Purchase 368, €80.55 at 1.09 → ACC-JV-2026-00007: Meals 54.50 + Office 33.30 Dr / EUR Petty Cash 87.80 (€80.55) Cr; memo edit → token only; rate 1.12 → -00007-1 (90.22) |
| O1 card refunds | `9b67aea` | Credit = true: vendor → paid Purchase Invoice return; otherwise → reversed Journal Entry; edit amends, delete cancels | Purchase 369 ($25, vendor) → ACC-PINV-2026-00084 (Mastercard Dr / Fuel Cr), edit → -1 ($30); Purchase 370 ($12.40, no payee) → ACC-JV-2026-00008, delete → cancelled |
| Reconciliation | `b0414c6` | `bench --site <site> execute quickbooks_connector.reconcile.run`: open balance per party per currency, mismatches broken down per document | 42 match, 26 mismatch, each explained (§8b) |

### 8b. Reconciliation on the sandbox (2 Dec 2026)

Customers 23 match / 18 mismatch; vendors 19 match / 8 mismatch. All EUR parties match. Causes:

| Cause | Parties | Expected? |
|---|---|---|
| Intuit sample data last changed before the first pull window (Oct 2026); never pulled | 15 customers, 6 vendors (e.g. Invoice 129, Bill 19) | Yes: the first pull covers 30 days (Q4: sync start date) |
| Payment recorded in QuickBooks on 26–27 Nov, before payments were part of the pull and before the incremental window; the invoice / bill reached ERPNext separately | Weiskopf (SINV-00028 / Inv 34, SINV-00027 / Inv 153, SINV-00006 / Inv 145: Payment 164, 154), United States Treasury (PINV-00013 / Bill 159: BillPayment 160) | No → **O7** |
| Paid invoice edited in QuickBooks on 30 Nov, when this still meant "comment, manual amend" | Bay Garden Supply (SINV-00040 / Inv 223, 82.90 vs 215.80) | Fixed since phase 2; a re-pull of Invoice 223 would amend it |
| Test of the manual "void payment" action: Payment 367 voided in QuickBooks, its Payment Entry ACC-PAY-2026-00033 left submitted | Bay Garden Supply (SINV-00091 / Inv 366, 70 vs 120) | Test residue; the next pull cancels the Payment Entry (voided payment) → **O9** |
| Amendment made before the 1 Dec 12:15 amend fix carried the cancelled original's id (Bill 180, deleted) and was never pushed | E4 Supplier 121132 (PINV-00016-1) | Test residue from before Phase 0 fix |
| Push failed (sandbox network error, 1 Dec 13:24) before Sync Issues existed: sync status Error, no Sync Issue | E4 Supplier 132319 (PINV-00030-1) | No → **O8** |

### 8c. Import and reconciliation to zero (2 Dec 2026)

| Item | Commit | Result |
|---|---|---|
| Weiskopf ACC-SINV-2026-00028 (375.00 vs 158.50) | `fc485aa` | **Bug.** Credit note ACC-SINV-2026-00011 (against already-paid -00010, credit open on itself) was pushed as CreditMemo 163; QuickBooks auto-applied it (Preferences: AutoApplyCredit = true) to Invoices 145 and 34 through the $0 Payment 164. The pull skipped every credit note with a `return_against`, so it could never follow. Same on the purchase side: debit note ACC-PINV-2026-00011 → Bill 159 (US Treasury) via BillPayment 160. Now the note's own open credit decides |
| O7 linked payments + import | `7fa0a39` | Payments in a pulled document's `LinkedTxn` are pulled whatever their date. "Import from QuickBooks" (setting `sync_start_date`): background job, masters then documents then payments, paged, normal per-record pull with Sync Issues |
| O9 manual void | `3778948` | `manual_void_payment` removed; void only from Payment Entry cancel; test guards it. Live: cancel ACC-PAY-2026-00034 → Payment 380 voided |
| O8 old failures | `a42a860` | Patch: Sync Issue for every Error / Failed document without one (1 found: ACC-PINV-2026-00030-1) |
| Manual-amend leftovers | `b46b816` | Documents an older pull marked "needs manual amend" are re-checked although the SyncToken is unchanged (ACC-SINV-2026-00040, ACC-PINV-2026-00043-1) |
| Copied links | `89334ba` | Patch + retry route for amendments carrying a deleted original's id (ACC-PINV-2026-00016-1) |
| Import findings | `89e92f1` | Payments matched per company (15 old Payment Entries in "DTDC (Demo)" carry this realm's payment ids); fractional QuickBooks quantities move a non-stock item to UOM "QuickBooks Unit" |
| API-voided payments | `1e1481f` | A payment voided through the API (total 0, no lines, no note) is a void; Entity Map fallback when the id field was cleared (ACC-SINV-2026-00091) |
| Credits applied by hand | `78dd33f` | Credits already allocated by any voucher (Payment Ledger) are not allocated or flagged again (QBI-00495) |

Import since 2025-01-01: run 1: 88 created, 14 updated, 166 skipped, 32 failed (fixed above); run 2: 16 created, 278 skipped, 1 failed (Invoice 42). Leftovers repaired only by the sync: PINV-00016-1 → new Bill 382 and PINV-00030-1 → Bill 381 (automatic retry of their issues), SINV-00040 → -1 (re-pull: amended, payment moved), PINV-00043-1 → -2 (retry), SINV-00091 (re-pull of Payment 367 cancelled ACC-PAY-2026-00033), Weiskopf / US Treasury (credit links pulled with their documents).

**Final reconciliation: customers 43 match / 0 mismatch, vendors 29 match / 0 mismatch** (EUR parties included). E1–E6 pass; 269 tests pass.

### Open (carried to production work)

| # | Item | Notes |
|---|---|---|
| ~~O1–O4, O7–O9~~ | | Done (§8a, §8c) |
| O5 | Credit links only when QBO shows the application | A credit QBO applies without a Payment/BillPayment link stays open in ERPNext (not seen on the sandbox) |
| O6 | Out of scope by decision (D18) | Webhooks, load test, UK regression, real-data account mapping, VAT code 12 |
| O10 | QuickBooks "Automatically apply credits" is on in the sandbox | A credit note pushed from ERPNext is applied by QuickBooks to the customer's oldest open invoices, not to its original. The pull now follows QuickBooks, so balances match, but which invoice gets the credit is QuickBooks' choice. Decide per client: turn the preference off, or accept |
| O11 | 15 Payment Entries in company "DTDC (Demo)" with this realm's payment ids | Made on 26 Nov by the old Sync Payments under another company; now ignored by the pull. Cancelling them needs a fiscal year for DTDC (Demo); a person should decide (test data) |
| O12 | QuickBooks Invoice 42 (sample "1013", paid) | The API returns it with no item lines (only a subtotal, linked to a StatementCharge); ERPNext can't hold an invoice without lines. Open Sync Issue QBI-00487; no balance effect (balance 0). Its Payment 98 sits as an unallocated advance for Travis Waldron |
| O13 | Items moved to "QuickBooks Unit" | Done automatically for non-stock items with fractional quantities (Design, Gardening); a stock item with stock transactions fails with a reason instead |

---|---|---|
| ~~O1~~ | Card refunds | Done (`9b67aea`) |
| ~~O2~~ | Direct QuickBooks calls without the 5010 retry | Done (`28dae49`) |
| ~~O3~~ | Tokens in Redis | Done (`694416f`) |
| ~~O4~~ | Multi-currency expenses as Journal Entry | Tested live; bug fixed (`3d33d87`) |
| O5 | Credit links only when QBO shows the application | A credit QBO auto-applies without a Payment/BillPayment link stays as an open credit note in ERPNext |
| O6 | Out of scope by decision (D18) | Webhooks, load test, UK regression, real-data account mapping, VAT code 12 |
| O7 | Payments older than the pull window | When an invoice / bill is pulled or its payment was made before the window, payments in its `LinkedTxn` are not fetched. Fix: after creating / matching a document, pull the payments it links; plus a one-off "pull payments since sync start" for go-live |
| O8 | Failed pushes from before Sync Issues | Documents with `quickbooks_sync_status = Error` and no Sync Issue are invisible on the dashboard. Fix: backfill patch opening an issue for each |
| O9 | Manual "void payment" action | Voids in QuickBooks but leaves the Payment Entry submitted until the next pull cancels it. Fix: run it only from Payment Entry cancel, or cancel the Payment Entry with it |

---|---|---|
| O1 | Card credits / refunds (QBO Purchase with `Credit: true`) not pulled | Logged as skipped in the pull result; needs a return Purchase Invoice or reversing JE |
| O2 | 5010 retry only on `make_request` | Writes that still post directly (token endpoint aside) do not retry a stale token |
| O3 | Tokens shared through Redis | Refresh token sits in Redis in clear text for the cache lifetime; acceptable on a private Redis, review for production |
| O4 | Multi-currency expenses as Journal Entry | Built and unit-tested; only USD expenses run live |
| O5 | Credit links only when QBO shows the application | A credit QBO auto-applies without a Payment/BillPayment link stays as an open credit note in ERPNext |
| O6 | Out of scope by decision (D18) | Webhooks, load test, UK regression, real-data account mapping, VAT code 12 |

---

## 9. Sources

- [S1] Intuit, Configure webhooks: <https://developer.intuit.com/app/developer/qbo/docs/develop/webhooks/configure-webhooks>
- [S2] Intuit, Webhooks overview: <https://developer.intuit.com/app/developer/qbo/docs/develop/webhooks>
- [S3] Apideck, How to integrate your app with QuickBooks Online (2026): <https://www.apideck.com/blog/how-to-integrate-your-app-with-quickbooks-online>
- [S4] Intuit Developer (Medium), Changes to our Accounting API: <https://medium.com/intuitdev/changes-to-our-accounting-api-that-may-impact-your-application-c330bd1a06f5>
- [S5] Zuplo, QuickBooks API complete developer's guide (2026): <https://dev.to/zuplo/quickbooks-api-complete-developers-guide-2026-3l77>
- [S6] Intuit, Automated sales tax (US locales): <https://developer.intuit.com/app/developer/qbo/docs/workflows/calculate-sales-tax/automated-sales-tax-for-us-locales>; Manage sales tax for US locales: <https://developer.intuit.com/app/developer/qbo/docs/workflows/manage-sales-tax-for-us-locales>
- [S7] Intuit, Change data capture: <https://developer.intuit.com/app/developer/qbo/docs/learn/explore-the-quickbooks-online-api/change-data-capture>
- [S8] Intuit blog (CDC limits): <https://blogs.intuit.com/?p=33812>; Databricks QuickBooks connector limits: <https://docs.databricks.com/aws/en/ingestion/lakeflow-connect/quickbooks-limits>
- [S9] Intuit, Publishing requirements: <https://developer.intuit.com/app/developer/qbo/docs/go-live/publish-app/platform-requirements>
- [S10] Intuit, REST API features: <https://developer.intuit.com/app/developer/qbo/docs/learn/rest-api-features>; Batch: <https://developer.intuit.com/app/developer/qbo/docs/learn/explore-the-quickbooks-online-api/batch>
- [S11] Intuit, API call limits and throttles: <https://developer.intuit.com/app/developer/qbo/docs/learn/limits-and-throttles>
- [S12] Hookdeck, Guide to QuickBooks webhooks: <https://hookdeck.com/webhooks/platforms/guide-to-quickbooks-webhooks-features-and-best-practices>; PR #310 (Nov 2026): <https://github.com/hookdeck/webhook-skills/pull/310>
- [S13] Intuit, Webhooks best practices: <https://developer.intuit.com/app/developer/qbo/docs/develop/webhooks/best-practices>
- [S14] CData, QuickBooks Online GETDELETED: <https://cdn.cdata.com/help/RNM/py/pg_getdeleted.htm>
- [S15] Intuit, Authorization FAQ: <https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/faq>; OAuth token management: <https://blogs.intuit.com/2024/06/03/oauth-token-management-done-the-right-way/>
- [S16] Truto, Writing back to QuickBooks and Xero: <https://truto.one/blog/can-ai-agents-write-data-back-to-accounting-systems-like-quickbooks/>
- [S17] Infiplex, SyncToken & duplicate name errors: <https://infiplex.com/quickbooks-online-synctoken-duplicate-name-errors>
- [S18] Frappe docs, QuickBooks Migrator: <https://docs.frappe.io/erpnext/v13/user/manual/en/accounts/quickbooks-migrator>
- [S19] Frappe Cloud marketplace, Quickbooks Master Sync: <https://cloud.frappe.io/marketplace/apps/quickbooks_master_sync>
- [S20] Odoo Apps, qbo_connect: <https://apps.odoo.com/apps/modules/19.0/qbo_connect>
- [S21] Odoo Apps, QuickBooks Online Connector PRO: <https://apps.odoo.com/apps/modules/19.0/quickbooks_online_odoo_connector>
- [S22] Odoo Apps, afi_quickbooks_connector: <https://apps.odoo.com/apps/modules/18.0/afi_quickbooks_connector>
- [S23] Odoo Apps, TV QBO Connector: <https://apps.odoo.com/apps/modules/19.0/tv_qbo_connector/>
- [S24] Celigo, error handling and auto-retry: <https://docs.celigo.com/hc/en-us/articles/10972500798107>
- [S25] Workato, QuickBooks Online runtime errors: <https://docs.workato.com/en/connectors/quickbooks/quickbooks-troubleshooting-runtime>
- [S26] Intuit, Troubleshoot QuickBooks Online issues with OneSaas: <https://quickbooks.intuit.com/learn-support/en-us/help-article/sync-data/troubleshoot-quickbooks-online-issues/L5CfdnwpN_US_en_US>
