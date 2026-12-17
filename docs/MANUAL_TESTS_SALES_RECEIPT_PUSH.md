<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: paid (POS) Sales Invoice → QuickBooks sales receipt (0.4.7)

Site `site1.local`, company **US Test Co** (USD), QuickBooks sandbox connected, **Auto Sync Sales Invoice** ticked. Run these tests only after 0.4.7 is deployed (**Help > About**).

How to make a paid Sales Invoice: on a new **Sales Invoice**, tick **Include Payment (POS)** (field *Is POS*). The **Payments** table appears. Add a row with a **Mode of Payment**. The account comes from the mode (`Cash` → `Cash - UTC`, `Cheque` → `Checking - UTC`). Set **Amount** to the grand total.

## 1. Main example: submit, pull, cancel, amend

1. New Sales Invoice: customer `Test cus 1`, item `Consulting`, qty 1, rate **75**, no taxes. Tick **Include Payment (POS)**. Payments: `Cash`, amount **75**. **Save**, **Submit**.
2. Wait 1 minute, reload.

| Where | Expected |
|---|---|
| Sales Invoice | **QuickBooks Sync Status** *Synced*, **QuickBooks Entity** *SalesReceipt*, **QuickBooks ID** (for example 1150); status *Paid* |
| QBO > Sales > All sales | **Sales Receipt** 1150 for `Test cus 1`, $75, **Deposit to** *Undeposited Funds*, payment method *Cash*, same number as the Sales Invoice |
| QBO customer `Test cus 1` | open balance unchanged (the receipt is paid) |

3. **Pull** (or wait 5 minutes).
   **Expected:** the Sales Invoice is unchanged (no amendment, no comment "edited in QuickBooks").
4. **Cancel** the Sales Invoice.
   **Expected:** in QBO, Sales Receipt 1150 is **voided** ($0, "Voided" in the memo). The Sales Invoice shows **QuickBooks Sync Status** *Voided*.
5. **Amend**, change the rate to **80**, Payments amount **80**, **Submit**.
   **Expected:** a **new** Sales Receipt (for example 1151) for $80. The voided 1150 stays.

## 2. Deposited to a bank account

1. As test 1, rate **40**, Payments: `Cheque`, amount **40**, reference no. `MT-POS-2`.
   **Expected:** Sales Receipt with **Deposit to** *Checking*.

## 3. With sales tax

1. As test 1, rate **100**, add the sales tax template you use for invoices (for example *California*).
   **Expected:** the Sales Receipt has the same tax as an invoice with that template would have. When QuickBooks calculates another amount, the Sales Invoice shows *Synced with Warning* and the two amounts (the same rule as for invoices).

## 4. Foreign currency

1. Customer in EUR (for example `AUD EURC 151809`), item `Consulting` €50, Payments: a mode whose account is `EUR Petty Cash - UTC`, amount 50.
   **Expected:** Sales Receipt in **EUR**, with the exchange rate of the Sales Invoice, deposited to *EUR Petty Cash*.

## 5. Refused: sends nothing

| # | What | Expected |
|---|---|---|
| 5a | Payments: `Cash` 50 + `Cheque` 25 on a $75 invoice | *Error*; Sync Issue "Not supported yet: a POS invoice paid into more than one account (Cash - UTC, Checking - UTC) …". Nothing in QBO. |
| 5b | A return of the POS invoice from test 1 (**Create > Return / Credit Note** with Is POS) | *Error*; "Not supported yet: a paid (POS) return; QuickBooks needs a RefundReceipt …" |

Clean up: cancel the Sales Invoices of tests 1–5. The cancel voids their QBO Sales Receipts. Close the Sync Issues of test 5 with **Ignore**.

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
| 5a | | |
| 5b | | |
