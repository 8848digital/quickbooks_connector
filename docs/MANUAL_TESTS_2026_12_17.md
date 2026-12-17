<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# Manual tests: changes of 17 Dec 2026 (0.4.0 – 0.4.6)

One example per change, step by step. Run them on `site1.local` with the QuickBooks sandbox ("QBO") connected, company **US Test Co** (USD).

- **Pull** = Quickbooks Setting > **Pull from QuickBooks**, or wait for the 5-minute auto pull.
- **Sync Dashboard** = QuickBooks Integration > Sync Dashboard.
- **QBO journal list** = QBO > Reports > *Journal*, or search the record id.
- Use a new supplier for tests B, C and E, for example `MT Supplier 1217` (USD, account `Creditors - UTC`), and the item `Consulting` (or any service item).

Before you start, check the version on site1.local: **Help > About** (or `bench version`). Run a test only when the site has its version or later.

| # | Change | Version | PR |
|---|---|---|---|
| A | Documents deleted in QuickBooks | 0.4.0 | #21 |
| B | Supplier advance paid from Cash, applied to a bill | 0.4.1 | #23 |
| C | Bill paid from Cash | 0.4.1 | #23 |
| D | Payment Entry that QuickBooks refuses: warning on save, Sync Issue on push | 0.4.6 | #25, #34 |
| E | Automatic retry: counted, no duplicate journal, no retry without a time | 0.4.3 | #29 |
| F | Tests refused on site1.local | 0.4.4 | #32 |
| G | Refund: Check kept or removed when its link fails | 0.4.5 | #33 |
| H | Repair of ACC-PAY-2026-00185-1: check the result | – | #29 |

---

## A. Document deleted in QuickBooks (0.4.0)

Setting: Quickbooks Setting > **When a document made in ERPNext is deleted in QuickBooks** = *Keep and flag* (default).

1. Create a Sales Invoice: customer `Test cus 1`, item `Consulting`, qty 1, rate **50**. **Save**, **Submit**.
2. Wait until **QuickBooks Sync Status** is *Synced*. Note the **QuickBooks ID** (for example 1100).
3. In QBO open Invoice 1100 > **More > Delete** > **Yes**.
4. **Pull**.
5. Open the Sales Invoice again.

**Expected**

| Where | Result |
|---|---|
| Sales Invoice | status stays *Submitted*; **QuickBooks Sync Status** *Deleted*; comment "deleted in QuickBooks" |
| Sync Dashboard | open issue, type **Deleted in QuickBooks**, no **Next retry** |

6. On the Sales Invoice click **QuickBooks > Push to QuickBooks**.

**Expected:** a new QBO invoice (new id, for example 1101), status *Synced*, the issue is resolved.

Clean up: cancel the Sales Invoice (the QBO invoice is voided).

Full guide: `docs/MANUAL_TESTS_DELETED_IN_QUICKBOOKS.md`.

---

## B. Supplier advance paid from Cash, applied to a bill (0.4.1)

1. Create a Payment Entry: **Payment Type** Pay, **Party Type** Supplier, **Party** `MT Supplier 1217`, **Account Paid From** `Cash - UTC`, **Paid Amount** **100**, **Cheque/Reference No** `MT-ADV-1`, no references. **Save**, **Submit**.
2. Wait for *Synced*. Note **QuickBooks Journal Entry ID** (for example 1110).
3. Create a Purchase Invoice: supplier `MT Supplier 1217`, item `Consulting`, qty 1, rate **80**. Click **Get Advances Paid**, keep **Allocated Amount** **80**. **Save**, **Submit**.
4. Wait 1 minute, then **Pull**.

**Expected**

| Where | Result |
|---|---|
| QBO Journal 1110 | Dr Accounts Payable 100 (MT Supplier 1217), Cr **Undeposited Funds** 100 |
| QBO Bill | balance **$0** |
| QBO | one **$0 Bill Payment**, lines Bill 80 + Journal 1110 80, paid from a **bank** account (not Undeposited Funds) |
| Purchase Invoice after the pull | still the same document: **not** cancelled or amended |
| Supplier balance (both systems) | −20 (advance left) |

