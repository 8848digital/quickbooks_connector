# Sales Invoice and credit notes

A submitted Sales Invoice becomes a QuickBooks **Invoice**, and a credit note (Sales Invoice return) becomes a QuickBooks **Credit Memo**. Amending and cancelling are followed in QuickBooks too.

## 1. Where to see the sync

The QuickBooks fields are at the top of the Sales Invoice form:

| Field | Description |
|---|---|
| QuickBooks Sync Status | Pending, Synced, Synced with Warning, Error, Voided or Deleted. |
| QuickBooks Sync Error | The reason when the push failed. |
| QuickBooks Invoice ID | The QuickBooks record's ID. |
| QuickBooks Entity | Invoice or CreditMemo. |
| QuickBooks Doc Number | The number in QuickBooks: the ERPNext invoice number (shortened to 21 characters if longer). |
| QuickBooks Last Sync | When it was last sent or pulled. |

In the **Sales Invoice list**, the status indicator stays ERPNext's own (Paid, Unpaid, Overdue…). It shows **Sync Error** or **QB Tax Warning** instead only when the QuickBooks sync needs attention. **QuickBooks Sync Status** is a list column and a filter.

## 2. Push an invoice

There are three ways:

| Way | How |
|---|---|
| Automatically | Tick **Auto Push Sales Invoice on Submit** in Quickbooks Setting. The invoice is sent when you submit it. |
| One invoice | On a submitted invoice without a QuickBooks ID, click **QuickBooks > Push to QuickBooks**. |
| Several invoices | In the Sales Invoice list, select invoices, then **Actions > Push to QuickBooks**. Invoices already synced are left out. |

### Example

1. Create a Sales Invoice: Customer **Sunrise Landscaping**, Item **HOSE-01**, Qty 1, Rate 100.
2. Select **Sales Taxes and Charges Template** `8.25% - UTC`.
3. Click **Save**, then **Submit**.

**Expected result**

| | ERPNext | QuickBooks |
|---|---|---|
| Total | $108.25 (100 + 8.25 tax) | Invoice total $108.25, tax $8.25 |
| Number | ACC-SINV-2026-00140 | Invoice no. ACC-SINV-2026-00140 |
| Status | QuickBooks Sync Status **Synced**, QuickBooks Invoice ID filled | Open, balance $108.25 |

### Discount, charges and rounding (US)

The QuickBooks invoice shows the same total as ERPNext. What ERPNext adds below the items is sent as extra lines:

| ERPNext | QuickBooks invoice |
|---|---|
| **Additional Discount** | A discount line; tax is worked out after the discount. |
| A row in **Sales Taxes and Charges** that is not sales tax (freight, handling) | A line on the service item **ERPNext charge - <account>** (made the first time, its income account the charge account), not taxable. |
| **Rounding Adjustment** (only for currencies that round to whole units, such as CAD or GBP) | A line on **ERPNext charge - Round Off**. It can be negative. |

**Example:** Item 2 × 50 = 100, **Additional Discount** 10, freight 15 (account *Freight and Forwarding Charges*), sales tax 6% on 90 = 5.40.

| | ERPNext | QuickBooks |
|---|---|---|
| Lines | Item 100, discount −10 | Item 100, discount 10, *ERPNext charge - Freight and Forwarding Charges* 15 |
| Tax | 5.40 | 5.40 |
| Total | $110.40 | $110.40 |

Sales receipts and credit notes get the same lines. In the UK region these lines are not sent yet; the total check shows the difference.

### Total check

After the push, the total QuickBooks saved is compared with the ERPNext rounded (else grand) total, to the cent. A difference sets **Synced with Warning** and opens a Sync Issue *Total Mismatch* with both totals. See [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md#error-types).

## 3. Cancel an invoice

1. Open the invoice.
2. Click **Cancel** and confirm.

**Expected result**
- **ERPNext:** QuickBooks Sync Status **Voided**.
- **QuickBooks:** the same invoice is **voided**: it stays in the list with total $0.

## 4. Amend an invoice

1. Open the cancelled invoice.
2. Click **Amend**.
3. Change **Qty** from 1 to 3.
4. Click **Save**, then **Submit**.

**Expected result**
- **ERPNext:** invoice ACC-SINV-2026-00140-1, total **$324.75**, Synced.
- **QuickBooks:** the **same** invoice (same ID and number) is updated to $324.75. No new invoice is created.

:::note
An amendment of an invoice that is in QuickBooks is always sent, even when auto push is off. If it failed, use **QuickBooks > Update QB Invoice** on the amendment.

Every line is sent. An item that is not in QuickBooks yet is created there first, as for a new invoice. If it can't be created (for example **Create missing masters in QuickBooks** is off), the amendment is not sent and **QuickBooks Sync Error** names the item: push the item, then click **Update QB Invoice**.
:::

## 5. Credit notes

A credit note is pushed when you submit it (if auto push is on) or with **QuickBooks > Create Credit Memo in QB**. Afterwards the button shows **Credit Memo Synced ✓**.

What happens to the credit in QuickBooks depends on ERPNext's **Update Outstanding for Self**:

| Update Outstanding for Self | ERPNext | QuickBooks |
|---|---|---|
| **Unticked** | The credit reduces the original invoice's outstanding at once. | The Credit Memo is **applied** to the original invoice. A comment "Applied to … in QuickBooks too" is added. |
| **Ticked** (ERPNext's default) | The credit stays open on the credit note until you reconcile it. | The Credit Memo stays **unapplied**. |

### Example

1. Create and submit a Sales Invoice for Sunrise Landscaping: HOSE-01, Qty 1, Rate 60, no tax template.
2. On it, click **Create > Return / Credit Note**.
3. Set the amount to −20 (Qty −1, Rate 20).
4. **Untick** **Update Outstanding for Self**.
5. Click **Save**, then **Submit**.

**Expected result**

| | ERPNext | QuickBooks |
|---|---|---|
| Credit note | −$20, Synced, QuickBooks Entity *CreditMemo* | Credit Memo $20, applied to the invoice |
| Invoice balance | Outstanding $40 | Balance $40 |

## 6. Cancel a credit note

1. Open the credit note.
2. Click **Cancel** and confirm.

**Expected result**
- **ERPNext:** QuickBooks Sync Status **Deleted**. A comment records the QuickBooks ID, number, amount and date of the Credit Memo.
- **QuickBooks:** the Credit Memo is **deleted** (QuickBooks can't void a Credit Memo). The invoice's balance goes back up.

:::caution
QuickBooks applies credits automatically when its setting **Automatically apply credits** is on, sometimes to another invoice of the same customer. Turn it off in QuickBooks (**Settings > Account and settings > Advanced > Automation**) so credits go only where ERPNext puts them.
:::

## 7. Taxes (US)

- Each line is sent as taxable (`TAX`) or non-taxable (`NON`), and ERPNext's tax amount is sent as the invoice's total tax.
- If QuickBooks ends up with a different tax amount, the invoice is still synced, with status **Synced with Warning**, and a Sync Log entry "QuickBooks Sales Tax Mismatch" shows both amounts.

See [US sales tax](us-sales-tax.md).

## Related topics

- [Customers, suppliers and items](customers-suppliers-and-items.md)
- [Payment Entry](payment-entry.md)
- [US sales tax](us-sales-tax.md)
- [Invoices, credit memos and sales tax](invoices-credit-memos-and-sales-tax.md) (from QuickBooks)
- [Troubleshooting](troubleshooting.md)
