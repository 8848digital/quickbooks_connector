# Invoices, credit memos and sales tax

An invoice or credit memo made in QuickBooks arrives in ERPNext as a submitted Sales Invoice or credit note, with its customer, address, items and sales tax.

## 1. A new invoice in QuickBooks

### Example

1. In QuickBooks, open customer **Sunrise Landscaping** (billing address in Oakland, CA).
2. Click **+ New > Invoice**.
3. Add product **HOSE-01**, Qty 2, Rate 100. QuickBooks adds the sales tax for Oakland.
4. Click **Save and close**. Note the total.
5. In ERPNext, click **Quickbooks Setting > Sync > Pull from QuickBooks**.

**Expected result**

| | QuickBooks | ERPNext |
|---|---|---|
| Document | Invoice, subtotal $200.00 plus the Oakland tax | Sales Invoice, **submitted**, result *Created* |
| Customer and address | Sunrise Landscaping, Oakland, CA | Same customer; created with its address if it was new |
| Items | HOSE-01 × 2 | HOSE-01 × 2 at $100 |
| Tax | The rates QuickBooks charged (state, county, city or district) | **One tax row per rate**, on tax accounts created for them |
| Total | Invoice total | **Grand Total = the QuickBooks total** |
| Link | – | QuickBooks Invoice ID, QuickBooks Doc Number and SyncToken filled |

:::note
Tax accounts for QuickBooks rates are created under **Parent Group for Pulled Tax Accounts** (else *Duties and Taxes*), named with the state, for example `CA - …`. See [US sales tax](us-sales-tax.md).
:::

## 2. Lines and accounts

- Item lines create or link the ERPNext item with the same code.
- Lines go to **Income Account for Pulled Invoices**, else the company's default income account.
- Fractional quantities (for example 3.5 hours) are accepted: an item whose unit must be a whole number (like *Nos*) is moved to the unit **QuickBooks Unit**, which allows fractions, together with its Item Prices, when it has no stock transactions.
- An invoice with no lines ERPNext can use (for example only a description line) fails with "no lines ERPNext can use".

## 3. Credit memos

A QuickBooks **Credit Memo** arrives as a submitted **credit note** (Sales Invoice return).

When QuickBooks **applies** the credit to an invoice (by hand, or automatically through a $0 payment), ERPNext gets a **Credit Note** journal entry that allocates the credit note against that invoice. The invoice's outstanding drops by the same amount as its QuickBooks balance.

### Example

1. In QuickBooks, create an invoice for Sunrise Landscaping: HOSE-01, Qty 2, Rate 120 ($240, no tax).
2. Click **+ New > Credit memo** for Sunrise Landscaping: $50. QuickBooks applies the credit to the invoice.
3. Pull.

**Expected result:** a Sales Invoice ($240), a credit note (−$50) and a Credit Note journal entry linking them. The invoice outstanding is **$190**, the same as the QuickBooks balance.

:::caution
If a QuickBooks payment applies a credit to an invoice that is **not in ERPNext**, the payment fails with a Sync Issue naming that invoice. The credit is never spread over other invoices. Pull or import the missing invoice, then **Retry**.
:::

## Related topics

- [How pulling works](how-pulling-works.md)
- [US sales tax](us-sales-tax.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md)
- [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md) (to QuickBooks)
