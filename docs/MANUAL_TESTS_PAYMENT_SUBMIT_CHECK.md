<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: Payment Entries QuickBooks refuses (#24 0.4.2, changed in #34 0.4.6)

Site `site1.local`, company **US Test Co** (USD), QuickBooks connected, **Auto Push Payment Entry on Submit** ticked.

Since 0.4.6 ERPNext never stops these Payment Entries. **Save** shows an orange message, **Submit** works, and the push fails with a Sync Issue that states the QuickBooks rule and how to fix it.

In each test, create a **Payment Entry** (Accounts > Payment Entry > New), enter the fields, click **Save**, then **Submit**. Wait 1 minute, then reload.

## Refused by QuickBooks: submitted, push fails

| # | Payment Type | Party | Account Paid From | Account Paid To | Amount | Expected result |
|---|---|---|---|---|---|---|
| 1 | Receive | Customer `Test cus 1` (USD) | `Debtors - UTC` | `EUR Petty Cash - UTC` | $10 (rate 1.1) | Save: orange message "QuickBooks accepts only one foreign currency per payment. Customer Test cus 1 uses USD, but EUR Petty Cash - UTC is in EUR. To fix it: use an account in USD." Submit works. Sync Status *Error*; Sync Issue "QuickBooks rule: … How to fix: cancel ACC-PAY-…, amend it, use an account in USD, and submit it again." |
| 2 | Receive | Customer `Test cus 1` | `Debtors - UTC` | `Mastercard - UTC` | $10 | Save: orange message "QuickBooks can't deposit a customer payment into a credit card account, and Mastercard - UTC is a Credit Card account in QuickBooks. To fix it: use a Bank or Cash account." Submit works; Sync Status *Error*; Sync Issue with "How to fix: … use a Bank or Cash account …". |
| 3 | Receive | Customer `Test cus 1` | `Debtors - UTC` | `Visa - UTC` | $10 | Same as test 2, for Visa. |

For tests 1–3, also check:

- Nothing is in QuickBooks for the payment (search the Payment Entry name in QuickBooks).
- The Sync Issue has no **Next retry**. Wait 10 minutes: **Tries** stays 1 (no automatic retry).
- **Fix:** **Cancel** the payment. The Sync Issue closes by itself (*Resolved*, "The Payment Entry was cancelled; nothing is sent to QuickBooks."). Click **Amend**, set **Account Paid To** to `Checking - UTC`, **Save** (no orange message), **Submit**. The amendment is *Synced*.

## Accepted by QuickBooks: no message, synced

| # | Payment Type | Party | Account Paid From | Account Paid To | Expected result |
|---|---|---|---|---|---|
| 4 | Receive | EUR customer (for example `AUD EURC 151809`) | `Debtors EUR - UTC` | `EUR Petty Cash - UTC` | No message on save. Submitted, then **Synced**. |
| 5 | Receive | EUR customer | `Debtors EUR - UTC` | `Checking - UTC` | Submitted, then Synced. |
| 6 | Pay | a USD supplier | `Mastercard - UTC` | `Creditors - UTC` | Submitted (a supplier can be paid by card). |
| 7 | Pay | a USD supplier | `Cash - UTC` | `Creditors - UTC` | Submitted. |
| 8 | Internal Transfer | — | `EUR Petty Cash - UTC` | `Checking - UTC` | Submitted, then a QuickBooks Transfer in EUR. |

Tests 4–8 change data in ERPNext and QuickBooks. Cancel them when you are done; the cancel removes their QuickBooks records.

## Not checked

- A Payment Entry dated before the **Sync Start Date**, or in another company: no message.
- Payment Entries the pull writes from QuickBooks.

A transfer between two different foreign currencies (for example EUR → GBP) gets the same message and Sync Issue. The site has no second foreign-currency bank account, so the unit tests cover this case.

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
| 5 | | |
| 6 | | |
| 7 | | |
| 8 | | |