Clean up: cancel the Purchase Invoice, then the Payment Entry.

---

## C. Bill paid from Cash (0.4.1)

1. Create a Purchase Invoice: supplier `MT Supplier 1217`, item `Consulting`, rate **60**. **Submit**. Wait for *Synced* (QBO Bill id, for example 1120).
2. On the Purchase Invoice click **Create > Payment**. Set **Account Paid From** `Cash - UTC`, **Cheque/Reference No** `MT-CASH-1`. **Save**, **Submit**.
3. Wait for *Synced*.

**Expected**

| Where | Result |
|---|---|
| Payment Entry | *Synced*; **QuickBooks Journal Entry ID** filled |
| QBO | Journal: Dr Accounts Payable 60, Cr Undeposited Funds 60; memo "ERPNext ACC-PAY-…: supplier payment" |
| QBO | $0 Bill Payment: Bill 1120 60 + the Journal 60 |
| QBO Bill 1120 | balance **$0** |

4. Cancel the Payment Entry.

**Expected:** the Journal and the $0 Bill Payment are deleted in QBO; the bill is open again ($60).

Clean up: cancel the Purchase Invoice.

---

## D. Payment Entry that QuickBooks refuses (0.4.2, changed in 0.4.6)

Since 0.4.6 ERPNext does not stop these payments. Save warns, Submit works, the push fails with a Sync Issue that says how to fix it.

1. Create a Payment Entry: **Payment Type** Receive, **Party** `Test cus 1` (USD), **Account Paid To** `EUR Petty Cash - UTC`, **Paid Amount** 10. Click **Save**.

**Expected:** an orange message (it does not stop you): "QuickBooks accepts only one foreign currency per payment. Customer Test cus 1 uses USD, but EUR Petty Cash - UTC is in EUR. To fix it: use an account in USD." and "You can submit it, but the push to QuickBooks will fail with a Sync Issue."

2. Click **Submit**. Wait 1 minute and reload.

**Expected**

| Where | Result |
|---|---|
| Payment Entry | *Submitted*; **QuickBooks Sync Status** *Error* |
| Sync Dashboard | open issue for the Payment Entry: "QuickBooks rule: QuickBooks accepts only one foreign currency per payment. … How to fix: cancel ACC-PAY-…, amend it, use an account in USD, and submit it again." **Next retry** is empty; after 10 minutes **Tries** is still 1 (no automatic retry). |
| QBO | nothing for this payment |

3. Fix it: **Cancel**.

**Expected:** the Sync Issue closes by itself (*Resolved*).

4. **Amend**, set **Account Paid To** `Checking - UTC`, **Save** (no orange message), **Submit**.

**Expected:** the amendment is *Synced* (QBO Payment, deposited to Checking).

5. Repeat steps 1–2 with **Account Paid To** `Mastercard - UTC`.

**Expected:** orange message "QuickBooks can't deposit a customer payment into a credit card account, and Mastercard - UTC is a Credit Card account in QuickBooks. To fix it: use a Bank or Cash account."; submitted; Sync Issue with the same rule and "How to fix".

Clean up: cancel the Payment Entries. More cases: `docs/MANUAL_TESTS_PAYMENT_SUBMIT_CHECK.md`.

---

## E. Automatic retry (0.4.3)

This test makes the $0 link of a cash bill payment fail on purpose: the bill is already paid in QBO. Before the fix, every retry made a new journal.

Do steps 2–4 within 5 minutes (before the next pull), or untick **Enable Auto Pull** for the test and tick it again at the end.

1. Create a Purchase Invoice: supplier `MT Supplier 1217`, item `Consulting`, rate **40**. **Submit**. Wait for *Synced* (QBO Bill id, for example 1130).
2. In QBO: **+ New > Pay bills**, pay Bill 1130 in full from **Checking**. **Save**.
3. In ERPNext, on the Purchase Invoice click **Create > Payment**, **Account Paid From** `Cash - UTC`, reference `MT-RETRY-1`. **Save**, **Submit**.
4. Wait 1 minute. Open the **Sync Dashboard**.

**Expected after step 4**

