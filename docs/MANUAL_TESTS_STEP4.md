<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# Step 4 manual tests: bank, cash and card movements

This guide tests every Step 4 change with one worked example for each.
Run it on `site1.local` with the QuickBooks sandbox connected. The full
run takes about 90 minutes. Each test can also run alone after section 0.

"QBO" means the QuickBooks sandbox. "Pull" means: open **Quickbooks
Setting** and click **Pull from QuickBooks** (or wait for the 5-minute
auto pull). In ERPNext, the **QuickBooks** section of a pulled or pushed
document shows the **QuickBooks ID** and **QuickBooks Entity**.

## What is tested

| # | Feature | Direction |
|---|---|---|
| 1 | Bank deposit → Journal Entry (edit, delete, EUR) | QBO → ERPNext |
| 2 | Internal Transfer → Transfer (cancel, amend, EUR) | ERPNext → QBO |
| 3 | Transfer → Payment Entry or Journal Entry | QBO → ERPNext |
| 4 | Sales receipt → paid Sales Invoice (edit, void) | QBO → ERPNext |
| 5 | Paid (POS) Sales Invoice is refused clearly | ERPNext → QBO |
| 6 | Refund receipt → credit note + refund payment | QBO → ERPNext |
| 7 | Refund to a customer → Check + $0 Payment | ERPNext → QBO |
| 8 | Refund from a supplier → Deposit + $0 Bill Payment | ERPNext → QBO |
| 9 | Credit card payment → Internal Transfer | QBO → ERPNext |
| 10 | Sales tax payment → Journal Entry | QBO → ERPNext |
| 11 | Push registry expires after 24 h and survives a Redis restart | internal |
| 12 | Account check (reconcile) | both |

## 0. Prepare (once)

1. In **Quickbooks Setting**, make sure these are ticked: **Auto Push Sales
   Invoice**, **Auto Push Purchase Invoice**, **Auto Push Payment Entry on
   Submit**, **Enable Auto Pull**, **Auto Create Masters**. Do not change
   other settings.
2. Pick a suffix, for example the time: `X = 1530`.
3. In ERPNext, create customer **Step4 Customer 1530** and supplier
   **Step4 Supplier 1530**. Both push to QBO; check that each gets a
   QuickBooks ID.
4. Use the item **Pest Control** (non-stock) in every invoice.
5. Run the account check and keep the output:

   ```
   bench --site site1.local execute quickbooks_connector.reconcile.run
   ```

   Write down the **Accounts** table (Checking, Savings, Undeposited Funds,
   EUR Petty Cash, Visa, Mastercard).

Account names used below:

| QBO account | ERPNext account |
|---|---|
| Checking | `Checking - UTC` |
| Savings | `Savings - UTC` |
| Undeposited Funds | `Cash - UTC` |
| EUR Petty Cash | `EUR Petty Cash - UTC` (EUR) |
| Visa | `Visa - UTC` |
| Opening Balance Equity | `Opening Balance Equity - UTC` |

---

## 1. Bank deposit → Journal Entry

**Example:** two customer payments of $100 and $150 plus $50 of other
funds go into Checking, and $20 cash back goes to Savings.

1. In **QBO**, create an **Invoice** for Step4 Customer 1530: Pest Control,
   1 × $250. Save.
2. In **QBO**, **+ New > Receive payment** twice for that invoice: $100,
   then $150. **Deposit to: Undeposited Funds** both times.
3. Pull. ERPNext now has the invoice and two Payment Entries on
   `Cash - UTC`.
4. In **QBO**, **+ New > Bank deposit**:
   - Account: **Checking**.
   - Tick the two payments ($100 and $150).
   - Add a line: Account **Opening Balance Equity**, amount **$50**.
   - **Cash back goes to: Savings**, amount **$20**.
   - Memo: `Step4 deposit 1530`. Save. The total shows **$280**.
5. Pull.

**Expected in ERPNext:** one submitted **Journal Entry** (Bank Entry),
QuickBooks Entity **Deposit**, remark `Step4 deposit 1530`:

| Account | Debit | Credit |
|---|---|---|
| Checking - UTC | 280.00 | |
| Savings - UTC | 20.00 | |
| Cash - UTC | | 250.00 |
| Opening Balance Equity - UTC | | 50.00 |

### 1a. Edit and delete the deposit

