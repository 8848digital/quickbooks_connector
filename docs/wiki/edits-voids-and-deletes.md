# Edits, voids and deletes in QuickBooks

When a document that is already in ERPNext is edited, voided or deleted in QuickBooks, the next pull changes the ERPNext document to match, keeping ERPNext's rule that a submitted document is never edited in place.

## 1. What happens

| Change in QuickBooks | Result in ERPNext |
|---|---|
| Only the memo, message or email changed | The **Remarks** and SyncToken are updated. No amendment. Result *Updated*: "edited in QuickBooks (not financial)". |
| Amounts, lines, dates, customer or vendor changed, document not paid | The document is **cancelled** and an **amendment** ("-1") with the new values is submitted. |
| Same, document paid **by Payment Entries** | The payments are cancelled, the document is amended, and the payments are re-made against the amendment ("-1" points at "-1"). |
| Same, document paid **in another way** (credit note, journal entry) | Not changed automatically. A comment "Edited in QuickBooks, needs manual amend" and a Sync Issue *Has Payments* tell you to amend it by hand. |
| **Voided**, document made in QuickBooks | The document is **cancelled**. Its payments are re-made as **unallocated advances**, so the money is not lost. |
| **Deleted**, document made in QuickBooks | The document is **cancelled**. |
| **Deleted** or **voided**, document made in ERPNext | Kept and flagged (default), or cancelled. See [section 5](#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks). |

Nothing is sent back to QuickBooks: QuickBooks already has the change.

**Documents made in ERPNext (US region).** The push adds lines that are not item rows in ERPNext: freight and other charges (*ERPNext charge - <account>* lines on invoices, account lines on bills), the rounding adjustment and a bill's write-off. The edit check counts them as those rows, compares the tax without the charge rows, and the total as the push sends it (rounded total, less the write-off). So a payment or credit applied in QuickBooks, which only raises the SyncToken, does not amend the document. (#70)

**What an amendment from QuickBooks keeps.** A line on an *ERPNext charge - <account>* item comes back as a **Sales Taxes and Charges** row (Actual) on that account, not as an item row. When the tax, the charges and the discount in QuickBooks are the same as on the cancelled invoice, the amendment keeps its **Sales Taxes and Charges Template**, its tax rows (for example four California rows) and its discount. When they changed, the tax comes from QuickBooks as one Actual row per tax rate.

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

## 3. Example: void a paid invoice made in QuickBooks

This invoice was made in QuickBooks and pulled. For an invoice made in ERPNext, see [section 5](#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks).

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

## 5. A document made in ERPNext is deleted or voided in QuickBooks

The setting **When a document made in ERPNext is deleted or voided in QuickBooks** (Quickbooks Setting, section *QuickBooks → ERPNext Pull*) decides what the pull does. A delete and a void are handled the same way. It applies to every document the connector sends: Sales and Purchase Invoices, sales receipts, credit and debit notes, Payment Entries (also bill payments, supplier advances, refunds and transfers) and Journal Entries, and to every record of these that QuickBooks can void (invoices, sales receipts, refund receipts, payments, bill payments, checks and expenses, journal entries).

| Setting | Result in ERPNext |
|---|---|
| **Keep and flag** (default) | The document stays submitted. QuickBooks Sync Status *Deleted* or *Voided in QuickBooks*, a comment that says why it is kept, and an open Sync Issue *Deleted in QuickBooks* or *Voided in QuickBooks*. The issue is not retried automatically. |
| **Cancel in ERPNext** | The pull cancels the document, as for a document made in QuickBooks. |

The connector's own changes are not flagged: when you cancel a document in ERPNext, the connector voids its invoice or sales receipt in QuickBooks and voids a payment or sets it to $0, and the next pull recognises these as its own.

The pull also finds deletes of the extra records a document owns in QuickBooks: the deduction journal of a payment, the journal of a supplier advance, and the $0 payments that link refunds, advances and journals. When only such a record is deleted or voided, the document gets a comment and a Sync Issue (with both settings); its own record is still there.

**To send the document again,** click **QuickBooks > Push to QuickBooks** on it, or **Retry** on its Sync Issue. The connector first checks the linked records in QuickBooks. A deleted or voided record is created again with a new id (a voided record can't be used again; it stays in QuickBooks with $0), the allocations are applied again, and a comment shows the old and new ids. The Sync Issue closes.

**To drop the document,** cancel it in ERPNext. Nothing is sent to QuickBooks (the record is already gone or voided) and the Sync Issue closes.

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

### Example: invoice voided in QuickBooks

A $100 Sales Invoice made in ERPNext was sent to QuickBooks as Invoice 1010.

1. In QuickBooks, open Invoice 1010 and click **More > Void**, then **Yes**.
2. In ERPNext, click **Pull from QuickBooks**.
3. Open the Sales Invoice, then click **QuickBooks > Push to QuickBooks**.

**Expected result**

| After | ERPNext | QuickBooks |
|---|---|---|
| Step 2 | Invoice still submitted, status *Voided in QuickBooks*, comment "QuickBooks Invoice 1010 was voided in QuickBooks. This Sales Invoice was made in ERPNext, so it is kept…", open Sync Issue *Voided in QuickBooks* | Invoice 1010 voided, $0 |
| Step 3 | Status *Synced*, comment "…sent again as Invoice 1011", Sync Issue resolved | New Invoice 1011, $100, same number; Invoice 1010 stays voided |

:::note
Deletes made in QuickBooks before version 0.4.0 were not detected. (Voids made before version 0.8.0 were handled the old way: the document was cancelled.) To handle them now (at most 30 days back), run the rescan. It lists the changes first and changes nothing:

```
bench --site <site> execute quickbooks_connector.pull.deleted.rescan --kwargs "{'since': '2026-12-01'}"
```

Run it again with `'dry_run': 0` to apply the list.
:::

## Related topics

- [How pulling works](how-pulling-works.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Troubleshooting](troubleshooting.md)
