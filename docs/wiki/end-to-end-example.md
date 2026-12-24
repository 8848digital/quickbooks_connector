# End-to-end example

The whole Sunrise Landscaping story on one page: one company's month, with what you see in ERPNext and in QuickBooks after each step. It is the same story as the demo practice guide (`docs/DEMO_PRACTICE_GUIDE.md` in the repository), which adds the exact clicks, a tick box per step and a reset script. Every amount below was checked on the sandbox on 18 Dec 2026.

## 1. Before you start

1. **Test Connection** works.
2. In Quickbooks Setting:
   - Tick **Auto Push Sales Invoice on Submit**, **Auto Push Purchase Invoice on Submit**, **Auto Push Payment Entry on Submit** and **Auto Push Journal Entry on Submit**.
   - Untick **Enable Auto Pull (every 5 minutes)**. After each QuickBooks step, press **Sync now** on the Sync Dashboard.
   - Tick **Retry Failed Syncs Automatically**.
3. In QuickBooks, turn off **Automatically apply credits** and **Automatically apply bill payments**: **⚙ Settings > Account and settings > Advanced > Automation**.
4. Open ERPNext and QuickBooks side by side.

:::tip
QuickBooks needs unique customer and vendor names. Add a run code to every name, for example `Sunrise Landscaping P1`. Use the code in memos too, so the reset script can find the run's records.
:::

## 2. The script

### Masters and sales

| # | Do | ERPNext | QuickBooks |
|---|---|---|---|
| 1 | **ERPNext.** Create:<br>- Customer **Sunrise Landscaping**: contact Maria Lopez; address 1 Broadway, Oakland CA 94607.<br>- Supplier **Greenleaf Nursery**.<br>- Item **HOSE-01** "Garden Hose 50 ft", no stock. | Saved | Nothing yet. Masters go with their first document. |
| 2 | **ERPNext.** Sales Invoice: HOSE-01, Qty 2, Rate 50, no tax. Submit. | $100.00, Synced | Customer (address, email, phone), item (Service) and the invoice, $100.00 |
| 3 | **QuickBooks.** Rename the customer **Sunrise Landscaping Inc**, street 2 Broadway, new phone. Save. **ERPNext:** Sync now. | Customer Name, address and contact mobile updated. The customer ID stays. | – |
| 4 | **Both.** QuickBooks: change the customer's email. ERPNext: change the contact's email. Sync now. | Sync Issue *Conflict*: the ERPNext version was kept | The email from ERPNext |
| 5 | **ERPNext.** Sales Invoice: HOSE-01, Qty 4, Rate 50.<br>- Template `QBO - CA-Contra Costa-Alameda-Oakland - UTC`.<br>- Tax row Actual, Freight and Forwarding Charges, 15.<br>- Additional Discount 20 on Net Total.<br>Submit. | Net 180.00, taxes 34.35 (19.35 + 15.00), **$214.35** | **$214.35**:<br>- item 200.00;<br>- "ERPNext charge - Freight and Forwarding Charges" 15.00;<br>- discount 20.00;<br>- tax 19.35. |
| 6 | **ERPNext.** From that invoice, **Create > Payment**: $100, Cheque, Checking, reference `SL-1`. Submit. | Outstanding **$114.35** | Payment $100 applied; balance **$114.35** |
| 7 | **ERPNext.** Payment Entry Receive $50 into `Cash - UTC`, no invoice. Then a Sales Invoice: Qty 1 × 50, **Get Advances Received**, allocate 50. Submit. | Advance used; invoice **Paid** | Payment in Undeposited Funds, now applying the invoice; balance $0 |
| 8 | **ERPNext.** On the step 2 invoice, **Create > Return / Credit Note**, −50, **Update Outstanding for Self** unticked. | Invoice outstanding **$50** | Credit memo applied; balance $50 |
| 9 | **ERPNext.**<br>- Another credit note −50, with **Update Outstanding for Self** ticked.<br>- Then **Payment Reconciliation**: allocate the credit note to the invoice. | Journal Entry (Credit Note), Synced; both 0 | Credit memo linked by a $0 payment; both 0 |
| 10 | **ERPNext.** Step 6 payment:<br>- **Actions > UnReconcile**;<br>- then **Cancel**;<br>- then **Amend** with 100 on the step 5 invoice. | UnReconcile: outstanding $214.35. Cancel: *Voided*. Amend: outstanding $114.35. | UnReconcile: unapplied. Cancel: $0. Amend: the same payment, $100 applied again. |
| 11 | **ERPNext.** Sales Invoice with **Include Payment (POS)**, Cash 50. | Paid | **Sales Receipt** $50 in Undeposited Funds |

### Purchases