1. In **QBO**, change only the memo to `Step4 deposit 1530 v2`. Save. Pull.
   - **Expected:** the **same** Journal Entry; the remark changes. No new
     document.
2. In **QBO**, change the $50 line to **$60**. Save. Pull.
   - **Expected:** the first Journal Entry is cancelled. A new one,
     `<name>-1`, has Checking 290.00 and Opening Balance Equity 60.00.
     A comment on it says why it was amended.
3. In **QBO**, delete the deposit. Pull.
   - **Expected:** the `-1` Journal Entry is **cancelled**.

### 1b. Deposit in EUR

1. In **QBO**, **Bank deposit** to **EUR Petty Cash**, exchange rate
   **1.10**, one line Opening Balance Equity **€20**. Save. Pull.
   - **Expected:** a Journal Entry: Dr EUR Petty Cash - UTC €20.00
     (rate 1.1 = $22.00), Cr Opening Balance Equity - UTC $22.00.
2. In **QBO**, delete it. Pull.
   - **Expected:** the Journal Entry is cancelled.

---

## 2. Internal Transfer (ERPNext) → QBO Transfer

**Example:** move $25 from Checking to Savings.

1. In ERPNext, **New Payment Entry**:
   - Payment Type: **Internal Transfer**.
   - Account Paid From: `Checking - UTC`. Account Paid To: `Savings - UTC`.
   - Paid Amount: **25**. Submit.
2. **Expected in ERPNext:** QuickBooks status **Synced**, QuickBooks Entity
   **Transfer**, a QuickBooks ID. No "Not supported yet" message.
3. **Expected in QBO:** a **Transfer** Checking → Savings $25.00. Its memo
   starts with the Payment Entry name.

### 2a. Cancel and amend

1. **Cancel** the Payment Entry.
   - **Expected:** status **Deleted**. In QBO, the $25 Transfer is gone.
2. **Amend** it, change the amount to **26**, Submit.
   - **Expected:** `<name>-1` is **Synced** with a new QuickBooks ID. In
     QBO there is a new Transfer of $26.00.

### 2b. Transfer to a EUR account

1. New Payment Entry, **Internal Transfer**: from `Checking - UTC`
   **$11.00** to `EUR Petty Cash - UTC` **€10.00** (rate 1.10). Submit.
2. **Expected:** **Synced**. In QBO, a Transfer in **EUR**: amount €10.00,
   exchange rate 1.1.

> A transfer between two **different foreign** currencies (for example EUR
> to GBP) opens a Sync Issue that says to use a Journal Entry. The sandbox
> has only one foreign currency, so unit tests cover that case.

---

## 3. QBO Transfer → ERPNext

**Example A (same currency):** $30 from Checking to Savings.

1. In **QBO**, **+ New > Transfer**: Checking → Savings, **$30**, memo
   `Step4 transfer 1530`. Save. Pull.
   - **Expected:** a **Payment Entry**, Internal Transfer,
     Checking - UTC → Savings - UTC, $30.00, QuickBooks Entity
     **Transfer**, remark `Step4 transfer 1530`.
2. In QBO, change only the memo. Pull.
   - **Expected:** the same Payment Entry, new remark.
3. In QBO, change the amount to **$31**. Pull.
   - **Expected:** the Payment Entry is cancelled and amended (`-1`, $31.00).
4. In QBO, delete the transfer. Pull.
   - **Expected:** the `-1` Payment Entry is **cancelled**.

**Example B (two currencies):** €10 at rate 1.10 from Checking to
EUR Petty Cash.

1. In **QBO**, **Transfer** Checking → EUR Petty Cash, €10.00, rate 1.10.
   Save. Pull.
   - **Expected:** a **Journal Entry** (not a Payment Entry): Dr EUR Petty
     Cash - UTC €10.00 ($11.00), Cr Checking - UTC $11.00.
2. Delete it in QBO. Pull. **Expected:** the Journal Entry is cancelled.

---

## 4. Sales receipt → paid Sales Invoice

**Example:** 2 × Pest Control at $50, 10 % discount, California tax, paid
into Savings.

1. In **QBO**, **+ New > Sales receipt**:
   - Customer: Step4 Customer 1530.
   - Line: Pest Control, quantity **2**, rate **$50**.
   - Discount **10 %**, tax rate **California**.
   - **Deposit to: Savings**. Memo `Step4 SR 1530`. Save.
