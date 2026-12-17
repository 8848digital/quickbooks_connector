<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: Payment Entry checked before submit (#24, 0.4.2)

Site `site1.local`, company **US Test Co** (USD), QuickBooks connected.

In each test, create a **Payment Entry** (Accounts > Payment Entry > New), enter the fields, click **Save**, then **Submit**.

## Must be stopped

| # | Payment Type | Party | Account Paid From | Account Paid To | Amount | Expected result |
|---|---|---|---|---|---|---|
| 1 | Receive | Customer `Test cus 1` (USD) | `Debtors - UTC` | `EUR Petty Cash - UTC` | $10 (rate 1.1) | Submit stops: "Customer Test cus 1 uses USD, but EUR Petty Cash - UTC is in EUR. QuickBooks accepts only one foreign currency per payment: use an account in USD." |
| 2 | Receive | Customer `Test cus 1` | `Debtors - UTC` | `Mastercard - UTC` | $10 | Submit stops: "Mastercard - UTC is a Credit Card account in QuickBooks. QuickBooks can't deposit a customer payment into a credit card account: use a Bank or Cash account." |
| 3 | Receive | Customer `Test cus 1` | `Debtors - UTC` | `Visa - UTC` | $10 | Same as test 2, for Visa. |

After each stop, the Payment Entry stays a **Draft**. Nothing goes to QuickBooks and no Sync Issue opens.

## Must submit

| # | Payment Type | Party | Account Paid From | Account Paid To | Expected result |
|---|---|---|---|---|---|
| 4 | Receive | EUR customer (for example `AUD EURC 151809`) | `Debtors EUR - UTC` | `EUR Petty Cash - UTC` | Submitted, then **Synced** in QuickBooks. |
| 5 | Receive | EUR customer | `Debtors EUR - UTC` | `Checking - UTC` | Submitted, then Synced. |
| 6 | Pay | a USD supplier | `Mastercard - UTC` | `Creditors - UTC` | Submitted (a supplier can be paid by card). |
| 7 | Pay | a USD supplier | `Cash - UTC` | `Creditors - UTC` | Submitted. |
| 8 | Internal Transfer | — | `EUR Petty Cash - UTC` | `Checking - UTC` | Submitted, then a QuickBooks Transfer in EUR. |

Tests 4–8 change data in ERPNext and QuickBooks. Cancel them when you are done; the cancel removes their QuickBooks records.

## Not checked

- A Payment Entry dated before the **Sync Start Date**, or in another company.
- Payment Entries the pull writes from QuickBooks.

A transfer between two different foreign currencies (for example EUR → GBP) is also stopped. The site has no second foreign-currency bank account, so the unit tests cover this case.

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
