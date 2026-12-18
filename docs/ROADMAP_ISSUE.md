<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Roadmap issue: QuickBooks API features not built yet

The text of the roadmap issue on GitHub. Edit it here first, then copy it to the issue.

What the QuickBooks Online Accounting API supports that the connector does not use yet, from the 18 Dec 2026 review. Each item gets its own issue before work starts; tick it here when its PR is merged.

**Accounting**
- [ ] **Trial balance check**: compare QuickBooks `reports/TrialBalance` (and Profit and Loss) with the ERPNext Trial Balance per account, next to today's party and bank balance check.
- [ ] **Webhooks** for an instant pull, built in the **CloudEvents** format Intuit is moving all apps to; the 5-minute pull stays as the fallback.
- [ ] **Batch API**: up to 30 operations per call, for the first import and bulk push (fewer calls, faster).
- [ ] **Inventory**: QuickBooks Inventory items, quantity on hand and cost of goods sold. Today ERPNext owns stock (GO_LIVE_RUNBOOK 2.6). The **InventoryAdjustment** endpoint (released September 2024; US QuickBooks Plus and Advanced; we send minorversion 75) could carry Stock Reconciliation / Stock Entry, if the decision changes.
- [ ] **Sub-customers / jobs** (Customer `ParentRef`) and **sub-accounts** (Account `ParentRef`).
- [ ] **Billable expenses**: a bill or expense line billable to a customer (`BillableStatus`, `CustomerRef`), to invoice it again.
- [ ] **1099 vendors** (US): the Vendor 1099 flag ↔ a Supplier field.
- [ ] **Budgets**: QuickBooks budgets are read-only in the API → ERPNext Budget (one way).
- [ ] **Recurring transactions**: QuickBooks recurring invoice / bill templates (create, read, delete) ↔ ERPNext Auto Repeat.
- [ ] **Paid Purchase Invoice (Is Paid)** → QuickBooks expense (`Purchase`). Today it goes as an open Bill.

**Other documents**
- [ ] **Estimates** ↔ ERPNext Quotation.
- [ ] **Purchase Orders** ↔ ERPNext Purchase Order (today a payment's order reference is sent as unapplied).
- [ ] **Attachments** (`Attachable`): PDFs and receipts on invoices and bills, both ways.
- [ ] **Time tracking**: QuickBooks `Employee` and `TimeActivity` ↔ ERPNext Employee and Timesheet (QuickBooks payroll is not in the API).

**Expected result:** each item is either built (with its own issue and PR) or closed with the reason it is not needed.
