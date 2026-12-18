# Sync Dashboard and Sync Issues

Every record that fails to sync opens a **Sync Issue** with a plain reason. The **Sync Dashboard** shows them in one place, retries them, and tells you whether the connection is healthy.

## 1. Open the dashboard

**Go to:** QuickBooks Integration > Sync Dashboard (or Quickbooks Setting > Sync > Sync Dashboard)

| Part | What it shows |
|---|---|
| Cards | **Open issues**, **Resolved in 24 h**, **Last pull**, **Next automatic retry** |
| Open issues by type / by QuickBooks record | Counts per error type and per QuickBooks record type |
| Status | Connection, **Auto pull (5 min)** and **Auto retry** on or off, **Access token valid until** |
| Linked records | How many records are linked, per type |
| Open issues table | Issue, Status, Direction, QuickBooks record, ERPNext document, Reason, Tries, Next retry, and **Retry** / **Ignore** buttons |

Buttons at the top: **Sync now** (pulls from QuickBooks), **Retry all failed**. The menu has **All Sync Issues**, **Entity Map**, **Sync Log** and **Quickbooks Setting**.

## 2. The Sync Issue form

**Go to:** QuickBooks Integration > Sync Issues

| Field | Description |
|---|---|
| Resolution | **Open**, **Resolved** or **Ignored**. |
| Status | Validation Error, Error, Partial, Skipped or Success. |
| Error Type | See the table below. |
| Direction | **Push** (ERPNext → QuickBooks) or **Pull** (QuickBooks → ERPNext). |
| Operation | What was being done, for example Create, Update, Cancel. |
| Attempts / Next Automatic Retry | How many tries so far, and when the next one runs. |
| QuickBooks Entity / QuickBooks ID / QuickBooks Number | The QuickBooks record. |
| ERPNext DocType / ERPNext Document | The ERPNext document. |
| Message / Details | The reason, and the technical details. |
| First Seen / Last Seen / Resolved By / Resolved On | History. |

### Error types

| Error Type | Typical cause | What to do |
|---|---|---|
| Closed Period | The date is in a closed accounting period. | Open the period or change the date, then Retry. |
| Missing Mapping | An account, item, customer or setting is missing. | Create or map it, then Retry. |
| Validation | QuickBooks or ERPNext refused the data, for example a duplicate name or "Not supported yet". | Fix the data, then Retry; or Ignore. |
| Total Mismatch | The total QuickBooks saved differs from the ERPNext total. A push is checked every time: the message gives both totals ("Total check: QuickBooks Invoice 1079 total is 105.40, ERPNext total is 95.40"), and the document shows **Synced with Warning**. | Compare both documents and correct the wrong one, then **Mark Resolved**. A push total difference is not retried automatically. |
| API Error | QuickBooks didn't answer or returned an error. | Usually fixed by the automatic retry. |
| Stale Object | The record changed in QuickBooks meanwhile. | Retried automatically. |
| Has Payments | An edit in QuickBooks needs a manual amend in ERPNext. | Amend the document by hand. |
| Conflict | A customer, supplier or item changed in both systems since the last sync. The system where it was created won; **Details** shows both versions. | Check the record, fix it if needed, then **Mark Resolved**. The issue never closes by itself. |
| Deleted in QuickBooks / Voided in QuickBooks | A document made in ERPNext (or one of its link records) was deleted or voided in QuickBooks, and the setting is *Keep and flag*. Not retried automatically. | **Retry** (or **Push to QuickBooks** on the document) sends it again; or cancel the document in ERPNext. Either way the issue closes. See [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks). |

## 3. Retries

**Automatic.** With **Retry Failed Syncs Automatically** on, an open issue is retried after **1 min, 5 min, 30 min, 2 h and 6 h**. After that it waits for you.

**By hand.**

1. Open the Sync Issue.
2. Fix the cause (for example rename the customer).
3. Click **Retry**.

**Expected result:** the issue becomes **Resolved** and the record is in the other system. If it fails again, **Attempts** goes up and the message shows the new reason.

Other actions on the form:

| Button | What it does |
|---|---|
| Actions > Mark Resolved | Close the issue without retrying (you fixed it another way). |
| Actions > Ignore | Close the issue and stop retrying (for example a QuickBooks sample record you don't want). Later pulls skip that record as "skipped (ignored)": no new issue, and the pull moves past it. To sync it again, fix the cause and pull it with **Import from QuickBooks**, or delete the ignored issue. |
| View > Open ERPNext Document | Opens the ERPNext document. |
| View > View in QuickBooks | Opens the record in QuickBooks. |

:::note
An issue also closes by itself when the same record syncs successfully later, for example when you push the document again.
:::

## 4. Example: duplicate name

1. In ERPNext, create Customer **Greenleaf Nursery** (QuickBooks already has a **vendor** with that name).
2. Create and submit a Sales Invoice for it.
3. Open the Sync Dashboard.

**Expected result:** an open issue, Error Type *Validation*, Direction Push: "Cannot create Customer 'Greenleaf Nursery' in QuickBooks: the name is already used by another QuickBooks customer, vendor or employee. Rename the Customer in ERPNext or the record in QuickBooks."

4. Change the customer's **Customer Name** to `Greenleaf Nursery Customer` and save.
5. Open the Sync Issue and click **Retry**.

**Expected result:** the issue is **Resolved**; the invoice is in QuickBooks.

## 5. Linked records and the log

- **QuickBooks Entity Map** (*Linked Records*): one row per linked record: ERPNext document, QuickBooks entity and ID, **Created In** (ERPNext or QuickBooks), **Status** (Linked, Cancelled, Deleted in QuickBooks), last direction and SyncToken.
- **Quickbooks Sync Log**: every call to QuickBooks, with status Success, Failed or Info.

## Related topics

- [Troubleshooting](troubleshooting.md)
- [Balance check](balance-check.md)
- [How pulling works](how-pulling-works.md)
- [Developer reference](developer-reference.md)
