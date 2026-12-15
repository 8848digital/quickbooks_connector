# Day 2 manual tests: reconciliation and Journal Entries

Run these on `site1.local` with the QuickBooks sandbox connected. Each step takes 2–5 minutes.

**Before you start**
- In Quickbooks Setting, tick **Auto Push Sales Invoice**, **Auto Push Purchase Invoice** and **Auto Push Payment Entry on Submit**. Leave **Auto Push Journal Entry on Submit** unticked: step 1 uses the button.
- Pick a suffix `{X}` (for example the time, `1530`). Create customer `Day2 Customer {X}` and supplier `Day2 Supplier {X}`. Use any non-stock item.
- "QBO" below means the QuickBooks sandbox. Open each record from its ID in the QuickBooks section of the ERPNext form.

| # | Do | Expected in ERPNext | Expected in QBO |
|---|---|---|---|
| 1 | Sales Invoice $100 for `Day2 Customer {X}`, Submit. New **Journal Entry**, type **Write Off Entry**: debit `Write Off - UTC` $30; credit `Debtors - UTC`, party the customer, **Reference** = the invoice. Submit, then **QuickBooks > Push to QuickBooks**. | Invoice outstanding $70. Journal status **Synced**, QuickBooks ID filled. | A journal (Dr Write Off 30 / Cr A/R 30, name = the customer). A $0 Payment links the invoice and the journal. Invoice balance **$70**. |
| 2 | **Cancel** the Journal Entry from step 1. | Journal status **Deleted**. Invoice outstanding $100. | The $0 Payment is deleted first, then the journal. Invoice balance **$100**. |
| 3 | **Amend** the cancelled journal: change both amounts to $40, Submit (no button needed). | Journal "-1" **Synced**. Invoice outstanding $60. | A journal for $40 and its $0 link. Invoice balance **$60**. |
| 4 | Purchase Invoice $80 for `Day2 Supplier {X}`, Submit. Journal Entry: debit `Creditors - UTC` $20, party the supplier, **Reference** = the bill; credit `Advertising - UTC` $20. Submit, then **Push to QuickBooks**. | Bill outstanding $60. Journal **Synced**. | A journal (Dr A/P 20, vendor). A **$0 Bill Payment** links the bill and the journal. Bill balance **$60**. |
| 5 | Sales Invoice $90, Submit. On it, **Create > Return / Credit Note** for $25, **keep "Update Outstanding for Self" ticked**, Submit. | Invoice outstanding $90; credit note open −$25. | Credit Memo $25, **unapplied**. Invoice balance $90. |
| 6 | **Payment Reconciliation**: company, party `Day2 Customer {X}`, account `Debtors - UTC`, **Get Unreconciled Entries**. Select the credit note from step 5 and its invoice, **Allocate**, **Reconcile**. | ERPNext makes a Credit Note journal; its status becomes **Synced** within a minute. Invoice outstanding $65. | A $0 Payment links the invoice ($25) and the Credit Memo ($25). Invoice balance **$65**, credit $0. |
| 7 | Sales Invoice $60, Submit. Return for $20 with **"Update Outstanding for Self" unticked**, Submit. | Invoice outstanding $40. | Credit Memo $20 **applied** to the invoice. Invoice balance **$40**. |
| 8 | Payment Entry, Receive $40 from the customer, allocated to the invoice from step 7, Submit. Then **Unreconcile Payment**: voucher = this Payment Entry, keep the invoice row, Submit. | Payment Entry unallocated $40, invoice outstanding $40 again. Payment Entry status **Synced** after a few seconds. | The same Payment: $40, **unapplied $40**, no invoice line. Invoice balance $40. |
| 9 | Journal Entry: debit `Debtors - UTC` $45, party the customer (no reference); credit `Sales - UTC` $45. Submit. Then Payment Entry, Receive $45, **Payment References**: Journal Entry = that journal, $45. Submit. | Payment Entry **Synced**. No "Not supported yet" message. | The journal is created first. The Payment applies it: line **JournalEntry $45**. |
| 10 | Customer advance: Payment Entry, Receive $50, no reference, Submit. Then Sales Invoice $30 with **Get Advances Received** (allocate $30), Submit. | Advance unallocated $20. | The advance Payment applies the invoice $30, **unapplied $20**. |
| 11 | Sales Invoice $40, Submit. **Payment Reconciliation**: allocate the remaining $20 of the advance from step 10 to it, **Reconcile**. | Invoice outstanding $20. Advance fully allocated. | The same Payment: Invoice (step 10) $30 + this invoice $20, unapplied $0. Invoice balance **$20**. |
| 12 | Supplier advance: Payment Entry, Pay $25 to the supplier, no reference, Submit. Then Purchase Invoice $60 with **Get Advances Paid** (allocate $25), Submit. | Advance status **Synced** (not Pending). Bill outstanding $35. | Advance journal (Dr A/P 25). A $0 Bill Payment links the bill and the journal. Bill balance **$35**. |
| 13 | In **QBO**: open the Payment from step 8 (unapplied $40), tick the invoice from step 7 for $40, **Save**. In ERPNext click **Pull from QuickBooks**. | The **same** Payment Entry (no "-1") is allocated $40 to the invoice. Invoice outstanding $0. | – |
| 14 | In **QBO**: **+ New > Journal entry**: debit Advertising $12.50; credit Accounts Receivable $12.50, name = the customer. Save. In ERPNext, **Pull from QuickBooks**. | A new submitted Journal Entry (Dr Advertising 12.50 / Cr Debtors 12.50, party the customer). Its **QuickBooks Entity** is JournalEntry. | – |
| 15 | In **QBO**: edit that journal, change both amounts to $20, Save. Pull. | The journal is cancelled and amended ("-1", $20), with a comment. | – |
| 16 | In **QBO**: change only the memo of the journal, Save. Pull. | Nothing new. The pull result says "edited in QuickBooks (not financial)". | – |
| 17 | In **QBO**: delete the journal. Pull. | The "-1" journal is **cancelled**, with a comment. | – |
| 18 | Run `bench --site site1.local execute quickbooks_connector.reconcile.run`. | Summary: **0 mismatch** for Net Customers, Net Vendors, Customers and Vendors (except the known items in SPRINT_RESULTS). | – |

**Pass:** each row behaves as written. Write the IDs you saw next to each step. If a step fails, note the Sync Issue text shown in the QuickBooks section of the form.