2. Pull.
3. **Expected in ERPNext:** a submitted **Sales Invoice**, QuickBooks Entity
   **SalesReceipt**:
   - **Is POS** ticked; **Outstanding Amount 0** (status **Paid**).
   - Discount $10.00, tax $8.00, **Grand Total $98.00**.
   - One payment row, account `Savings - UTC`, mode **QuickBooks Savings**
     (the pull makes this mode if no mode of payment has Savings as its
     default account).
   - GL: Dr Savings - UTC 98.00 (not Debtors).

### 4a. Edit and void

1. In QBO, change only the memo. Pull.
   - **Expected:** the same invoice, new remarks.
2. In QBO, change the quantity to **3**. Pull.
   - **Expected:** the invoice is cancelled and amended (`-1`), Grand Total
     **$147.00**, still paid.
3. In QBO, **More > Void** the receipt. Pull.
   - **Expected:** the `-1` invoice is **cancelled**.

---

## 5. Paid (POS) Sales Invoice from ERPNext is refused

**Example:** a $50 paid Sales Invoice.

1. New **Sales Invoice** for Step4 Customer 1530, Pest Control 1 × $50.
2. Tick **Is POS** (or "Include Payment"). In **Payments**, add a row: mode
   **Cheque**, amount **50**. Submit.
3. **Expected in ERPNext:** QuickBooks status **Error**. A Sync Issue says:
   "Not supported yet: paid (POS) Sales Invoice to QuickBooks
   SalesReceipt…".
4. **Expected in QBO:** nothing is created (no unpaid invoice).
5. Cancel the invoice and delete the Sync Issue after the test.

---

## 6. QBO refund receipt → credit note + refund payment

**Example:** a $30 refund to the customer from Checking.

1. In **QBO**, **+ New > Refund receipt**: Step4 Customer 1530, Pest
   Control 1 × **$30**, **Refund from: Checking**. Save. Pull.
2. **Expected in ERPNext:**
   - A **credit note** (Sales Invoice, Is Return), Grand Total **−$30.00**,
     QuickBooks Entity **RefundReceipt**, outstanding **0**.
   - A **Payment Entry**, type **Pay**, to Step4 Customer 1530, from
     `Checking - UTC`, $30.00, allocated to that credit note.
3. In QBO, change the amount to **$35** and **Refund from: Savings**. Pull.
   - **Expected:** the payment and credit note are cancelled. New ones
     (`-1`): credit note −$35.00, payment $35.00 from Savings - UTC.
4. In QBO, delete the refund receipt. Pull.
   - **Expected:** both `-1` documents are **cancelled**. The customer has
     no open advance left.

---

## 7. Refund to a customer (ERPNext) → QBO Check + $0 Payment

**Example:** a $40 credit note refunded from Checking.

1. New **Sales Invoice** for Step4 Customer 1530, tick **Is Return**, Pest
   Control quantity **−1** at $40. Submit.
   - **Expected:** it pushes to QBO as a **Credit Memo** of $40.00.
2. On the credit note, **Create > Payment**. Check: Payment Type **Pay**,
   Account Paid From `Checking - UTC`, amount 40, the credit note in the
   references table. Submit.
3. **Expected in ERPNext:** Payment Entry **Synced**, QuickBooks Entity
   **Purchase** (a QBO Check is a Purchase record).
4. **Expected in QBO:**
   - A **Check** from Checking, $40.00, payee Step4 Customer 1530, one line
     on **Accounts Receivable**.
   - A **$0 Payment** for the customer that links the Credit Memo and the
     Check.
   - The Credit Memo balance is **$0.00**.
5. Pull. **Expected:** no new Purchase Invoice or Payment Entry comes back
   from that Check (echo guard).
6. **Cancel** the Payment Entry.
   - **Expected:** status **Deleted**. In QBO, the $0 Payment and the Check
     are deleted; the Credit Memo balance is **$40.00** again.

---

## 8. Refund from a supplier (ERPNext) → QBO Deposit + $0 Bill Payment

**Example:** a $60 debit note refunded into Checking.

1. New **Purchase Invoice** for Step4 Supplier 1530, tick **Is Return**,
   Pest Control quantity **−1** at $60. Submit.
   - **Expected:** it pushes to QBO as a **Vendor Credit** of $60.00.
2. On the debit note, **Create > Payment**: Payment Type **Receive**,
   Account Paid To `Checking - UTC`, amount 60. Submit.
