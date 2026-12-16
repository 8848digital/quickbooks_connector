# Reconciliation

When you change which invoice a payment or a credit pays, the change is made in the other system too. This works in both directions. No document is cancelled for a change of links only.

## 1. ERPNext → QuickBooks

| You do in ERPNext | QuickBooks |
|---|---|
| **Payment Reconciliation**: allocate a payment or an advance to an invoice or bill | The QuickBooks Payment or Bill Payment is updated with the new lines. |
| **Payment Reconciliation**: allocate a **credit note** to an invoice (or a **debit note** to a bill) | ERPNext makes a Credit Note / Debit Note journal. The connector sends it as a **$0 Payment** (invoice + Credit Memo) or **$0 Bill Payment** (bill + Vendor Credit). Both balances drop. |
| **Unreconcile Payment** on a Payment Entry | The QuickBooks payment loses those lines: the money becomes **unapplied** again. |
| **Unreconcile Payment** on a supplier payment that leaves **no bill** | QuickBooks has no bill payment without a bill: the Bill Payment is deleted and the money is sent as a supplier advance journal entry. Allocating it to a bill later links that journal with a $0 bill payment. |
| Re-allocating a payment made in QuickBooks that also applies a credit memo, vendor credit or journal credit | The credits stay applied (their lines and the part of the invoice they pay); only the money lines change. |
| **Unreconcile Payment** on a credit note allocation | The $0 link is deleted: the invoice and the credit are open again. |
| An invoice or bill uses an **advance** (Advances table) | The advance's QuickBooks payment is applied to the invoice or bill. |

These changes are sent when the documents are already in QuickBooks. The Payment Entry or Journal Entry status shows **Pending** while the background job runs, then **Synced**.

### "Update Outstanding for Self" on a return

| On the Credit Note / Debit Note | QuickBooks |
|---|---|
| **Unticked** | The Credit Memo / Vendor Credit is **applied to the original** invoice or bill. |
| **Ticked** (ERPNext default) | The credit stays **unapplied**, as in ERPNext. When you allocate it later with Payment Reconciliation, it is applied in QuickBooks too (row 2 of the table above). |

### Example: allocate a credit note later

1. Sales Invoice $90 for Sunrise Landscaping, synced.
2. **Create > Return / Credit Note** for $25, keep **Update Outstanding for Self** ticked, Submit. QuickBooks: Credit Memo $25, unapplied; invoice balance $90.
3. Open **Payment Reconciliation**: company, party Sunrise Landscaping, account Debtors. Click **Get Unreconciled Entries**.
4. Select the credit note and the invoice, click **Allocate**, then **Reconcile**.

**Expected result:** a $0 Payment links Invoice ($25) and Credit Memo ($25). The invoice balance is **$65** and the credit is $0 in both systems.

## 2. QuickBooks → ERPNext

| You do in QuickBooks | ERPNext |
|---|---|
| Add an invoice to a payment, remove one, or change the amounts, with the **same payment total** | The **same** Payment Entry is re-linked: new links are reconciled, removed links are unreconciled. There is no cancel and amend. |
| Change the payment **total** | The Payment Entry is cancelled and amended (as before). |
| QuickBooks applies a deduction journal of an ERPNext Payment Entry to an invoice with a $0 payment (for example, by **Automatically apply credits**) | The unallocated amount of that Payment Entry is allocated to the invoice. |

The pull never sends anything back to QuickBooks while it does this.

:::note
Keep **Automatically apply credits** and **Automatically apply bill payments** off in QuickBooks. See [Limitations and roadmap](limitations-and-roadmap.md). If they are on, QuickBooks applies open credits and payments to the oldest invoices by itself, and the pull then makes the same allocations in ERPNext.
:::

## Related topics

- [Payment Entry](payment-entry.md)
- [Journal Entry](journal-entry.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Balance check](balance-check.md)
