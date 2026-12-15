# US sales tax

US invoices keep the sales tax ERPNext calculated when they go to QuickBooks, and QuickBooks invoices bring their tax rates into ERPNext, one row per rate.

## 1. Settings

**Go to:** Quickbooks Setting > Region & Sales Tax

| Field | Set it to |
|---|---|
| QuickBooks Region | **US** |
| Uses Automated Sales Tax (AST) | Read-only. Filled from QuickBooks when you click **Test Connection**. |
| US Sales Tax Code ID | Needed only when AST is **off**: click **QuickBooks > Fetch US Tax Codes** and pick the code. |

:::note
New QuickBooks US companies use **Automated Sales Tax (AST)**: QuickBooks works out the rate from the customer's address. The connector reads this setting from QuickBooks; you don't set it in ERPNext.
:::

## 2. ERPNext → QuickBooks

1. Each sales line is sent as **taxable** (`TAX`) or **non-taxable** (`NON`), from the item's tax in ERPNext.
2. ERPNext's total tax is sent for the whole invoice:
   - **AST on:** ERPNext's amount overrides the one QuickBooks would calculate.
   - **AST off:** the **US Sales Tax Code ID** is used.
3. After the push, the connector compares the tax in QuickBooks with ERPNext's.

| Result | QuickBooks Sync Status |
|---|---|
| Same tax (within $0.01) | **Synced** |
| Different tax | **Synced with Warning**; the list shows **QB Tax Warning**, and the Sync Log has "QuickBooks Sales Tax Mismatch" with both amounts. Check the invoice in QuickBooks. |

Bills and vendor credits carry no line tax codes in the US.

### Example

1. Create a Sales Invoice for **Sunrise Landscaping**: HOSE-01, Qty 1, Rate 100, **Sales Taxes and Charges Template** `8.25% - UTC`.
2. Submit.

**Expected result:** ERPNext total $108.25 (tax $8.25). QuickBooks invoice total $108.25, tax $8.25. Status **Synced**.

## 3. QuickBooks → ERPNext

1. A pulled invoice gets **one tax row per QuickBooks tax rate** (for example state, county and city or district).
2. Each rate posts to its own ERPNext tax account, created if missing under **Parent Group for Pulled Tax Accounts** (else *Duties and Taxes*), named with the state, for example `CA - …`.
3. The ERPNext **Grand Total** equals the QuickBooks total.

## 4. Limits

- Non-tax charges in ERPNext's taxes table (freight, handling) are not sent to QuickBooks.
- In the **UK** region, each line carries a VAT code instead, chosen from the VAT rate. **Default QB Tax Code ID** (12, No VAT) is used when no rate matches.

## Related topics

- [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md)
- [Invoices, credit memos and sales tax](invoices-credit-memos-and-sales-tax.md)
- [Settings reference](settings-reference.md)
- [Troubleshooting](troubleshooting.md)