| Where | Result |
|---|---|
| Sync Dashboard | an open issue for the Payment Entry, reason "You can't apply more credits than there are bills due", **Tries** 1, **Next retry** in about 1 minute |
| QBO | **one** Journal with memo "ERPNext ACC-PAY-…: supplier payment" |

5. Wait 15 minutes. Refresh the dashboard from time to time.

**Expected after step 5**

| Where | Result |
|---|---|
| Sync Dashboard | **Tries** goes up (2, 3, …) and **Next retry** moves further each time: 1 min, 5 min, 30 min … |
| QBO | still **one** Journal for the Payment Entry (search the memo): no new journal at any retry |

6. After the last try (or for any issue with an empty **Next retry**): note **Tries**, wait 10 minutes, refresh.

**Expected:** **Tries** does not change: an issue without a next retry is not retried automatically. **Retry** on the issue still works.

Clean up: cancel the Payment Entry (removes the Journal), delete the Bill Payment in QBO, cancel the Purchase Invoice. Tick **Enable Auto Pull** again if you unticked it.

---

## F. Tests refused on site1.local (0.4.4)

1. In a terminal:
   ```bash
   cd ~/frappe-bench
   bench --site site1.local run-tests --app quickbooks_connector
   ```
   **Expected:** "Testing is disabled for the site!" and no test runs.
2. `bench --site site1.local scheduler status`
   **Expected:** "Scheduler is enabled for site site1.local".
3. After the test site exists (commands in `docs/wiki/developer-reference.md`, section *Tests*):
   ```bash
   bench --site qbtest.local run-tests --app quickbooks_connector
   ```
   **Expected:** the tests run on `qbtest.local`; site1.local's Sync Issues, Entity Map and scheduler are unchanged.

---

## G. Refund: Check kept or removed when its link fails (0.4.5)

1. Create a Sales Invoice for `Test cus 1`, item `Consulting`, rate **30**. **Submit**, wait for *Synced*.
2. On it click **Create > Return / Credit Note**. **Submit**, wait for *Synced* (QBO Credit Memo, for example 1140).
3. In QBO: **+ New > Receive payment** for `Test cus 1`, tick the credit memo 1140 and another open invoice, so the credit is used up. **Save**.
4. In ERPNext create the refund: **Create > Payment** on the credit note, **Payment Type** Pay, **Account Paid From** `Checking - UTC`. **Save**, **Submit**.

**Expected after step 4**

| Where | Result |
|---|---|
| Payment Entry | *Error*; Sync Issue: the link to the credit memo failed |
| QBO | **no** Check left for this refund (it was deleted again) |

5. In QBO, delete the payment from step 3. On the Sync Issue click **Retry**.

**Expected:** one Check and one $0 link to Credit Memo 1140; the issue is resolved. Search QBO: only **one** Check for the refund.

Clean up: cancel the refund, the credit note and the invoice.

---

## H. Repair of ACC-PAY-2026-00185-1: check the result

The repair ran on 17 Dec 2026 (approved). Check:

1. In QBO search JournalEntry **1040** and **1065**.
   **Expected:** not found (deleted, with 1045–1064).
2. In QBO open JournalEntry **1010** and BillPayment **1015**.
   **Expected:** both there; 1015 applies Bill 1011 106.25 and Journal 1010 106.25.
3. Open Payment Entry `ACC-PAY-2026-00185-1`.
   **Expected:** **QuickBooks Sync Status** *Synced*, **QuickBooks Journal Entry ID** 1010, a comment about the repair.
4. Sync Dashboard: issue **QBI-01748**.
   **Expected:** *Resolved*.
5. Vendor `Greenleaf Nursery Ltd P1` and QBO **Undeposited Funds**.
   **Expected:** same balance as ERPNext (the reconcile below shows ✓).

---

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| A | | |
| B | | |
| C | | |
| D | | |
| E | | |
| F | | |
| G | | |
| H | | |

## After all tests

Run the balance check and compare with the start:

```bash
bench --site site1.local execute quickbooks_connector.reconcile.run
```

Known mismatch before the tests: Travis Waldron (−81).
