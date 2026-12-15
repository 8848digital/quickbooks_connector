# End-to-end example

The whole Sunrise Landscaping story on one page: a test script anyone can follow, with what you should see in ERPNext and in QuickBooks after each step. It takes about 45 minutes.

## 1. Before you start

1. QuickBooks is connected and **Test Connection** works.
2. In Quickbooks Setting, tick **Auto Push Sales Invoice on Submit**, **Auto Push Purchase Invoice on Submit** and **Auto Push Payment Entry on Submit**.
3. Leave **Enable Auto Pull (every 5 minutes)** off: you press **Pull from QuickBooks** after each QuickBooks step.
4. Open ERPNext and QuickBooks side by side.

:::tip
QuickBooks needs unique customer and vendor names. For a second run, add a run code to every name, for example `Sunrise Landscaping P2`.
:::

## 2. The script

| # | Do | ERPNext | QuickBooks |
|---|---|---|---|
| 1 | **ERPNext.** Create Customer **Sunrise Landscaping** and Item **HOSE-01** "Garden Hose 50 ft" (no stock). Create a Sales Invoice: HOSE-01, Qty 1, Rate 100, template `8.25% - UTC`. Submit. | Total **$108.25**, Synced | Customer and item created. Invoice $108.25, tax $8.25, same number as ERPNext |
| 2 | **ERPNext.** From that invoice, **Create > Payment**: $60, Checking, Cheque, Cheque/Reference No `SL-1001`. Submit. Reload after a few seconds. | Payment Entry Synced; invoice outstanding **$48.25** | Payment $60 (`SL-1001`) applied; invoice balance **$48.25** |
| 3 | **ERPNext.** Payment Entry Receive $100 from Sunrise Landscaping into `Cash - UTC`, no references. Submit. | Synced, unallocated $100 | Payment $100 in **Undeposited Funds**, unapplied $100 |
| 4 | **ERPNext.** Sales Invoice HOSE-01, Qty 1, Rate 100, no tax. **Get Advances Received**, allocate 100. Submit. | Invoice **Paid** | The same Payment now applies this invoice; unapplied $0, balance $0 |
| 5 | **ERPNext.** Sales Invoice HOSE-01, Qty 1, Rate 60, no tax. Submit. Then **Create > Return / Credit Note** for −$20, **untick Update Outstanding for Self**, Submit. | Credit note Synced; invoice outstanding **$40** | Credit Memo $20 **applied** to the invoice; balance **$40** |
| 6 | **QuickBooks.** **+ New > Invoice** for Sunrise Landscaping: HOSE-01, Qty 2, Rate 100. QuickBooks adds Oakland tax. Save. **ERPNext:** Pull. | *Created*: submitted Sales Invoice, one tax row per QuickBooks rate, **Grand Total = QuickBooks total** | Invoice, subtotal $200 plus tax |
| 7 | **QuickBooks.** **+ New > Receive payment**: Sunrise Landscaping, $100 on that invoice. Save. **ERPNext:** Pull. | *Created*: Payment Entry $100; invoice **Partly Paid** | Invoice balance = total − 100 |
| 8 | **QuickBooks.** Open that invoice, change Qty 2 → 3. Save. **ERPNext:** Pull. | *Updated*: invoice cancelled, amendment "-1" submitted; payment "-1" points at "-1" | Same invoice, new total; balance = new total − 100 |
| 9 | **QuickBooks.** Open the invoice, **More > Void**. **ERPNext:** Pull. | Invoice "-1" **cancelled** (Voided); the payment becomes an **unallocated advance** of $100 | Invoice voided ($0); payment unapplied |
| 10 | **QuickBooks.** New customer **Berlin Gartenbau**, currency **EUR**. Invoice Qty 2 × €100 = €200 at rate **1.10**, no tax. **Receive payment** €120 at rate **1.12**. **ERPNext:** Pull. | Invoice **€200 = $220** on **Debtors EUR - UTC**; Payment Entry €120 = **$134.40**; outstanding **€80**; exchange gain **$2.40** booked | Invoice balance €80 |
| 11 | **ERPNext.** Supplier **Greenleaf Nursery**. Purchase Invoice HOSE-01, Qty 2, Rate 25, Supplier Invoice No `GL-1`. Submit. | Total $50, Synced | Vendor created; Bill $50 with item line HOSE-01 |
| 12 | **ERPNext.** From the bill, **Create > Payment**: Account Paid From `Checking - UTC`, Cheque, Cheque/Reference No `GL-PAY-1`. Submit. | Synced, Bill Payment ID filled; bill **Paid** | Bill Payment, type **Check**, number `GL-PAY-1`; bill balance $0 |
| 13 | **ERPNext.** **Cancel** that Payment Entry. | Status **Deleted**; a comment records the Bill Payment that was deleted | Bill Payment **deleted**; bill balance back to $50 |
| 14 | **ERPNext.** **Amend** the Payment Entry and submit. | New Bill Payment ID; bill **Paid** | A **new** Bill Payment; bill balance $0 |
| 15 | **QuickBooks.** **+ New > Expense**: payee Greenleaf Nursery, account **Visa**, category *Supplies*, $70. Then **+ New > Credit card credit**: Greenleaf Nursery, Visa, *Supplies*, $25. **ERPNext:** Pull. | A **paid** Purchase Invoice $70 (Credit Card) and a paid **Purchase Invoice return** −$25 | Expense $70; card credit $25 |
| 16 | **ERPNext.** New Customer named **Greenleaf Nursery** (the same name as the vendor). Sales Invoice HOSE-01, Qty 1, Rate 100, no tax. Submit. | Sync Error; a Sync Issue "Duplicate Name Exists" on the Sync Dashboard | Nothing created |
| 17 | **ERPNext.** Change the customer's **Customer Name** to `Greenleaf Nursery Customer`, Save. Open the Sync Issue, click **Retry**. | Issue **Resolved**; invoice Synced | Customer `Greenleaf Nursery Customer` and the invoice $100 |
| 18 | **Terminal.** `bench --site <your site> execute quickbooks_connector.reconcile.run` | Every line ✓, summary **0 mismatch** | – |

## 3. Balances at the end

| Party | Currency | QuickBooks | ERPNext |
|---|---|---|---|
| Sunrise Landscaping | USD | 88.25 (48.25 + 40.00) | 88.25 |
| Berlin Gartenbau | EUR | 80.00 | 80.00 |
| Greenleaf Nursery Customer | USD | 100.00 | 100.00 |
| Greenleaf Nursery (vendor) | USD | 0.00 | 0.00 |

Sunrise Landscaping also has the $100 advance from step 9: unapplied in QuickBooks, unallocated in ERPNext. The balance check compares invoice balances, so it isn't counted there.

## Related topics

- [Overview](overview.md)
- [Payment Entry](payment-entry.md)
- [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md)
- [Balance check](balance-check.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
