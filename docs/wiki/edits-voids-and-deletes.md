# Edits, voids and deletes in QuickBooks

When a document that is already in ERPNext is edited, voided or deleted in QuickBooks, the next pull changes the ERPNext document to match, keeping ERPNext's rule that a submitted document is never edited in place.

## 1. What happens

| Change in QuickBooks | Result in ERPNext |
|---|---|
| Only the memo, message or email changed | The **Remarks** and SyncToken are updated. No amendment. Result *Updated*: "edited in QuickBooks (not financial)". |
| Amounts, lines, dates, customer or vendor changed, document not paid | The document is **cancelled** and an **amendment** ("-1") with the new values is submitted. |
| Same, document paid **by Payment Entries** | The payments are cancelled, the document is amended, and the payments are re-made against the amendment ("-1" points at "-1"). |
| Same, document paid **in another way** (credit note, journal entry) | Not changed automatically. A comment "Edited in QuickBooks, needs manual amend" and a Sync Issue *Has Payments* tell you to amend it by hand. |
| **Voided** | The document is **cancelled**. Its payments are re-made as **unallocated advances**, so the money is not lost. |
| **Deleted**, document made in QuickBooks | The document is **cancelled**. |
| **Deleted**, document made in ERPNext | Kept and flagged (default), or cancelled. See [section 5](#5-a-document-made-in-erpnext-is-deleted-in-quickbooks). |

Nothing is sent back to QuickBooks: QuickBooks already has the change.

## 2. Example: edit a paid invoice

Sunrise Landscaping's invoice (HOSE-01 × 2) was pulled, and a $100 payment on it was pulled too.

1. In QuickBooks, open the invoice and change **Qty** from 2 to 3.
2. Click **Save and close**.
3. In ERPNext, click **Pull from QuickBooks**.

**Expected result**

| | QuickBooks | ERPNext |
|---|---|---|
| Invoice | Same invoice, new total | Original **cancelled**; amendment "-1" submitted with the new total (result *Updated*) |
| Payment | $100, still applied | Payment Entry "-1" of $100, allocated to invoice "-1" |
| Balance | New total − 100 | Outstanding = new total − 100 |

## 3. Example: void a paid invoice

1. In QuickBooks, open the same invoice and click **More > Void**, then **Yes**.
2. Pull.

**Expected result**

| | QuickBooks | ERPNext |
|---|---|---|
| Invoice | Voided, total $0 | Invoice "-1" **cancelled**, QuickBooks Sync Status *Voided* |
| Payment | $100, now unapplied | Payment Entry re-made as an **unallocated advance** of $100 |

:::tip
Use the advance on the customer's next invoice with **Get Advances Received**, as for any ERPNext advance.
:::

## 4. Example: memo-only edit

1. In QuickBooks, change only the **Message on invoice** of an invoice.
2. Pull.

**Expected result:** result *Updated*; the Sales Invoice's **Remarks** show the new message. The invoice is not amended.

## 5. A document made in ERPNext is deleted in QuickBooks

The setting **When a document made in ERPNext is deleted in QuickBooks** (Quickbooks Setting, section *QuickBooks → ERPNext Pull*) decides what the pull does. It applies to every document the connector sends: Sales and Purchase Invoices, credit and debit notes, Payment Entries (also supplier advances, refunds and transfers) and Journal Entries.

| Setting | Result in ERPNext |
|---|---|
| **Keep and flag** (default) | The document stays submitted. QuickBooks Sync Status *Deleted*, a comment that says why it is kept, and an open Sync Issue *Deleted in QuickBooks*. The issue is not retried automatically. |
| **Cancel in ERPNext** | The pull cancels the document, as for a document made in QuickBooks. |

The pull also finds deletes of the extra records a document owns in QuickBooks: the deduction journal of a payment, the journal of a supplier advance, and the $0 payments that link refunds, advances and journals. When only such a record is deleted, the document gets a comment and a Sync Issue (with both settings); its own record is still there.

**To send the document again,** click **QuickBooks > Push to QuickBooks** on it, or **Retry** on its Sync Issue. The connector first checks the linked records in QuickBooks. A deleted record is created again with a new id, the allocations are applied again, and a comment shows the old and new ids. The Sync Issue closes.

**To drop the document,** cancel it in ERPNext. Nothing is sent to QuickBooks (the record is already gone) and the Sync Issue closes.

### Example: supplier advance deleted in QuickBooks

A $50 Payment Entry (Pay, supplier Test Supp 1, no bills) was sent to QuickBooks as JournalEntry 996.

1. In QuickBooks, open JournalEntry 996 and click **More > Delete**.
2. In ERPNext, click **Pull from QuickBooks**.
3. Open the Payment Entry, then click **QuickBooks > Push to QuickBooks**.

**Expected result**

| After | ERPNext | QuickBooks |
|---|---|---|
| Step 2 | Payment Entry still submitted, status *Deleted*, comment "QuickBooks JournalEntry 996 was deleted in QuickBooks. This Payment Entry was made in ERPNext, so it is kept…", open Sync Issue *Deleted in QuickBooks* | JournalEntry 996 is gone |
| Step 3 | Status *Synced*, comment "…sent again as JournalEntry 1006", Sync Issue resolved | New JournalEntry 1006: Dr A/P (Test Supp 1) $50, Cr Checking $50 |

:::note
Deletes made in QuickBooks before version 0.4.0 were not detected. To handle them now (at most 30 days back), run the rescan. It lists the changes first and changes nothing:

```
bench --site <site> execute quickbooks_connector.qb_deleted.rescan --kwargs "{'since': '2026-12-01'}"
```

Run it again with `'dry_run': 0` to apply the list.
:::

## Related topics

- [How pulling works](how-pulling-works.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Troubleshooting](troubleshooting.md)
