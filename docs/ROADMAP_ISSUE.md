<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Roadmap issue: QuickBooks API features not built yet

The text of the roadmap issue on GitHub. Edit it here first, then copy it to the issue.

What the QuickBooks Online Accounting API supports that the connector does not use yet, from the 18 Dec 2026 review. Each item gets its own issue before work starts; tick it here when its PR is merged.

**Accounting**
- [x] **Trial balance check** (#77): compare QuickBooks `reports/TrialBalance` (and Profit and Loss) with the ERPNext Trial Balance per account, next to today's party and bank balance check. It also finds sales booked to another income account: a QuickBooks invoice line takes its income account from the item, so a QuickBooks item whose income account differs from the ERPNext row's account shows up here (#75).
- [ ] **Webhooks** for an instant pull, built in the **CloudEvents** format Intuit is moving all apps to; the 5-minute pull stays as the fallback.
- [ ] **Batch API**: up to 30 operations per call, for the first import and bulk push (fewer calls, faster).
- [ ] **Inventory**: QuickBooks Inventory items, quantity on hand and cost of goods sold. Today ERPNext owns stock (GO_LIVE_RUNBOOK 2.6). The **InventoryAdjustment** endpoint (released September 2024; US QuickBooks Plus and Advanced; we send minorversion 75) could carry Stock Reconciliation / Stock Entry, if the decision changes.
- [ ] **Sub-customers / jobs** (Customer `ParentRef`) and **sub-accounts** (Account `ParentRef`).
- [ ] **Billable expenses**: a bill or expense line billable to a customer (`BillableStatus`, `CustomerRef`), to invoice it again.
- [ ] **1099 contractors** (US): Vendor `Vendor1099` and `TaxIdentifier` ↔ Supplier `irs_1099` and `tax_id` (#97). The tax ID is masked when QuickBooks returns it.
- [ ] **Budgets**: QuickBooks budgets are read-only in the API → ERPNext Budget (one way).
- [ ] **Recurring transactions**: QuickBooks recurring invoice / bill templates (create, read, delete) ↔ ERPNext Auto Repeat.
- [x] **Paid Purchase Invoice (Is Paid)** → QuickBooks expense (`Purchase`) (#55).

**Other documents**
- [ ] **Estimates** ↔ ERPNext Quotation.
- [x] **Purchase Orders**: ERPNext Purchase Order → QuickBooks, one way (#74). The bill can't be linked to the order through the API: the order is closed when fully billed.
- [ ] **Purchase Orders made in QuickBooks** → ERPNext (optional pull). Today they are not imported.
- [ ] **Attachments** (`Attachable`): files attached to pushed Sales and Purchase Invoices (optionally the print PDF), and optionally QuickBooks attachments on pulled documents.
- [ ] **Employees**: QuickBooks `Employee` ↔ ERPNext Employee (no HRMS), and Employee as a party on journal rows, payments and expenses.
- [ ] **Time tracking**: QuickBooks `TimeActivity` ↔ ERPNext Timesheet (only if the client asks).

**Not possible with the QuickBooks Online API** (closed, with the reason)
- **Item Receipt**: QuickBooks Desktop only. QuickBooks Online has no goods-received record; Purchase Receipts stay in ERPNext.
- **Payroll** (paychecks, payroll liabilities, pay items): not in the Accounting API. Intuit's Payroll API is for approved partners only. Payroll totals can come in as journal entries.
- **1099 forms** and the 1099 account mapping: not in the API. Only the vendor's 1099 flag and tax ID are (#97). Forms are filed in QuickBooks.
- **Sales Orders**: not a QuickBooks Online record.
- **Delayed charges and delayed credits**: not in the API.
- **Leads**: QuickBooks has no API for leads.
- **Project creation**: the Accounting API reads projects only (a customer flag). Creating them needs Intuit's partner GraphQL API.

**Expected result:** each item is either built (with its own issue and PR) or closed with the reason it is not needed.
