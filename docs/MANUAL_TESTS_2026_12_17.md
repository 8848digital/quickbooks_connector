<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# Manual tests: changes of 17 Dec 2026 (0.4.0 – 0.4.5)

One example per change, step by step. Run them on `site1.local` with the QuickBooks sandbox ("QBO") connected, company **US Test Co** (USD).

- **Pull** = Quickbooks Setting > **Pull from QuickBooks**, or wait for the 5-minute auto pull.
- **Sync Dashboard** = QuickBooks Integration > Sync Dashboard.
- **QBO journal list** = QBO > Reports > *Journal*, or search the record id.
- Use a new supplier for tests B, C and E, for example `MT Supplier 1217` (USD, account `Creditors - UTC`), and the item `Consulting` (or any service item).

| # | Change | Version | PR | On site1.local now? |
|---|---|---|---|---|
| A | Documents deleted in QuickBooks | 0.4.0 | #21 | yes |
| B | Supplier advance paid from Cash, applied to a bill | 0.4.1 | #23 | yes |
| C | Bill paid from Cash | 0.4.1 | #23 | yes |
| D | Payment Entry checked before submit | 0.4.2 | #25 | yes |
| E | Automatic retry: counted, no duplicate journal, no retry without a time | 0.4.3 | #29 | yes |
| F | Tests refused on site1.local | 0.4.4 | #32 (draft) | yes |
| G | Refund: Check kept or removed when its link fails | 0.4.5 | #33 (draft) | **no**: run after #33 is deployed |
| H | Repair script: dry run | – | #29 | yes (dry run only) |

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

## D. Payment Entry checked before submit (0.4.2)

1. Create a Payment Entry: **Payment Type** Receive, **Party** `Test cus 1` (USD), **Account Paid To** `EUR Petty Cash - UTC`, **Paid Amount** 10. **Save**, **Submit**.

**Expected:** Submit stops: "Customer Test cus 1 uses USD, but EUR Petty Cash - UTC is in EUR. QuickBooks accepts only one foreign currency per payment: use an account in USD." (USD is both the company and the customer currency.) The entry stays *Draft*.

2. Change **Account Paid To** to `Mastercard - UTC`. **Save**, **Submit**.

**Expected:** Submit stops: "Mastercard - UTC is a Credit Card account in QuickBooks. QuickBooks can't deposit a customer payment into a credit card account: use a Bank or Cash account."

3. Change **Account Paid To** to `Checking - UTC`. **Save**, **Submit**.

**Expected:** submitted, then *Synced* (QBO Payment, deposited to Checking).

Clean up: cancel the Payment Entry. More cases: `docs/MANUAL_TESTS_PAYMENT_SUBMIT_CHECK.md`.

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

## G. Refund: Check kept or removed when its link fails (0.4.5, after #33 is deployed)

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

## H. Repair script: dry run only

```bash
bench --site site1.local execute quickbooks_connector.repairs.issue_28_cash_payment_journals.run
```

**Expected:** "DRY RUN" at the top and "Dry run: nothing changed." at the end:

- 14 journals to delete (1040–1065), $205 each, total 2,870, linked transactions none;
- JournalEntry 1010 and BillPayment 1015 kept;
- vendor `Greenleaf Nursery Ltd P1` and Undeposited Funds: "QuickBooks after" equals ERPNext;
- all checks ✓.

Do **not** run it with `{'dry_run': 0}` until it is approved.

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

Known mismatches before the tests: Travis Waldron (−81), and Greenleaf Nursery Ltd P1 / Undeposited Funds (until the #28 repair runs).