| # | Do | ERPNext | QuickBooks |
|---|---|---|---|
| 12 | **ERPNext.** Purchase Invoice: HOSE-01, 4 × 25, **Write Off Amount** 5. Then **Create > Payment** 95, Cheque, from Checking. | Outstanding 95, then Paid | Bill: 100 item line, −5 Write Off line, balance 95. Then a Bill Payment, type Check. |
| 13 | **ERPNext.** Purchase Invoice 2 × 25, paid with Mode of Payment Credit Card from `Visa - UTC`. | Paid | Bill Payment, type Credit Card, from Visa |
| 14 | **ERPNext.** Supplier advance: Pay 30 from Checking. Then a Purchase Invoice 2 × 25 with **Get Advances Paid** (30). Pay the rest, 20, from `Cash - UTC`. | Outstanding 20, then Paid | Journal (A/P 30 / Checking 30), Bill 50 and a $0 Bill Payment. The cash payment: a journal on Undeposited Funds and a $0 Bill Payment. |
| 15 | **ERPNext.** Purchase Invoice with **Is Paid**, Checking, 40. | Paid | An **Expense** (Check) from Checking, not a bill |

### From QuickBooks, journals, bank and currency

| # | Do | ERPNext | QuickBooks |
|---|---|---|---|
| 16 | **QuickBooks.** Customer **Lakeside Gardens** (Oakland address). Invoice HOSE-01, 2 × 100, taxable. Sync now. | Sales Invoice **$221.50** with four tax rows: California State 12.50, Alameda County District 6.00, Contra Costa County 2.00, Oakland City District 1.00 | $200 + $21.50 tax |
| 17 | **QuickBooks.** New bank account **Bank of Oakland**. Receive payment $100 into it. Sync now. | Account `Bank of Oakland - UTC` created; payment 100; outstanding **$121.50** | – |
| 18 | **QuickBooks.** Change the invoice's Qty to 3. Sync now. Then **More > Void**. Sync now. | Edit: amended `-1`, 332.25, payment moved. Void: cancelled, *Voided*, and the $100 becomes an unallocated advance. | Edit: $332.25, balance $232.25. Void: $0; the payment is unapplied. |
| 19 | **QuickBooks.** Vendor **Shell Station**:<br>- Expense Visa / Fuel $70;<br>- Credit card credit $25.<br>Sync now. Then delete the expense. Sync now. | A paid Purchase Invoice 70 (Credit Card) and a return −25. After the delete, the invoice is cancelled with a comment. | – |
| 20 | **ERPNext.** Journal Entry Rent or Lease 300 / Checking. Then a **Multi Currency** journal: EUR Petty Cash €100 at 1.10 / Checking 110. | Synced | Journal 300 / 300. Journal in EUR at rate 1.1. |
| 21 | **QuickBooks.** Journal entry Office Expenses 45 / Checking. Edit it to 55. Delete it. Sync now after each. | Created; then amended `-1` (55); then cancelled, each with a comment | – |
| 22 | **QuickBooks.** Bank deposit of the step 7 payment and the step 11 receipt ($100) to Checking. Sync now. | Journal Entry: Checking 100 / Cash 100 | – |
| 23 | **Both.** ERPNext: Internal Transfer Checking → Savings 200. QuickBooks: Transfer Savings → Checking 75, then Pay down credit card (Visa) 100. Sync now. | Payment Entries: Internal Transfer 75, and Checking → Visa 100 | Transfer 200 |
| 24 | **ERPNext.** Credit note −50 on the step 7 invoice. Then a refund Payment from Checking. | Credit note settled | Credit memo; a Check of $50 and a $0 payment linking them |
| 25 | **QuickBooks.** Customer **Berlin Gartenbau**, EUR:<br>- Invoice €200 at 1.10;<br>- Payment €120 at 1.12.<br>Sync now. | Invoice €200 = $220 on **Debtors EUR - UTC**. Payment €120 = **$134.40**. Outstanding **€80**. Exchange gain **$2.40**. | Balance €80 |

### Failures and the check

| # | Do | ERPNext | QuickBooks |
|---|---|---|---|
| 26 | **ERPNext.** Customer named **Shell Station** (the vendor's name). Submit an invoice for it. Rename it `Shell Station Customer`. **Retry** the issue. | Error. Sync Issue *Validation*: "Cannot create Customer 'Shell Station' in QuickBooks: the name is already used by another QuickBooks customer, vendor or employee…". After Retry: "Synced: issue resolved". | The customer and the invoice |
| 27 | **Both.** Invoice 1 × 30 from ERPNext; void it in QuickBooks; Sync now. Then **QuickBooks > Push to QuickBooks**. | The pull keeps and flags it: *Voided in QuickBooks*, with a Sync Issue. Push: issue Resolved. | Old invoice voided. Push: a new invoice. |
| 28 | **Terminal.** `bench --site <your site> execute quickbooks_connector.reports.reconcile.run` | Every line ✓ | – |

## 3. Balances at the end

| Party | Currency | QuickBooks | ERPNext |
|---|---|---|---|
| Sunrise Landscaping | USD | 144.35 (114.35 + 30.00) | 144.35 |
| Lakeside Gardens | USD | −100.00 (unapplied payment) | −100.00 |
| Shell Station Customer | USD | 50.00 | 50.00 |
| Berlin Gartenbau | EUR | 80.00 | 80.00 |
| Greenleaf Nursery (vendor) | USD | 0.00 | 0.00 |

The figures are net balances: open invoices minus unapplied payments and credits.

## Related topics

- [Overview](overview.md)
- [Payment Entry](payment-entry.md)
- [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md)
- [Balance check](balance-check.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