3. **Expected in ERPNext:** **Synced**, QuickBooks Entity **Deposit**.
4. **Expected in QBO:**
   - A **Deposit** to Checking, $60.00, one line on **Accounts Payable**
     with vendor Step4 Supplier 1530.
   - A **$0 Bill Payment** that links the Vendor Credit and the Deposit.
   - The Vendor Credit balance is **$0.00**.
5. Pull. **Expected:** no new Journal Entry comes back from that Deposit.
6. **Cancel** the Payment Entry.
   - **Expected:** **Deleted**. In QBO both records are deleted; the Vendor
     Credit balance is **$60.00** again.

---

## 9. Credit card payment → Internal Transfer

**Example:** pay $50 of the Visa card from Checking.

1. In **QBO**, **+ New > Pay down credit card**: card **Visa**, paid from
   **Checking**, **$50**, memo `Step4 card 1530`. Save. Pull.
2. **Expected in ERPNext:** a **Payment Entry**, Internal Transfer,
   Checking - UTC → Visa - UTC, $50.00, QuickBooks Entity
   **CreditCardPayment**, remark `Step4 card 1530`.
3. In QBO, change the amount to **$55**. Pull.
   - **Expected:** cancelled and amended (`-1`, $55.00).
4. In QBO, delete it. Pull.
   - **Expected:** the `-1` Payment Entry is **cancelled**.

---

## 10. Sales tax payment → Journal Entry

**Example:** pay $10 of sales tax from Checking.

1. In **QBO**, **Taxes > Sales tax**, choose an agency with tax due, then
   **Record payment**: bank account **Checking**, amount **$10**. Save.
2. Pull.
3. **Expected in ERPNext:** a submitted **Journal Entry**, remark starting
   "QuickBooks sales tax payment":

   | Account | Debit | Credit |
   |---|---|---|
   | the agency's tax payable account | 10.00 | |
   | Checking - UTC | | 10.00 |

4. Pull again. **Expected:** no second Journal Entry.

> A sales tax payment deleted in QBO is **not** detected by the pull
> (QuickBooks does not report it). Cancel the Journal Entry by hand.
> A tax payment cannot be created through the API, so delete this test
> payment in QBO and cancel the Journal Entry afterwards.

---

## 11. Push registry expiry and Redis restart

**Example:** check the key made by the transfer push in test 2.

1. Right after a push (for example test 2, step 1), run:

   ```
   redis-cli -p 13000 --scan --pattern '*qb_push_registry*'
   redis-cli -p 13000 ttl '<one key from the list>'
   ```

   **Expected:** the TTL is at most **86400** seconds (24 h) and goes down.
2. Restart the cache: `sudo supervisorctl restart frappe-bench-redis:frappe-bench-redis-cache`
   (check the name with `sudo supervisorctl status`).
3. Push another Internal Transfer ($5, Checking → Savings), then pull.
   **Expected:** **Synced**, and the pull does **not** create a duplicate
   Payment Entry (the Entity Map still finds it).

---

## 12. Account check

1. Run:

   ```
   bench --site site1.local execute quickbooks_connector.reconcile.run
   ```

2. **Expected:** in **Accounts**, Checking, Savings, EUR Petty Cash, Visa
   and Mastercard show **✓**. Undeposited Funds differs only by the known
   held payment ACC-PAY-2026-00113 ($115.00). Party and net checks differ
   only for Travis Waldron.

---

## Result sheet

| Test | Pass / Fail | ERPNext names | QBO IDs | Notes |
|---|---|---|---|---|
| 1 | | | | |
| 1a | | | | |
| 1b | | | | |
| 2 | | | | |
| 2a | | | | |
| 2b | | | | |
| 3A | | | | |
| 3B | | | | |
| 4 | | | | |
| 4a | | | | |
| 5 | | | | |
| 6 | | | | |
| 7 | | | | |
| 8 | | | | |
| 9 | | | | |
| 10 | | | | |
| 11 | | | | |
| 12 | | | | |

If a test fails, copy the Sync Issue text from the document's QuickBooks
section into **Notes**.

## Clean up

1. Cancel every ERPNext document you made (Payment Entries first, then
   invoices).
2. Delete every QBO record you made that still exists.
3. Pull, then run test 12 again. The result must match the result from
   section 0, step 5.
