<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# Step 4 manual tests: bank, cash and card movements

Run these on `site1.local` with the QuickBooks sandbox connected. Each step takes 2–5 minutes.

**Before you start**
- In Quickbooks Setting, keep **Auto Push Sales Invoice**, **Auto Push Purchase Invoice** and **Auto Push Payment Entry on Submit** ticked, and **Auto Pull** on. After each change in QBO, click **Pull from QuickBooks** (or wait for the 5-minute pull).
- Pick a suffix `{X}` (for example the time, `1530`). Create customer `Step4 Customer {X}` and supplier `Step4 Supplier {X}`. Use any non-stock item.
- "QBO" below means the QuickBooks sandbox. ERPNext documents pulled from QBO show the QuickBooks ID and **QuickBooks Entity** in their QuickBooks section.
- Run `bench --site site1.local execute quickbooks_connector.reconcile.run` before step 1 and write down the **Accounts** table.

| # | Do | Expected in ERPNext | Expected in QBO |
|---|---|---|---|
| 1 | In **QBO**: **+ New > Bank deposit** to Checking. Select two received payments from Undeposited Funds, add one line "Opening Balance Equity" $50, and **Cash back** $20 to Savings. Save. Pull. | A submitted **Journal Entry** (Bank Entry), QuickBooks Entity **Deposit**: Dr Checking (deposit total), Dr Savings 20, Cr `Cash - UTC` (the two payments), Cr Opening Balance Equity 50. | – |
| 2 | In **QBO**: change only the memo of that deposit. Pull. Then change the $50 line to $60. Pull. Then delete the deposit. Pull. | Memo: the **same** journal, new remark. Amount: the journal is cancelled and amended ("-1"), with a comment. Delete: the "-1" journal is **cancelled**. | – |
| 3 | In **QBO**: **Bank deposit** to **EUR Petty Cash**, exchange rate 1.10, one line Opening Balance Equity €20. Pull. Delete it. Pull. | Journal: EUR Petty Cash €20 (rate 1.1, $22), Cr Opening Balance Equity $22. Then cancelled. | – |
| 4 | Payment Entry, type **Internal Transfer**, from Checking to Savings, $25, Submit. | Status **Synced**; QuickBooks ID filled, Entity **Transfer**. No "Not supported yet" message. | A **Transfer** Checking → Savings $25, memo starting with the Payment Entry name. |
| 5 | **Cancel** that Payment Entry. Then **Amend** it to $26 and Submit. | Cancel: status **Deleted**. Amendment "-1": **Synced**, a new QuickBooks ID. | The $25 Transfer is deleted. A new Transfer $26. |
| 6 | Internal Transfer from Checking ($11) to **EUR Petty Cash** (€10, rate 1.10). Submit. | **Synced**. | A Transfer in **EUR**: amount €10, exchange rate 1.1. |
| 7 | In **QBO**: **+ New > Transfer** Checking → Savings $30. Pull. Change the memo, pull; change the amount to $31, pull; delete, pull. | A **Payment Entry, Internal Transfer** $30 (Entity Transfer). Memo: same document, new remark. Amount: cancelled and amended ("-1", $31). Delete: cancelled. | – |
| 8 | In **QBO**: **Transfer** Checking → EUR Petty Cash, €10 at 1.10. Pull. | A **Journal Entry** (two currencies): Dr EUR Petty Cash €10 ($11), Cr Checking $11. | – |
| 9 | In **QBO**: **+ New > Sales receipt** for `Step4 Customer {X}`: one item 2 × $50, tax rate California, 10 % discount, deposit to **Savings**. Pull. | A **paid** Sales Invoice (Entity SalesReceipt, **Is POS** ticked, outstanding $0): discount $10, tax $8, total **$98**, one payment row on `Savings - UTC` (mode "QuickBooks Savings" is made when no mode has that account). | – |
| 10 | In **QBO**: change only the memo of that receipt, pull. Change the quantity to 3, pull. Then **Void** the receipt, pull. | Memo: same invoice, new remarks. Quantity: cancelled and amended ("-1", **$147**). Void: the "-1" invoice is **cancelled**. | – |
| 11 | Sales Invoice with **Is POS** ticked (a payment row), Submit. | Status **Error**: "Not supported yet: paid (POS) Sales Invoice to QuickBooks SalesReceipt". | Nothing is created (no unpaid invoice). |
| 12 | In **QBO**: **+ New > Refund receipt** for `Step4 Customer {X}`: one item $30, refund from Checking. Pull. | A **credit note** (Sales Invoice return, −$30, Entity RefundReceipt) and a **Payment Entry, Pay** to the customer from Checking $30, allocated to the credit note. Credit note outstanding $0. | – |
| 13 | In **QBO**: change the refund to $35 and refund from **Savings**. Pull. Then delete it. Pull. | Edit: payment and credit note cancelled; both made again ("-1"): credit note −$35, payment $35 from Savings. Delete: both **cancelled** (no advance is left). | – |
| 14 | Credit note (Sales Invoice return) $40 for `Step4 Customer {X}`, Submit. On it, **Create > Payment** (Pay), paid from **Checking**, Submit. | Payment Entry **Synced**, Entity **Purchase**. | A **Check** from Checking $40, payee the customer, line Accounts Receivable. A $0 Payment links the Credit Memo and the Check. Credit Memo balance **$0**. |
| 15 | **Cancel** the Payment Entry from step 14. | Status **Deleted**. | The $0 Payment and the Check are deleted. Credit Memo balance **$40** again. |
| 16 | Debit note (Purchase Invoice return) $60 for `Step4 Supplier {X}`, Submit. On it, **Create > Payment** (Receive), paid to **Checking**, Submit. Then **Cancel** it. | Payment Entry **Synced**, Entity **Deposit**; after cancel **Deleted**. | A **Deposit** to Checking $60 with an A/P line for the vendor; a $0 Bill Payment links the Vendor Credit and the Deposit (balance $0). After cancel both are deleted; Vendor Credit balance $60. |
| 17 | In **QBO**: pay a credit card: **+ New > Pay down credit card**, Visa, from Checking, $50, memo "test". Pull. Change the amount to $55, pull. Delete it, pull. | A **Payment Entry, Internal Transfer** Checking → Visa $50 (Entity CreditCardPayment), remark with the memo. Then amended ("-1", $55). Then cancelled. | – |
| 18 | In **QBO**: **Taxes > Sales tax > Record payment** for a tax agency, from Checking. Pull. | A **Journal Entry**, remark "QuickBooks sales tax payment …": Dr the agency's payable account, Cr Checking. | – |
| 19 | Run `bench --site site1.local execute quickbooks_connector.reconcile.run`. | **Accounts**: Checking, Savings, EUR Petty Cash, Visa and Mastercard **✓**; Undeposited Funds differs only by the known payment 755 ($115). Net and open-document checks: only Travis Waldron. | – |

**Pass:** each row behaves as written. Write the IDs you saw next to each step. If a step fails, note the Sync Issue text shown in the QuickBooks section of the form.

**Clean up:** cancel the ERPNext documents you made and delete the QBO records you made, then pull and run step 19 again.
