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
2. The invoice's tax code: when its **Sales Taxes and Charges Template** came from QuickBooks (`QBO - <tax code>`, see section 4), that tax code; else the **US Sales Tax Code ID**. Example: template `QBO - CA-Contra Costa-Alameda-Oakland - UTC` sends tax code *CA-Contra Costa-Alameda-Oakland* (6.25 + 1 + 3 + 0.5 %), not the setting's code.
3. ERPNext's total tax is sent for the whole invoice:
   - **AST on:** ERPNext's amount overrides the one QuickBooks would calculate.
   - **AST off:** QuickBooks calculates the tax with the tax code.
4. After the push, the connector compares the tax in QuickBooks with ERPNext's.

Because the template's own tax code is sent, an edit in QuickBooks (for example Qty 4 → 5) calculates the tax again with the template's rates, and the pull gets one tax line per rate back.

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

## 4. Tax masters from QuickBooks

**Go to:** Quickbooks Setting > **Sync > Sync Tax Masters**

The button reads QuickBooks' tax agencies, tax rates and tax codes in the background, then shows what it did. The same pull also runs with **Enable Auto Pull**, at most once an hour. It goes one way, QuickBooks → ERPNext, and never deletes anything.

| QuickBooks | ERPNext |
|---|---|
| Tax rate (for example *California State*, 6.25%) | A **Tax** account under **Parent Group for Pulled Tax Accounts** (else *Duties and Taxes*), with the rate as its default. |
| Tax code (for example *CA-Contra Costa-Alameda-Oakland*) | A **Sales Taxes and Charges Template** `QBO - <tax code>` with one row per rate, *On Net Total*. A tax code with purchase rates (UK VAT) also gets a **Purchase Taxes and Charges Template**. |
| Tax agency | Named in each row's description, for example "California State (California Department of Tax and Fee Administration)". |

1. A rate uses the tax account the invoice pull already made: the account with the rate's name, else the one with a state in front (`AZ - Tucson City`). Only a rate with no account gets a new one. The link is kept in the [Entity Map](sync-dashboard-and-sync-issues.md) (QBO Entity *TaxRate*).
2. A pulled invoice in another state then uses the same account. The pull no longer makes `NV - Tucson City` next to `AZ - Tucson City`. A state account that already exists is still used.
3. A changed rate updates the account's default rate and the template rows. An inactive tax code disables its template.
4. Not pulled: zero rates (*NO TAX SALES*) and tax codes with no rates (*TAX*, *NON*, *CustomSalesTax* on AST companies). They are listed as **Skipped**.
5. A renamed tax code gets a new template; the old one stays. Accounts and templates are never renamed.

Works the same with Automated Sales Tax on or off: the connector reads the lists and never calculates tax.

## 5. Tax on invoices pulled from QuickBooks

| QuickBooks invoice | ERPNext taxes table |
|---|---|
| Its tax code has a template `QBO - <tax code>`, and each tax line's rate is a row of it | That template; each QuickBooks tax line on its rate's account, in the template's order, with the QuickBooks amount |
| Amendment of an invoice made with a template, when QuickBooks shows the **US Sales Tax Code ID** (invoices pushed before 0.9.4) | The invoice's template stays. QuickBooks' tax total is put on its rows: by rate line when they match, else split by the rows' rates. Example: 18.49 over 6.25 / 1 / 3 / 0.5 % → 10.75, 1.72, 5.16, 0.86 |
| Amendment, nothing financial about the tax, charges or discount changed | The cancelled invoice's template, rows and discount, unchanged |
| Any other case | One *Actual* row per QuickBooks tax line, on the account of its rate |

The amounts always add up to the QuickBooks tax, so ERPNext's total equals QuickBooks'.

## 6. Limits

- Non-tax charges in ERPNext's taxes table (freight, handling) are sent as lines on an *ERPNext charge - <account>* item, not as tax. See [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md).
- In the **UK** region, each line carries a VAT code instead, chosen from the VAT rate. **Default QB Tax Code ID** (12, No VAT) is used when no rate matches.

## Related topics

- [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md)
- [Invoices, credit memos and sales tax](invoices-credit-memos-and-sales-tax.md)
- [Settings reference](settings-reference.md)
- [Troubleshooting](troubleshooting.md)
