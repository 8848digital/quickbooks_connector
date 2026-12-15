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
| **Deleted** | The document is **cancelled**. |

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

## Related topics

- [How pulling works](how-pulling-works.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Troubleshooting](troubleshooting.md)
