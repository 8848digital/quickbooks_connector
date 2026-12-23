<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Trial Balance Check: results on site1.local (23 Dec 2026)

This document gives the output of the QuickBooks Trial Balance Check (#77) on
site1.local, and the causes of the main linked differences. All checks are
read-only. No data was changed in ERPNext or in QuickBooks.

## 1. Deploy

| Item | Value |
|---|---|
| Branch | `feat/77-trial-balance-check` (rebased on `integration-master` 63e767c) |
| Commit | 891565c |
| Version | 0.10.0 |
| Test suite (qbtest.local) | 910 tests, OK |
| Site | site1.local, company US Test Co, QuickBooks US sandbox |

### Run time

| Check | Before the fixes | After the fixes |
|---|---|---|
| Trial Balance as of today | about 10 minutes (web request killed after 120 s) | 28–29 s |
| Profit and Loss YTD | about 10 minutes | 24–25 s |

The document list used to read the General Ledger once for each account and
each month (about 580 QuickBooks requests). It now reads it once a month for
all accounts with a difference (50 accounts in each request).

The report is a prepared report (timeout 1800 s). In the browser, open the
report, set the filters and click **Generate New Report**. The result shows
when the background job is complete (about 30 s).

## 2. Summary

| Check | Match | Mismatch |
|---|---:|---:|
| Trial Balance as of 2026-12-23 | 33 | 48 |
| Profit and Loss 2026-01-01 to 2026-12-23 | 18 | 27 |

Fixed in this round:

- The P&L check reads the parent account's own amount (for example Automobile
  179.36 with Fuel 355.41 under it). Automobile, Job Expenses, Legal &
  Professional Fees and Utilities now match.
- The cause text names documents that are "booked on another account".
- A new cause names a P&L account that is linked to a Balance Sheet account.
- QuickBooks transactions are matched on type and id (ids are unique per type
  only).
- Documents with a zero amount are not in the list.

Main open causes: unlinked accounts (19 QuickBooks, 21 ERPNext), income
booked from the QuickBooks item (12 rows), documents on another account,
records not pulled (6).

## 3. Investigation of the linked differences

### 3.1 Cost of Goods Sold: 18 on each bill is the purchase tax (code gap)

ERPNext has 300 less than QuickBooks (not more). The 7 bills of 17 Dec use a
purchase tax template. ERPNext books the tax to the tax account. The push adds
an expense line "Sales tax" on Cost of Goods Sold [80] in QuickBooks.

| Purchase Invoice | QBO Bill | Net | Tax | ERPNext tax account |
|---|---|---:|---:|---|
| ACC-PINV-2026-00208 | 1024 | 75.00 | 4.50 | ST 6% - UTC |
| ACC-PINV-2026-00210 | 1028 | 200.00 | 12.00 | ST 6% - UTC |
| ACC-PINV-2026-00211 | 1031 | 300.00 | 18.00 | ST 6% - UTC |
| ACC-PINV-2026-00213 | 1037 | 20.00 | 1.20 | ST 6% - UTC |
| ACC-PINV-2026-00214 | 1042 | 10.00 | 0.60 | ST 6% - UTC |
| ACC-PINV-2026-00215 | 1044 | 40.00 | 2.40 | ST 6% - UTC |
| ACC-PINV-2026-00216 | 1067 | 200.00 | 8.00 | ST 4% - UTC |

Cause: `qb_tax.apply_purchase_tax` puts the tax line on the expense account of
the items (a TODO in the code asks for a dedicated tax expense account). This
is not test data.

Proposed fix (not built): put the tax line on the QuickBooks account linked to
the tax row's `account_head`; if no link, use a new setting "Purchase tax
account". QuickBooks US does not track purchase tax as a liability, so this
account is an expense or an asset account.

### 3.2 Freight and Forwarding 100.65: old test data from before #70

All six invoices were made 18–22 Dec, before the #70 fix went live. Each
invoice has the freight as an item row "ERPNext charge - Freight and
Forwarding Charges" with income account Sales - UTC. In QuickBooks the item 91
books it to Freight and Forwarding Charges [1150040007].

| Sales Invoice | QBO Invoice | Freight | Created |
|---|---|---:|---|
| ACC-SINV-2026-00298-1 | 1106 | 25.65 | 18 Dec |
| ACC-SINV-2026-00299-1 | 1109 | 15.00 | 18 Dec |
| ACC-SINV-2026-00318-1 | 1161 | 15.00 | 21 Dec |
| ACC-SINV-2026-00330-1 | 1202 | 15.00 | 21 Dec |
| ACC-SINV-2026-00338 | 1229 | 15.00 | 21 Dec |
| ACC-SINV-2026-00345-1 | 1268 | 15.00 | 22 Dec |
| **Total** | | **100.65** | |

ACC-SINV-2026-00296, -00298 and -00308 are cancelled (QuickBooks lines are 0).
Invoices made after #70 (00297-1, 00317, 00346-1, 00347-2, 00348-3, 00349-1,
00350, 00351-2) book freight on the freight account on both sides.

A repair (amend the six invoices so the freight is a tax row) is possible.
It needs a dry run and approval first.

### 3.3 Arizona Dept. of Revenue Payable 38.40: tax accounts not linked

- ACC-SINV-2026-00004 / QBO Invoice 93 (13 Sep, 460.40) books the tax to
  AZ State tax - UTC (29.96) and AZ - Tucson City - UTC (8.44). In QuickBooks
  both rates (agency 2) book to Arizona Dept. of Revenue Payable [89].
- The tax payment ACC-JV-2026-00103 (QBO Sales Tax Payment 123) debits
  Arizona Dept. of Revenue Payable - UTC 38.40 in ERPNext.

So ERPNext has the payment on account 89 but the tax on two other accounts.
Fix: Account Links AZ State tax - UTC → 89 and AZ - Tucson City - UTC → 89.
No document change is necessary.

### 3.4 Opening Balance Equity 567.50: QuickBooks opening stock

| Date | ERPNext | QuickBooks | Amount |
|---|---|---|---:|
| 2026-06-17 | ACC-JV-2026-00095 | Deposit 4 | -5000.00 |
| 2026-10-15 | ACC-JV-2026-00034 | Journal Entry 6 | -13495.00 |
| 2026-10-27 | ACC-JV-2026-00098 | Deposit 5 | -600.00 |
| 2026-10-28 | ACC-JV-2026-00035 | Journal Entry 7 | 4000.00 |
| 2026-10-28 | ACC-JV-2026-00036 | Journal Entry 8 | 25000.00 |
| 2026-10-31 | none | Inventory Adjustment 110 (START) | -160.00 |
| 2026-10-31 | none | Inventory Adjustment 111 (START) | -7.50 |
| 2026-10-31 | none | Inventory Adjustment 112 (START) | -25.00 |
| 2026-10-31 | none | Inventory Adjustment 113 (START) | -375.00 |

ERPNext 9905.00, QuickBooks 9337.50. The difference is the four inventory
start quantities in QuickBooks. Stock is owned by ERPNext, so the connector
does not pull these. The "Opening balances at the cut-over date" work will
handle them (or a manual opening entry).

### 3.5 Sales tax liability: QuickBooks uses more than one account

QuickBooks does not book all California tax to Board of Equalization Payable.
The account depends on the agency of the tax rate:

| QuickBooks account | Agency | ERPNext tax accounts that go there |
|---|---|---|
| 90 Board of Equalization Payable | Alabama, Alabaster (rate 3); the ERPNext templates ST 8.25% and ST 6% also end here | California - UTC (61 docs, 1290.94), ST 8.25% - UTC (12 docs, 282.97), ST 6% - UTC on sales (5 docs, 85.20), TX - California - UTC (8.25) |
| 91 California Department of Tax and Fee Administration Payable | California Department of Tax and Fee Administration (rates 6–11, AST) | California State, California Alameda County District, California Contra Costa County, California Contra Costa County District, California Oakland City District, California San Pablo City District (all "- UTC") |
| 89 Arizona Dept. of Revenue Payable | Alabama, Alabaster (AZ rates) | AZ State tax - UTC, AZ - Tucson City - UTC |

Note: the agency "Alabama, Alabaster" holds the AZ and California 8% rates in
this sandbox. Its liability goes to accounts 89 and 90.

Proposed Account Links (do not add before you read the risks):

| ERPNext account | QuickBooks account |
|---|---|
| California - UTC | 90 Board of Equalization Payable |
| ST 8.25% - UTC | 90 Board of Equalization Payable |
| TX - California - UTC | 90 Board of Equalization Payable |
| California State - UTC | 91 CDTFA Payable |
| California, Alameda County District - UTC | 91 CDTFA Payable |
| California, Contra Costa County - UTC | 91 CDTFA Payable |
| California, Contra Costa County District - UTC | 91 CDTFA Payable |
| California, Oakland City District - UTC | 91 CDTFA Payable |
| California, San Pablo City District - UTC | 91 CDTFA Payable |
| AZ State tax - UTC | 89 Arizona Dept. of Revenue Payable |
| AZ - Tucson City - UTC | 89 Arizona Dept. of Revenue Payable |

Risks and open points:

- ST 6% - UTC is used for sales (5 docs) and purchases (6 docs, 38.70).
  ST 4% - UTC is used for one purchase (8.00). One link cannot serve both.
  Recommendation: a separate purchase tax account in ERPNext (see 3.1).
- 3 documents with the AST rates went to account 90 before the AST setup.
  These amounts stay as a small difference.
- A Journal Entry pushed to a tax liability account can be refused by
  QuickBooks. Test one JE push on qbtest.local after the links are added.

### 3.6 Sales / Services / Sales of Product Income: item income account

`qb_masters.item_payload` sets `IncomeAccountRef` from the setting
`qb_item_income_account` (empty) or the first income account in QuickBooks. It
never uses the income account of the ERPNext item. All 91 linked ERPNext items
use the company default Sales - UTC, which is linked to QuickBooks "Sales".

If the connector sets `IncomeAccountRef` from the ERPNext item, 84 QuickBooks
items change:

- 20 items made in ERPNext: now Sales of Product Income [79], would become
  Sales. (Airtel Xtream Fiber, Airtel Mobile service, MadAngels, Dota 2,
  HOSE-PREP, Cheeseburger, Cappuccino, E1-ITEM-161554, -161459, -161216,
  -161153, -161047, -161020, -151948, -151423, -141831, D2-ITEM,
  D1-SVC-141810, HOSE-P3, HOSE-P2.)
- 64 items made in QuickBooks: 48 on Sales of Product Income, 3 on Services
  (Services, Hours, Garden Design Hour 1310), and the rest on Landscaping
  Services and its sub-accounts (Concrete, Lighting, Rocks, Soil, Sod,
  Trimming, Gardening, Installation, Maintenance & Repair), Pest Control
  Services (Pest Control), Design income (Design), Other Income
  (Refunds & Allowances).
- The item "ERPNext charge - Freight and Forwarding Charges" must not change.

#### Proposed issue (not created, not built)

> **Title:** feat: set the item income account from the ERPNext item in both directions
>
> **Problem.** The push sets a QuickBooks item's IncomeAccountRef from a
> setting or the first income account. The pull does not set the ERPNext
> Item Default income account. So sales post to Sales in ERPNext and to the
> item's account in QuickBooks, and the P&L check shows 12 "income from item"
> differences.
>
> **Expected result.**
> 1. Item made in ERPNext (create or update push): IncomeAccountRef is the
>    QuickBooks account linked to the item's income account. Order: Item
>    Default, Item Group default, company default. If that account has no
>    link, keep the current rule.
> 2. Item made in QuickBooks (pull): do not change the item in QuickBooks.
>    Set the ERPNext Item Default income account from IncomeAccountRef through
>    the account link.
> 3. Items whose name starts with "ERPNext charge -" are excluded.
> 4. A repair command with a dry run lists the items that would change on
>    each side.
>
> **Tests.** Push with Item Default, Item Group default, company default and
> no link; pull with linked and unlinked IncomeAccountRef; charge items stay
> as they are.

### 3.7 Unlinked accounts: suggested links (report only)

The score is the name similarity (1.00 = same name). "Already linked" means
the best match has a link to another account. Nothing was linked.

#### QuickBooks accounts with no ERPNext account (19)

| QuickBooks account | Id | Kind | Ccy | QuickBooks | Best ERPNext match (name score) | Suggestion |
|---|---|---|---|---:|---|---|
| Accounts Payable (A/P) - EUR | 95 | Liability/Accounts Payable | EUR | -1080.00 | Notes Payable - UTC (0.54, already linked) | no good match: choose by hand |
| California Department of Tax and Fee Administration Payable | 91 | Liability/Other Current Liability | USD | -239.39 | Arizona Dept. of Revenue Payable - UTC (0.53, already linked) | no good match: choose by hand |
| Design income | 82 | Revenue/Income | USD | -3045.00 | Service - UTC (0.40) | no good match: choose by hand |
| Discounts given | 86 | Revenue/Income | USD | 500.68 | Service - UTC (0.27) | no good match: choose by hand |
| Equipment Rental | 29 | Expense/Expense | USD | 112.00 | Equipment Rental - UTC (1.00) | **link** |
| Exchange Gain or Loss | 94 | Expense/Other Expense | USD | -21.20 | Exchange Gain/Loss - UTC (0.87) | likely; confirm |
| Inventory Asset | 81 | Asset/Other Current Asset | USD | 596.25 | Debtors EUR - UTC (0.46, already linked) | no good match: choose by hand |
| Job Expenses:Job Materials:Decks and Patios | 64 | Expense/Expense | USD | 234.04 | Decks and Patios - UTC (1.00) | **link** |
| Job Expenses:Job Materials:Plants and Soil | 66 | Expense/Expense | USD | 2338.12 | Plants and Soil - UTC (1.00) | **link** |
| Job Expenses:Job Materials:Sprinklers and Drip Systems | 67 | Expense/Expense | USD | 215.66 | Sprinklers and Drip Systems - UTC (1.00) | **link** |
| Landscaping Services | 45 | Revenue/Income | USD | -2777.50 | Services - UTC (0.57, already linked) | no good match: choose by hand |
| Landscaping Services:Job Materials:Fountains and Garden Lighting | 48 | Revenue/Income | USD | -2246.50 | Services - UTC (0.38, already linked) | no good match: choose by hand |
| Landscaping Services:Job Materials:Plants and Soil | 49 | Revenue/Income | USD | -2351.97 | Services - UTC (0.38, already linked) | no good match: choose by hand |
| Landscaping Services:Job Materials:Sprinklers and Drip Systems | 50 | Revenue/Income | USD | -138.00 | Services - UTC (0.38, already linked) | no good match: choose by hand |
| Landscaping Services:Labor:Installation | 52 | Revenue/Income | USD | -250.00 | Sales - UTC (0.35, already linked) | no good match: choose by hand |
| Landscaping Services:Labor:Maintenance and Repair | 53 | Revenue/Income | USD | -50.00 | Service - UTC (0.21) | no good match: choose by hand |
| Maintenance and Repair | 72 | Expense/Expense | USD | 185.00 | Maintenance and Repair - UTC (1.00) | **link** |
| Pest Control Services | 54 | Revenue/Income | USD | -110.00 | Services - UTC (0.55, already linked) | no good match: choose by hand |
| Sales of Product Income | 79 | Revenue/Income | USD | -24497.75 | Sales - UTC (0.36, already linked) | no good match: choose by hand |

#### ERPNext accounts with no QuickBooks account (21)

| ERPNext account | Kind | Ccy | ERPNext | Best QuickBooks match (name score) | Suggestion |
|---|---|---|---:|---|---|
| AZ - Tucson City - UTC | Liability/Tax | USD | -8.44 | Board of Equalization Payable [90] (0.31, already linked) | no good match: choose by hand |
| AZ State tax - UTC | Liability/Tax | USD | -29.96 | Mastercard [41] (0.36, already linked) | no good match: choose by hand |
| California - UTC | Liability/Tax | USD | -1290.94 | Board of Equalization Payable [90] (0.31, already linked) | no good match: choose by hand |
| California State - UTC | Liability/Tax | USD | -149.37 | California Department of Tax and Fee Administration Payable [91] (0.43) | no good match: choose by hand |
| California, Alameda County District - UTC | Liability/Tax | USD | -50.68 | California Department of Tax and Fee Administration Payable [91] (0.43) | no good match: choose by hand |
| California, Contra Costa County - UTC | Liability/Tax | USD | -23.91 | California Department of Tax and Fee Administration Payable [91] (0.42) | no good match: choose by hand |
| California, Contra Costa County District - UTC | Liability/Tax | USD | -10.51 | California Department of Tax and Fee Administration Payable [91] (0.53) | no good match: choose by hand |
| California, Oakland City District - UTC | Liability/Tax | USD | -8.46 | California Department of Tax and Fee Administration Payable [91] (0.50) | no good match: choose by hand |
| California, San Pablo City District - UTC | Liability/Tax | USD | -5.27 | California Department of Tax and Fee Administration Payable [91] (0.40) | no good match: choose by hand |
| Creditors EUR - UTC | Liability/Payable | EUR | -1080.00 | Notes Payable [44] (0.31, already linked) | no good match: choose by hand |
| Decks and Patios - UTC | Expense/ | USD | 234.04 | Job Expenses:Job Materials:Decks and Patios [64] (1.00) | **link** |
| Equipment Rental - UTC | Expense/ | USD | 112.00 | Equipment Rental [29] (1.00) | **link** |
| Exchange Gain/Loss - UTC | Expense/ | USD | -21.20 | Exchange Gain or Loss [94] (0.87) | likely; confirm |
| Maintenance and Repair - UTC | Expense/ | USD | 185.00 | Maintenance and Repair [72] (1.00) | **link** |
| Plants and Soil - UTC | Expense/ | USD | 2417.40 | Job Expenses:Job Materials:Plants and Soil [66] (1.00) | **link** |
| ST 4% - UTC | Liability/Tax | USD | 8.00 | Mastercard [41] (0.27, already linked) | no good match: choose by hand |
| ST 6% - UTC | Liability/Tax | USD | -46.50 | Mastercard [41] (0.27, already linked) | no good match: choose by hand |
| ST 8.25% - UTC | Liability/Tax | USD | -281.90 | Mastercard [41] (0.22, already linked) | no good match: choose by hand |
| Sprinklers and Drip Systems - UTC | Expense/ | USD | 215.66 | Job Expenses:Job Materials:Sprinklers and Drip Systems [67] (1.00) | **link** |
| Stock Received But Not Billed - UTC | Liability/Stock Received But Not Billed | USD | 433.75 | Arizona Dept. of Revenue Payable [89] (0.36, already linked) | no good match: choose by hand |
| TX - California - UTC | Liability/Tax | USD | -8.25 | Board of Equalization Payable [90] (0.36, already linked) | no good match: choose by hand |

Notes:

- The five accounts with score 1.00 are not linked automatically because
  QuickBooks has two accounts with the same short name (one expense, one
  income), so the name match is ambiguous. Link them by hand.
- Creditors EUR - UTC → 95 Accounts Payable (A/P) - EUR (same currency).
- Tax accounts: see 3.5.
- Income accounts (Design income, Landscaping Services, Sales of Product
  Income, and so on): link by hand, or let the item fix in 3.6 handle them.
- Inventory Asset and Stock Received But Not Billed: stock, owned by ERPNext.
- Separate finding: Depreciation - UTC (expense) is linked to QuickBooks 39
  Truck:Depreciation (fixed asset) through an Entity Map row from the account
  import of 15 Dec. It should link to 40 Depreciation (expense). The import
  matched a sub-account short name across account types. The P&L check shows
  this as "linked across statements" (ACC-PINV-2026-00036, 300.00).

### 3.8 Accounts Receivable 81.00

QBO Invoice 42 (DocNumber 1013, 19 Oct, 81.00, Travis Waldron) is not in
ERPNext. The pull skipped it with "no lines ERPNext can use" (Sync Issues
QBI-00030, QBI-00667, QBI-00683, all set to Ignored). ACC-PAY-2026-00169 and
ACC-SINV-2026-00276 (87.50 each way) are on QuickBooks Refund Receipt 66; they
cancel out.

## Appendix A: Trial Balance output

```text
=== Trial Balance (as of 2026-12-23 (income / expense from 2026-01-01), USD; QuickBooks vs ERPNext GL)
  QuickBooks account                 ERPNext account(s)                 Ccy    QuickBooks      ERPNext       Diff
✓ Accounts Payable (A/P)             Creditors - UTC, Employee Advances USD      -8009.43     -8009.43       0.00
✗ Accounts Payable (A/P) - EUR       (not linked)                       EUR      -1080.00         0.00    1080.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: foreign-currency account: compared in USD; the exchange rates of the two systems can differ
      cause: 2 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00049 / QuickBooks Bill 333 ERPNext 0.00, QuickBooks -540.00; Purchase Invoice ACC-PINV-2026-00049 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00065 / QuickBooks Bill 403 ERPNext 0.00, QuickBooks -540.00; Purchase Invoice ACC-PINV-2026-00065 has no entry on this account
✗ Accounts Receivable (A/R)          Debtors - UTC                      USD      22229.08     22148.08     -81.00
      cause: 2 ERPNext document(s) booked on another account in QuickBooks
      cause: 1 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      ERPNext only: Payment Entry ACC-PAY-2026-00169 ERPNext 87.50, QuickBooks 0.00; in QuickBooks on another account (66)
      ERPNext only: Sales Invoice ACC-SINV-2026-00276 ERPNext -87.50, QuickBooks 0.00; in QuickBooks on another account (RefundReceipt 66)
      QuickBooks only: QuickBooks Invoice 42 ERPNext 0.00, QuickBooks 81.00; not in ERPNext (not pulled yet)
✓ Accounts Receivable (A/R) - EUR    Debtors EUR - UTC                  EUR       1117.20      1117.20       0.00
✓ Advertising                        Advertising - UTC                  USD         54.86        54.86       0.00
✗ Arizona Dept. of Revenue Payable   Arizona Dept. of Revenue Payable - USD          0.00        38.40      38.40
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      cause: 1 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      ERPNext only: Journal Entry ACC-JV-2026-00103 ERPNext 38.40, QuickBooks 0.00; in QuickBooks on another account (Transfer 123)
      QuickBooks only: Sales Invoice ACC-SINV-2026-00004 / QuickBooks Invoice 93 ERPNext 0.00, QuickBooks -38.40; Sales Invoice ACC-SINV-2026-00004 has no entry on this account
      QuickBooks only: QuickBooks Sales Tax Payment 123 ERPNext 0.00, QuickBooks 38.40; not in ERPNext (not pulled yet)
✓ Automobile                         Automobile - UTC                   USD        179.36       179.36       0.00
✓ Automobile:Fuel                    Fuel - UTC                         USD        355.41       355.41       0.00
✓ Bank of Oakland 1234               Bank of Oakland 1234 - UTC         USD         75.00        75.00       0.00
✓ Bank of Oakland PREP               Bank of Oakland PREP - UTC         USD        100.00       100.00       0.00
✓ Bank of Oakland with Redbus        Bank of Oakland with Redbus - UTC  USD         -5.00        -5.00       0.00
✗ Board of Equalization Payable      Board of Equalization Payable - UT USD      -1642.60        38.50    1681.10
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      cause: 2 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      cause: 82 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00011 / QuickBooks Invoice 12 ERPNext 0.00, QuickBooks -175.52; Sales Invoice ACC-SINV-2026-00011 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00287 / QuickBooks Invoice 1068 ERPNext 0.00, QuickBooks -120.00; Sales Invoice ACC-SINV-2026-00287 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00289 / QuickBooks Credit Memo 1071 ERPNext 0.00, QuickBooks 60.00; Sales Invoice ACC-SINV-2026-00289 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00045 / QuickBooks Invoice 249 ERPNext 0.00, QuickBooks -56.98; Sales Invoice ACC-SINV-2026-00045 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00138 / QuickBooks Invoice 103 ERPNext 0.00, QuickBooks -46.60; Sales Invoice ACC-SINV-2026-00138 has no entry on this account
      ERPNext only: Journal Entry ACC-JV-2026-00104 ERPNext 38.50, QuickBooks 0.00; in QuickBooks on another account (Transfer 124)
      QuickBooks only: QuickBooks Sales Tax Payment 124 ERPNext 0.00, QuickBooks 38.50; not in ERPNext (not pulled yet)
      QuickBooks only: Sales Invoice ACC-SINV-2026-00007 / QuickBooks Invoice 67 ERPNext 0.00, QuickBooks -34.00; Sales Invoice ACC-SINV-2026-00007 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00078 / QuickBooks Invoice 391 ERPNext 0.00, QuickBooks -32.00; Sales Invoice ACC-SINV-2026-00078 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00079 / QuickBooks Invoice 393 ERPNext 0.00, QuickBooks -32.00; Sales Invoice ACC-SINV-2026-00079 has no entry on this account
✗ California Department of Tax and F (not linked)                       USD       -239.39         0.00     239.39
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 10 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00033 / QuickBooks Invoice 201 ERPNext 0.00, QuickBooks -53.21; Sales Invoice ACC-SINV-2026-00033 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00036 / QuickBooks Invoice 222 ERPNext 0.00, QuickBooks -38.70; Sales Invoice ACC-SINV-2026-00036 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00351-2 / QuickBooks Invoice 1279 ERPNext 0.00, QuickBooks -36.81; Sales Invoice ACC-SINV-2026-00351-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00347-2 / QuickBooks Invoice 1272 ERPNext 0.00, QuickBooks -26.69; Sales Invoice ACC-SINV-2026-00347-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00037 / QuickBooks Invoice 223 ERPNext 0.00, QuickBooks -25.80; Sales Invoice ACC-SINV-2026-00037 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00349-1 / QuickBooks Invoice 1276 ERPNext 0.00, QuickBooks -19.95; Sales Invoice ACC-SINV-2026-00349-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00350 / QuickBooks Invoice 1278 ERPNext 0.00, QuickBooks -19.95; Sales Invoice ACC-SINV-2026-00350 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00044 / QuickBooks Invoice 248 ERPNext 0.00, QuickBooks -18.28; Sales Invoice ACC-SINV-2026-00044 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00032 / QuickBooks Invoice 210 ERPNext 0.00, QuickBooks -12.90; Sales Invoice ACC-SINV-2026-00032 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00092 / QuickBooks Credit Memo 257 ERPNext 0.00, QuickBooks 12.90; Sales Invoice ACC-SINV-2026-00092 has no entry on this account
✓ Checking                           Checking - UTC                     USD        529.53       529.53       0.00
✗ Cost of Goods Sold                 Cost of Goods Sold - UTC           USD       8788.10      8336.40    -451.70
      cause: stock / cost of goods sold: owned by ERPNext, not synced (go-live runbook 2.6)
      cause: 3 QuickBooks transaction(s) booked on another account in ERPNext
      cause: 7 document(s) with a different amount
      Different amount: Purchase Invoice ACC-PINV-2026-00211 / QuickBooks Bill 1031 ERPNext 300.00, QuickBooks 318.00
      Different amount: Purchase Invoice ACC-PINV-2026-00210 / QuickBooks Bill 1028 ERPNext 200.00, QuickBooks 212.00
      Different amount: Purchase Invoice ACC-PINV-2026-00216 / QuickBooks Bill 1067 ERPNext 200.00, QuickBooks 208.00
      QuickBooks only: Sales Invoice ACC-SINV-2026-00010 / QuickBooks Invoice 119 ERPNext 0.00, QuickBooks 135.00; Sales Invoice ACC-SINV-2026-00010 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00139 / QuickBooks Invoice 129 ERPNext 0.00, QuickBooks 135.00; Sales Invoice ACC-SINV-2026-00139 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00013 / QuickBooks Invoice 130 ERPNext 0.00, QuickBooks 135.00; Sales Invoice ACC-SINV-2026-00013 has no entry on this account
      Different amount: Purchase Invoice ACC-PINV-2026-00208 / QuickBooks Bill 1024 ERPNext 75.00, QuickBooks 79.50
      Different amount: Purchase Invoice ACC-PINV-2026-00215 / QuickBooks Bill 1044 ERPNext 40.00, QuickBooks 42.40
      Different amount: Purchase Invoice ACC-PINV-2026-00213 / QuickBooks Bill 1037 ERPNext 20.00, QuickBooks 21.20
      Different amount: Purchase Invoice ACC-PINV-2026-00214 / QuickBooks Bill 1042 ERPNext 10.00, QuickBooks 10.60
✗ Design income                      (not linked)                       USD      -3045.00         0.00    3045.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 21 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00015 / QuickBooks Invoice 16 ERPNext 0.00, QuickBooks -750.00; Sales Invoice ACC-SINV-2026-00015 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00029 / QuickBooks Invoice 34 ERPNext 0.00, QuickBooks -375.00; Sales Invoice ACC-SINV-2026-00029 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00272 / QuickBooks Sales Receipt 11 ERPNext 0.00, QuickBooks -337.50; Sales Invoice ACC-SINV-2026-00272 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00138 / QuickBooks Invoice 103 ERPNext 0.00, QuickBooks -262.50; Sales Invoice ACC-SINV-2026-00138 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00273 / QuickBooks Sales Receipt 17 ERPNext 0.00, QuickBooks -225.00; Sales Invoice ACC-SINV-2026-00273 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00295-1 / QuickBooks Invoice 1080 ERPNext 0.00, QuickBooks -120.00; Sales Invoice ACC-SINV-2026-00295-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00079 / QuickBooks Invoice 393 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00079 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00078 / QuickBooks Invoice 391 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00078 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00316 / QuickBooks Credit Memo 1157 ERPNext 0.00, QuickBooks 100.00; Sales Invoice ACC-SINV-2026-00316 has no entry on this account
✗ Discounts given                    (not linked)                       USD        500.68         0.00    -500.68
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 17 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00349-1 / QuickBooks Invoice 1276 ERPNext 0.00, QuickBooks 105.00; Sales Invoice ACC-SINV-2026-00349-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks 50.25; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00351-2 / QuickBooks Invoice 1279 ERPNext 0.00, QuickBooks 50.00; Sales Invoice ACC-SINV-2026-00351-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00348-3 / QuickBooks Invoice 1274 ERPNext 0.00, QuickBooks 40.00; Sales Invoice ACC-SINV-2026-00348-3 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00016 / QuickBooks Invoice 39 ERPNext 0.00, QuickBooks 30.50; Sales Invoice ACC-SINV-2026-00016 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00350 / QuickBooks Invoice 1278 ERPNext 0.00, QuickBooks 30.00; Sales Invoice ACC-SINV-2026-00350 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00299-1 / QuickBooks Invoice 1109 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00299-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00338 / QuickBooks Invoice 1229 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00338 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00347-2 / QuickBooks Invoice 1272 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00347-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00345-1 / QuickBooks Invoice 1268 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00345-1 has no entry on this account
✗ Equipment Rental                   (not linked)                       USD        112.00         0.00    -112.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00072 / QuickBooks Expense 51 ERPNext 0.00, QuickBooks 112.00; Purchase Invoice ACC-PINV-2026-00072 has no entry on this account
✓ EUR Petty Cash                     EUR Petty Cash - UTC               EUR        349.78       349.78       0.00
✗ Exchange Gain or Loss              (not linked)                       USD        -21.20         0.00      21.20
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: exchange differences: each system books its own (revaluation is not sent)
      cause: 8 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Payment Entry ACC-PAY-2026-00031 / QuickBooks Payment 430 ERPNext 0.00, QuickBooks -4.00; Payment Entry ACC-PAY-2026-00031 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00051 / QuickBooks Payment 444 ERPNext 0.00, QuickBooks -4.00; Payment Entry ACC-PAY-2026-00051 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00026 / QuickBooks Payment 331 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00026 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00030 / QuickBooks Payment 401 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00030 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00222 / QuickBooks Payment 1144 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00222 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00239 / QuickBooks Payment 1200 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00239 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00254-1 / QuickBooks Payment 1267 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00254-1 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00059 / QuickBooks Payment 506 ERPNext 0.00, QuickBooks -1.20; Payment Entry ACC-PAY-2026-00059 has no entry on this account
✗ Freight and Forwarding Charges     Freight and Forwarding Charges - U USD       -303.20      -202.55     100.65
      cause: 6 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00298-1 / QuickBooks Invoice 1106 ERPNext 0.00, QuickBooks -25.65; Sales Invoice ACC-SINV-2026-00298-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00299-1 / QuickBooks Invoice 1109 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00299-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00330-1 / QuickBooks Invoice 1202 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00330-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00338 / QuickBooks Invoice 1229 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00338 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00318-1 / QuickBooks Invoice 1161 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00318-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00345-1 / QuickBooks Invoice 1268 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00345-1 has no entry on this account
✓ Insurance                          Insurance - UTC                    USD        241.23       241.23       0.00
✗ Inventory Asset                    (not linked)                       USD        596.25         0.00    -596.25
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: stock / cost of goods sold: owned by ERPNext, not synced (go-live runbook 2.6)
      cause: 4 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      cause: 5 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: QuickBooks Inventory Adjust 113 ERPNext 0.00, QuickBooks 375.00; not in ERPNext (not pulled yet)
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00089 / QuickBooks Check 115 ERPNext 0.00, QuickBooks 228.75; Purchase Invoice ACC-PINV-2026-00089 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00015 / QuickBooks Bill 126 ERPNext 0.00, QuickBooks 205.00; Purchase Invoice ACC-PINV-2026-00015 has no entry on this account
      QuickBooks only: QuickBooks Inventory Adjust 110 ERPNext 0.00, QuickBooks 160.00; not in ERPNext (not pulled yet)
      QuickBooks only: Sales Invoice ACC-SINV-2026-00010 / QuickBooks Invoice 119 ERPNext 0.00, QuickBooks -135.00; Sales Invoice ACC-SINV-2026-00010 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00139 / QuickBooks Invoice 129 ERPNext 0.00, QuickBooks -135.00; Sales Invoice ACC-SINV-2026-00139 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00013 / QuickBooks Invoice 130 ERPNext 0.00, QuickBooks -135.00; Sales Invoice ACC-SINV-2026-00013 has no entry on this account
      QuickBooks only: QuickBooks Inventory Adjust 112 ERPNext 0.00, QuickBooks 25.00; not in ERPNext (not pulled yet)
      QuickBooks only: QuickBooks Inventory Adjust 111 ERPNext 0.00, QuickBooks 7.50; not in ERPNext (not pulled yet)
✓ Job Expenses                       Job Expenses - UTC                 USD        155.07       155.07       0.00
✗ Job Expenses:Job Materials:Decks a (not linked)                       USD        234.04         0.00    -234.04
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 3 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00014 / QuickBooks Bill 25 ERPNext 0.00, QuickBooks 103.55; Purchase Invoice ACC-PINV-2026-00014 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00078 / QuickBooks Expense 81 ERPNext 0.00, QuickBooks 88.09; Purchase Invoice ACC-PINV-2026-00078 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00103 / QuickBooks Credit Card Expense 143 ERPNext 0.00, QuickBooks 42.40; Purchase Invoice ACC-PINV-2026-00103 has no entry on this account
✗ Job Expenses:Job Materials:Plants  (not linked)                       USD       2338.12         0.00   -2338.12
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 15 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00049 / QuickBooks Bill 333 ERPNext 0.00, QuickBooks 540.00; Purchase Invoice ACC-PINV-2026-00049 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00065 / QuickBooks Bill 403 ERPNext 0.00, QuickBooks 540.00; Purchase Invoice ACC-PINV-2026-00065 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00064 / QuickBooks Bill 398 ERPNext 0.00, QuickBooks 260.00; Purchase Invoice ACC-PINV-2026-00064 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00030 / QuickBooks Bill 255 ERPNext 0.00, QuickBooks 175.00; Purchase Invoice ACC-PINV-2026-00030 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00082 / QuickBooks Expense 85 ERPNext 0.00, QuickBooks 158.08; Purchase Invoice ACC-PINV-2026-00082 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00044 / QuickBooks Bill 315 ERPNext 0.00, QuickBooks 150.00; Purchase Invoice ACC-PINV-2026-00044 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00066 / QuickBooks Bill 409 ERPNext 0.00, QuickBooks 150.00; Purchase Invoice ACC-PINV-2026-00066 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00105 / QuickBooks Expense 310 ERPNext 0.00, QuickBooks 95.00; Purchase Invoice ACC-PINV-2026-00105 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00107 / QuickBooks Expense 404 ERPNext 0.00, QuickBooks 90.00; Purchase Invoice ACC-PINV-2026-00107 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00083 / QuickBooks Expense 86 ERPNext 0.00, QuickBooks 89.09; Purchase Invoice ACC-PINV-2026-00083 has no entry on this account
✗ Job Expenses:Job Materials:Sprinkl (not linked)                       USD        215.66         0.00    -215.66
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00079 / QuickBooks Expense 83 ERPNext 0.00, QuickBooks 215.66; Purchase Invoice ACC-PINV-2026-00079 has no entry on this account
✗ Landscaping Services               (not linked)                       USD      -2777.50         0.00    2777.50
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 1 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      cause: 29 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00134 / QuickBooks Credit Memo 163 ERPNext 0.00, QuickBooks 300.00; Sales Invoice ACC-SINV-2026-00134 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00151 / QuickBooks Invoice 157 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00151 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00079 / QuickBooks Invoice 393 ERPNext 0.00, QuickBooks -200.00; Sales Invoice ACC-SINV-2026-00079 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00078 / QuickBooks Invoice 391 ERPNext 0.00, QuickBooks -200.00; Sales Invoice ACC-SINV-2026-00078 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00014 / QuickBooks Invoice 153 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00014 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00150 / QuickBooks Invoice 146 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00150 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00137 / QuickBooks Invoice 155 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00137 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00125 / QuickBooks Invoice 171 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00125 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00124 / QuickBooks Invoice 170 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00124 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00152 / QuickBooks Invoice 166 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00152 has no entry on this account
✗ Landscaping Services:Job Materials (not linked)                       USD      -2246.50         0.00    2246.50
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 10 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks -455.00; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00004 / QuickBooks Invoice 93 ERPNext 0.00, QuickBooks -422.00; Sales Invoice ACC-SINV-2026-00004 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00138 / QuickBooks Invoice 103 ERPNext 0.00, QuickBooks -320.00; Sales Invoice ACC-SINV-2026-00138 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00012 / QuickBooks Invoice 96 ERPNext 0.00, QuickBooks -275.00; Sales Invoice ACC-SINV-2026-00012 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00007 / QuickBooks Invoice 67 ERPNext 0.00, QuickBooks -275.00; Sales Invoice ACC-SINV-2026-00007 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00016 / QuickBooks Invoice 39 ERPNext 0.00, QuickBooks -275.00; Sales Invoice ACC-SINV-2026-00016 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00006 / QuickBooks Invoice 99 ERPNext 0.00, QuickBooks -84.00; Sales Invoice ACC-SINV-2026-00006 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00023 / QuickBooks Invoice 70 ERPNext 0.00, QuickBooks -48.00; Sales Invoice ACC-SINV-2026-00023 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00013 / QuickBooks Invoice 130 ERPNext 0.00, QuickBooks -47.50; Sales Invoice ACC-SINV-2026-00013 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00008 / QuickBooks Invoice 106 ERPNext 0.00, QuickBooks -45.00; Sales Invoice ACC-SINV-2026-00008 has no entry on this account
✗ Landscaping Services:Job Materials (not linked)                       USD      -2351.97         0.00    2351.97
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 7 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00011 / QuickBooks Invoice 12 ERPNext 0.00, QuickBooks -1750.00; Sales Invoice ACC-SINV-2026-00011 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00006 / QuickBooks Invoice 99 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00006 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00007 / QuickBooks Invoice 67 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00007 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00005 / QuickBooks Invoice 95 ERPNext 0.00, QuickBooks -131.25; Sales Invoice ACC-SINV-2026-00005 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00139 / QuickBooks Invoice 129 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00139 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00086 / QuickBooks Expense 88 ERPNext 0.00, QuickBooks 54.92; Purchase Invoice ACC-PINV-2026-00086 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00077 / QuickBooks Expense 80 ERPNext 0.00, QuickBooks 24.36; Purchase Invoice ACC-PINV-2026-00077 has no entry on this account
✗ Landscaping Services:Job Materials (not linked)                       USD       -138.00         0.00     138.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 2 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00023 / QuickBooks Invoice 70 ERPNext 0.00, QuickBooks -108.00; Sales Invoice ACC-SINV-2026-00023 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00016 / QuickBooks Invoice 39 ERPNext 0.00, QuickBooks -30.00; Sales Invoice ACC-SINV-2026-00016 has no entry on this account
✗ Landscaping Services:Labor:Install (not linked)                       USD       -250.00         0.00     250.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks -250.00; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
✗ Landscaping Services:Labor:Mainten (not linked)                       USD        -50.00         0.00      50.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00024 / QuickBooks Invoice 71 ERPNext 0.00, QuickBooks -50.00; Sales Invoice ACC-SINV-2026-00024 has no entry on this account
✓ Legal & Professional Fees          Legal & Professional Fees - UTC    USD         75.00        75.00       0.00
✓ Legal & Professional Fees:Accounti Accounting - UTC                   USD        640.00       640.00       0.00
✓ Legal & Professional Fees:Bookkeep Bookkeeper - UTC                   USD         55.00        55.00       0.00
✓ Legal & Professional Fees:Lawyer   Lawyer - UTC                       USD        400.00       400.00       0.00
✓ Loan Payable                       Loan Payable - UTC                 USD      -4000.00     -4000.00       0.00
✗ Maintenance and Repair             (not linked)                       USD        185.00         0.00    -185.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00094 / QuickBooks Check 133 ERPNext 0.00, QuickBooks 185.00; Purchase Invoice ACC-PINV-2026-00094 has no entry on this account
✓ Maintenance and Repair:Equipment R Equipment Repairs - UTC            USD        755.00       755.00       0.00
✓ Mastercard                         Mastercard - UTC                   USD       -123.36      -123.36       0.00
✓ Meals and Entertainment            Meals and Entertainment - UTC      USD         84.49        84.49       0.00
✓ Miscellaneous                      Miscellaneous - UTC                USD       2916.00      2916.00       0.00
✓ Notes Payable                      Notes Payable - UTC                USD     -25000.00    -25000.00       0.00
✓ Office Expenses                    Office Expenses - UTC              USD        112.30       112.30       0.00
✗ Opening Balance Equity             Capital Stock - UTC, Opening Balan USD       9337.50      9905.00     567.50
      cause: opening balances / earlier years' profit: compare the opening entries and the Period Closing Voucher
      cause: 4 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      QuickBooks only: QuickBooks Inventory Adjust 113 ERPNext 0.00, QuickBooks -375.00; not in ERPNext (not pulled yet)
      QuickBooks only: QuickBooks Inventory Adjust 110 ERPNext 0.00, QuickBooks -160.00; not in ERPNext (not pulled yet)
      QuickBooks only: QuickBooks Inventory Adjust 112 ERPNext 0.00, QuickBooks -25.00; not in ERPNext (not pulled yet)
      QuickBooks only: QuickBooks Inventory Adjust 111 ERPNext 0.00, QuickBooks -7.50; not in ERPNext (not pulled yet)
✗ Pest Control Services              (not linked)                       USD       -110.00         0.00     110.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 8 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00091 / QuickBooks Credit Memo 73 ERPNext 0.00, QuickBooks 100.00; Sales Invoice ACC-SINV-2026-00091 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00270 / QuickBooks Sales Receipt 38 ERPNext 0.00, QuickBooks -87.50; Sales Invoice ACC-SINV-2026-00270 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00276 / QuickBooks Refund 66 ERPNext 0.00, QuickBooks 87.50; Sales Invoice ACC-SINV-2026-00276 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00022 / QuickBooks Invoice 69 ERPNext 0.00, QuickBooks -70.00; Sales Invoice ACC-SINV-2026-00022 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00026 / QuickBooks Invoice 10 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00026 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00005 / QuickBooks Invoice 95 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00005 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00024 / QuickBooks Invoice 71 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00024 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00025 / QuickBooks Invoice 75 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00025 has no entry on this account
✓ Rent or Lease                      Rent or Lease - UTC                USD       1830.00      1830.00       0.00
✗ Sales                              Sales - UTC                        USD       -160.00    -36852.72  -36692.72
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 242 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00011 ERPNext -2194.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 12)
      ERPNext only: Sales Invoice ACC-SINV-2026-00287 ERPNext -2000.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 1068)
      ERPNext only: Sales Invoice ACC-SINV-2026-00289 ERPNext 1000.00, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 1071)
      ERPNext only: Sales Invoice ACC-SINV-2026-00018 ERPNext -954.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 49)
      ERPNext only: Sales Invoice ACC-SINV-2026-00015 ERPNext -750.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 16)
      ERPNext only: Sales Invoice ACC-SINV-2026-00138 ERPNext -582.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 103)
      ERPNext only: Sales Invoice ACC-SINV-2026-00045 ERPNext -530.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 249)
      ERPNext only: Sales Invoice ACC-SINV-2026-00033 ERPNext -495.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 201)
      ERPNext only: Sales Invoice ACC-SINV-2026-00139 ERPNext -477.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 129)
      ERPNext only: Sales Invoice ACC-SINV-2026-00079 ERPNext -450.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 393)
✗ Sales of Product Income            (not linked)                       USD     -24497.75         0.00   24497.75
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 189 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00287 / QuickBooks Invoice 1068 ERPNext 0.00, QuickBooks -2000.00; Sales Invoice ACC-SINV-2026-00287 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00289 / QuickBooks Credit Memo 1071 ERPNext 0.00, QuickBooks 1000.00; Sales Invoice ACC-SINV-2026-00289 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00351-2 / QuickBooks Invoice 1279 ERPNext 0.00, QuickBooks -390.00; Sales Invoice ACC-SINV-2026-00351-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00036 / QuickBooks Invoice 222 ERPNext 0.00, QuickBooks -360.00; Sales Invoice ACC-SINV-2026-00036 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00045 / QuickBooks Invoice 249 ERPNext 0.00, QuickBooks -360.00; Sales Invoice ACC-SINV-2026-00045 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00040 / QuickBooks Invoice 232 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00040 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00132 / QuickBooks Invoice 193 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00132 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00128 / QuickBooks Invoice 177 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00128 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00052 / QuickBooks Invoice 281 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00052 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00049 / QuickBooks Invoice 268 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00049 has no entry on this account
✓ Savings                            Savings - UTC                      USD       1164.00      1164.00       0.00
✗ Services                           Services - UTC                     USD      -1621.75         0.00    1621.75
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 7 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00011 / QuickBooks Invoice 12 ERPNext 0.00, QuickBooks -400.00; Sales Invoice ACC-SINV-2026-00011 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00063 / QuickBooks Invoice 332 ERPNext 0.00, QuickBooks -261.60; Sales Invoice ACC-SINV-2026-00063 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00082 / QuickBooks Invoice 402 ERPNext 0.00, QuickBooks -261.60; Sales Invoice ACC-SINV-2026-00082 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00033 / QuickBooks Invoice 201 ERPNext 0.00, QuickBooks -255.00; Sales Invoice ACC-SINV-2026-00033 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00044 / QuickBooks Invoice 248 ERPNext 0.00, QuickBooks -170.00; Sales Invoice ACC-SINV-2026-00044 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00045 / QuickBooks Invoice 249 ERPNext 0.00, QuickBooks -170.00; Sales Invoice ACC-SINV-2026-00045 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00017 / QuickBooks Invoice 27 ERPNext 0.00, QuickBooks -103.55; Sales Invoice ACC-SINV-2026-00017 has no entry on this account
✓ Truck:Depreciation                 Capital Equipments - UTC, Deprecia USD        300.00       300.00       0.00
✓ Truck:Original Cost                Electronic Equipments - UTC, Origi USD      13795.00     13795.00       0.00
✓ Undeposited Funds                  Cash - UTC                         USD       7822.50      7822.50       0.00
✓ Utilities                          Utilities - UTC                    USD        140.00       140.00       0.00
✓ Utilities:Gas and Electric         Gas and Electric - UTC             USD        200.53       200.53       0.00
✓ Utilities:Telephone                Telephone - UTC                    USD        220.36       220.36       0.00
✓ Visa                               Visa - UTC                         USD       -746.40      -746.40       0.00
✓ Write Off                          Write Off - UTC                    USD        215.00       215.00       0.00
✗ (not linked)                       AZ - Tucson City - UTC             USD          0.00        -8.44      -8.44
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00004 ERPNext -8.44, QuickBooks 0.00; in QuickBooks on another account (Invoice 93)
✗ (not linked)                       AZ State tax - UTC                 USD          0.00       -29.96     -29.96
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00004 ERPNext -29.96, QuickBooks 0.00; in QuickBooks on another account (Invoice 93)
✗ (not linked)                       California - UTC                   USD          0.00     -1290.94   -1290.94
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 61 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00011 ERPNext -175.52, QuickBooks 0.00; in QuickBooks on another account (Invoice 12)
      ERPNext only: Sales Invoice ACC-SINV-2026-00045 ERPNext -56.98, QuickBooks 0.00; in QuickBooks on another account (Invoice 249)
      ERPNext only: Sales Invoice ACC-SINV-2026-00138 ERPNext -46.60, QuickBooks 0.00; in QuickBooks on another account (Invoice 103)
      ERPNext only: Sales Invoice ACC-SINV-2026-00007 ERPNext -34.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 67)
      ERPNext only: Sales Invoice ACC-SINV-2026-00078 ERPNext -32.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 391)
      ERPNext only: Sales Invoice ACC-SINV-2026-00079 ERPNext -32.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 393)
      ERPNext only: Sales Invoice ACC-SINV-2026-00006 ERPNext -30.72, QuickBooks 0.00; in QuickBooks on another account (Invoice 99)
      ERPNext only: Sales Invoice ACC-SINV-2026-00013 ERPNext -26.82, QuickBooks 0.00; in QuickBooks on another account (Invoice 130)
      ERPNext only: Sales Invoice ACC-SINV-2026-00125 ERPNext -25.58, QuickBooks 0.00; in QuickBooks on another account (Invoice 171)
      ERPNext only: Sales Invoice ACC-SINV-2026-00030 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 202)
✗ (not linked)                       California State - UTC             USD          0.00      -149.37    -149.37
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 13 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00033 ERPNext -30.93, QuickBooks 0.00; in QuickBooks on another account (Invoice 201)
      ERPNext only: Sales Invoice ACC-SINV-2026-00036 ERPNext -22.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 222)
      ERPNext only: Sales Invoice ACC-SINV-2026-00351-2 ERPNext -21.39, QuickBooks 0.00; in QuickBooks on another account (Invoice 1279)
      ERPNext only: Sales Invoice ACC-SINV-2026-00347-2 ERPNext -17.56, QuickBooks 0.00; in QuickBooks on another account (Invoice 1272)
      ERPNext only: Sales Invoice ACC-SINV-2026-00037 ERPNext -15.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 223)
      ERPNext only: Sales Invoice ACC-SINV-2026-00349-1 ERPNext -13.12, QuickBooks 0.00; in QuickBooks on another account (Invoice 1276)
      ERPNext only: Sales Invoice ACC-SINV-2026-00350 ERPNext -13.12, QuickBooks 0.00; in QuickBooks on another account (Invoice 1278)
      ERPNext only: Sales Invoice ACC-SINV-2026-00044 ERPNext -10.63, QuickBooks 0.00; in QuickBooks on another account (Invoice 248)
      ERPNext only: Sales Invoice ACC-SINV-2026-00032 ERPNext -7.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 210)
      ERPNext only: Sales Invoice ACC-SINV-2026-00092 ERPNext 7.50, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 257)
✗ (not linked)                       California, Alameda County Distric USD          0.00       -50.68     -50.68
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 10 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00033 ERPNext -14.85, QuickBooks 0.00; in QuickBooks on another account (Invoice 201)
      ERPNext only: Sales Invoice ACC-SINV-2026-00036 ERPNext -10.80, QuickBooks 0.00; in QuickBooks on another account (Invoice 222)
      ERPNext only: Sales Invoice ACC-SINV-2026-00351-2 ERPNext -10.27, QuickBooks 0.00; in QuickBooks on another account (Invoice 1279)
      ERPNext only: Sales Invoice ACC-SINV-2026-00037 ERPNext -7.20, QuickBooks 0.00; in QuickBooks on another account (Invoice 223)
      ERPNext only: Sales Invoice ACC-SINV-2026-00044 ERPNext -5.10, QuickBooks 0.00; in QuickBooks on another account (Invoice 248)
      ERPNext only: Sales Invoice ACC-SINV-2026-00032 ERPNext -3.60, QuickBooks 0.00; in QuickBooks on another account (Invoice 210)
      ERPNext only: Sales Invoice ACC-SINV-2026-00092 ERPNext 3.60, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 257)
      ERPNext only: Sales Invoice ACC-SINV-2026-00317 ERPNext -2.46, QuickBooks 0.00; in QuickBooks on another account (Invoice 1160)
      ERPNext only: Sales Invoice ACC-SINV-2026-00326 ERPNext -1.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 1194)
      ERPNext only: Sales Invoice ACC-SINV-2026-00327 ERPNext 1.50, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 1195)
✗ (not linked)                       California, Contra Costa County -  USD          0.00       -23.91     -23.91
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 13 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00033 ERPNext -4.95, QuickBooks 0.00; in QuickBooks on another account (Invoice 201)
      ERPNext only: Sales Invoice ACC-SINV-2026-00036 ERPNext -3.60, QuickBooks 0.00; in QuickBooks on another account (Invoice 222)
      ERPNext only: Sales Invoice ACC-SINV-2026-00351-2 ERPNext -3.43, QuickBooks 0.00; in QuickBooks on another account (Invoice 1279)
      ERPNext only: Sales Invoice ACC-SINV-2026-00347-2 ERPNext -2.81, QuickBooks 0.00; in QuickBooks on another account (Invoice 1272)
      ERPNext only: Sales Invoice ACC-SINV-2026-00037 ERPNext -2.40, QuickBooks 0.00; in QuickBooks on another account (Invoice 223)
      ERPNext only: Sales Invoice ACC-SINV-2026-00349-1 ERPNext -2.10, QuickBooks 0.00; in QuickBooks on another account (Invoice 1276)
      ERPNext only: Sales Invoice ACC-SINV-2026-00350 ERPNext -2.10, QuickBooks 0.00; in QuickBooks on another account (Invoice 1278)
      ERPNext only: Sales Invoice ACC-SINV-2026-00044 ERPNext -1.70, QuickBooks 0.00; in QuickBooks on another account (Invoice 248)
      ERPNext only: Sales Invoice ACC-SINV-2026-00032 ERPNext -1.20, QuickBooks 0.00; in QuickBooks on another account (Invoice 210)
      ERPNext only: Sales Invoice ACC-SINV-2026-00092 ERPNext 1.20, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 257)
✗ (not linked)                       California, Contra Costa County Di USD          0.00       -10.51     -10.51
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 3 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00347-2 ERPNext -4.21, QuickBooks 0.00; in QuickBooks on another account (Invoice 1272)
      ERPNext only: Sales Invoice ACC-SINV-2026-00349-1 ERPNext -3.15, QuickBooks 0.00; in QuickBooks on another account (Invoice 1276)
      ERPNext only: Sales Invoice ACC-SINV-2026-00350 ERPNext -3.15, QuickBooks 0.00; in QuickBooks on another account (Invoice 1278)
✗ (not linked)                       California, Oakland City District  USD          0.00        -8.46      -8.46
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 10 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00033 ERPNext -2.48, QuickBooks 0.00; in QuickBooks on another account (Invoice 201)
      ERPNext only: Sales Invoice ACC-SINV-2026-00036 ERPNext -1.80, QuickBooks 0.00; in QuickBooks on another account (Invoice 222)
      ERPNext only: Sales Invoice ACC-SINV-2026-00351-2 ERPNext -1.72, QuickBooks 0.00; in QuickBooks on another account (Invoice 1279)
      ERPNext only: Sales Invoice ACC-SINV-2026-00037 ERPNext -1.20, QuickBooks 0.00; in QuickBooks on another account (Invoice 223)
      ERPNext only: Sales Invoice ACC-SINV-2026-00044 ERPNext -0.85, QuickBooks 0.00; in QuickBooks on another account (Invoice 248)
      ERPNext only: Sales Invoice ACC-SINV-2026-00032 ERPNext -0.60, QuickBooks 0.00; in QuickBooks on another account (Invoice 210)
      ERPNext only: Sales Invoice ACC-SINV-2026-00092 ERPNext 0.60, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 257)
      ERPNext only: Sales Invoice ACC-SINV-2026-00317 ERPNext -0.41, QuickBooks 0.00; in QuickBooks on another account (Invoice 1160)
      ERPNext only: Sales Invoice ACC-SINV-2026-00326 ERPNext -0.25, QuickBooks 0.00; in QuickBooks on another account (Invoice 1194)
      ERPNext only: Sales Invoice ACC-SINV-2026-00327 ERPNext 0.25, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 1195)
✗ (not linked)                       California, San Pablo City Distric USD          0.00        -5.27      -5.27
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 3 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00347-2 ERPNext -2.11, QuickBooks 0.00; in QuickBooks on another account (Invoice 1272)
      ERPNext only: Sales Invoice ACC-SINV-2026-00349-1 ERPNext -1.58, QuickBooks 0.00; in QuickBooks on another account (Invoice 1276)
      ERPNext only: Sales Invoice ACC-SINV-2026-00350 ERPNext -1.58, QuickBooks 0.00; in QuickBooks on another account (Invoice 1278)
✗ (not linked)                       Creditors EUR - UTC                EUR          0.00     -1080.00   -1080.00
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: foreign-currency account: compared in USD; the exchange rates of the two systems can differ
      cause: 2 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00049 ERPNext -540.00, QuickBooks 0.00; in QuickBooks on another account (Bill 333)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00065 ERPNext -540.00, QuickBooks 0.00; in QuickBooks on another account (Bill 403)
✗ (not linked)                       Decks and Patios - UTC             USD          0.00       234.04     234.04
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 3 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00014 ERPNext 103.55, QuickBooks 0.00; in QuickBooks on another account (Bill 25)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00078 ERPNext 88.09, QuickBooks 0.00; in QuickBooks on another account (Purchase 81)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00103 ERPNext 42.40, QuickBooks 0.00; in QuickBooks on another account (Purchase 143)
✗ (not linked)                       Equipment Rental - UTC             USD          0.00       112.00     112.00
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00072 ERPNext 112.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 51)
✗ (not linked)                       Exchange Gain/Loss - UTC           USD          0.00       -21.20     -21.20
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: exchange differences: each system books its own (revaluation is not sent)
      cause: 8 ERPNext document(s) not in QuickBooks (records not synced yet)
      ERPNext only: Journal Entry ACC-JV-2026-00006 ERPNext -4.00, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00015 ERPNext -4.00, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00004 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00005 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00112 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00120 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00128 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00017 ERPNext -1.20, QuickBooks 0.00; not in QuickBooks
✗ (not linked)                       Maintenance and Repair - UTC       USD          0.00       185.00     185.00
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00094 ERPNext 185.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 133)
✗ (not linked)                       Plants and Soil - UTC              USD          0.00      2417.40    2417.40
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 17 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00049 ERPNext 540.00, QuickBooks 0.00; in QuickBooks on another account (Bill 333)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00065 ERPNext 540.00, QuickBooks 0.00; in QuickBooks on another account (Bill 403)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00064 ERPNext 260.00, QuickBooks 0.00; in QuickBooks on another account (Bill 398)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00030 ERPNext 175.00, QuickBooks 0.00; in QuickBooks on another account (Bill 255)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00082 ERPNext 158.08, QuickBooks 0.00; in QuickBooks on another account (Purchase 85)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00044 ERPNext 150.00, QuickBooks 0.00; in QuickBooks on another account (Bill 315)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00066 ERPNext 150.00, QuickBooks 0.00; in QuickBooks on another account (Bill 409)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00105 ERPNext 95.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 310)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00107 ERPNext 90.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 404)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00083 ERPNext 89.09, QuickBooks 0.00; in QuickBooks on another account (Purchase 86)
✗ (not linked)                       ST 4% - UTC                        USD          0.00         8.00       8.00
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00216 ERPNext 8.00, QuickBooks 0.00; in QuickBooks on another account (Bill 1067)
✗ (not linked)                       ST 6% - UTC                        USD          0.00       -46.50     -46.50
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 11 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00287 ERPNext -120.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 1068)
      ERPNext only: Sales Invoice ACC-SINV-2026-00289 ERPNext 60.00, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 1071)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00211 ERPNext 18.00, QuickBooks 0.00; in QuickBooks on another account (Bill 1031)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00210 ERPNext 12.00, QuickBooks 0.00; in QuickBooks on another account (Bill 1028)
      ERPNext only: Sales Invoice ACC-SINV-2026-00285 ERPNext -12.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 1048)
      ERPNext only: Sales Invoice ACC-SINV-2026-00286 ERPNext -12.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 1053)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00208 ERPNext 4.50, QuickBooks 0.00; in QuickBooks on another account (Bill 1024)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00215 ERPNext 2.40, QuickBooks 0.00; in QuickBooks on another account (Bill 1044)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00213 ERPNext 1.20, QuickBooks 0.00; in QuickBooks on another account (Bill 1037)
      ERPNext only: Sales Invoice ACC-SINV-2026-00340 ERPNext -1.20, QuickBooks 0.00; in QuickBooks on another account (Invoice 1260)
✗ (not linked)                       ST 8.25% - UTC                     USD          0.00      -281.90    -281.90
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 12 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00100-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 436)
      ERPNext only: Sales Invoice ACC-SINV-2026-00107-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 448)
      ERPNext only: Sales Invoice ACC-SINV-2026-00140-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 517)
      ERPNext only: Sales Invoice ACC-SINV-2026-00161-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 596)
      ERPNext only: Sales Invoice ACC-SINV-2026-00195-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 717)
      ERPNext only: Sales Invoice ACC-SINV-2026-00198-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 724)
      ERPNext only: Sales Invoice ACC-SINV-2026-00201-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 733)
      ERPNext only: Sales Invoice ACC-SINV-2026-00206-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 748)
      ERPNext only: Sales Invoice ACC-SINV-2026-00211-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 760)
      ERPNext only: Sales Invoice ACC-SINV-2026-00256-1 ERPNext -24.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 909)
✗ (not linked)                       Sprinklers and Drip Systems - UTC  USD          0.00       215.66     215.66
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00079 ERPNext 215.66, QuickBooks 0.00; in QuickBooks on another account (Purchase 83)
✗ (not linked)                       Stock Received But Not Billed - UT USD          0.00       433.75     433.75
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: stock / cost of goods sold: owned by ERPNext, not synced (go-live runbook 2.6)
      cause: 2 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00089 ERPNext 228.75, QuickBooks 0.00; in QuickBooks on another account (Purchase 115)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00015 ERPNext 205.00, QuickBooks 0.00; in QuickBooks on another account (Bill 126)
✗ (not linked)                       TX - California - UTC              USD          0.00        -8.25      -8.25
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00123 ERPNext -8.25, QuickBooks 0.00; in QuickBooks on another account (Invoice 168)

Trial Balance: 33 match, 48 mismatch

{"kind": "Trial Balance", "period": ["2026-01-01", "2026-12-23"], "match": 33, "mismatch": 48}
```

## Appendix B: Profit and Loss output

```text
=== Profit and Loss (2026-01-01 to 2026-12-23, USD; QuickBooks vs ERPNext GL)
  QuickBooks account                 ERPNext account(s)                 Ccy    QuickBooks      ERPNext       Diff
✓ Advertising                        Advertising - UTC                  USD         54.86        54.86       0.00
✓ Automobile                         Automobile - UTC                   USD        179.36       179.36       0.00
✓ Automobile:Fuel                    Fuel - UTC                         USD        355.41       355.41       0.00
✗ Cost of Goods Sold                 Cost of Goods Sold - UTC           USD       8788.10      8336.40    -451.70
      cause: stock / cost of goods sold: owned by ERPNext, not synced (go-live runbook 2.6)
      cause: 3 QuickBooks transaction(s) booked on another account in ERPNext
      cause: 7 document(s) with a different amount
      Different amount: Purchase Invoice ACC-PINV-2026-00211 / QuickBooks Bill 1031 ERPNext 300.00, QuickBooks 318.00
      Different amount: Purchase Invoice ACC-PINV-2026-00210 / QuickBooks Bill 1028 ERPNext 200.00, QuickBooks 212.00
      Different amount: Purchase Invoice ACC-PINV-2026-00216 / QuickBooks Bill 1067 ERPNext 200.00, QuickBooks 208.00
      QuickBooks only: Sales Invoice ACC-SINV-2026-00010 / QuickBooks Invoice 119 ERPNext 0.00, QuickBooks 135.00; Sales Invoice ACC-SINV-2026-00010 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00013 / QuickBooks Invoice 130 ERPNext 0.00, QuickBooks 135.00; Sales Invoice ACC-SINV-2026-00013 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00139 / QuickBooks Invoice 129 ERPNext 0.00, QuickBooks 135.00; Sales Invoice ACC-SINV-2026-00139 has no entry on this account
      Different amount: Purchase Invoice ACC-PINV-2026-00208 / QuickBooks Bill 1024 ERPNext 75.00, QuickBooks 79.50
      Different amount: Purchase Invoice ACC-PINV-2026-00215 / QuickBooks Bill 1044 ERPNext 40.00, QuickBooks 42.40
      Different amount: Purchase Invoice ACC-PINV-2026-00213 / QuickBooks Bill 1037 ERPNext 20.00, QuickBooks 21.20
      Different amount: Purchase Invoice ACC-PINV-2026-00214 / QuickBooks Bill 1042 ERPNext 10.00, QuickBooks 10.60
✗ Design income                      (not linked)                       USD      -3045.00         0.00    3045.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 21 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00015 / QuickBooks Invoice 16 ERPNext 0.00, QuickBooks -750.00; Sales Invoice ACC-SINV-2026-00015 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00029 / QuickBooks Invoice 34 ERPNext 0.00, QuickBooks -375.00; Sales Invoice ACC-SINV-2026-00029 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00272 / QuickBooks Sales Receipt 11 ERPNext 0.00, QuickBooks -337.50; Sales Invoice ACC-SINV-2026-00272 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00138 / QuickBooks Invoice 103 ERPNext 0.00, QuickBooks -262.50; Sales Invoice ACC-SINV-2026-00138 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00273 / QuickBooks Sales Receipt 17 ERPNext 0.00, QuickBooks -225.00; Sales Invoice ACC-SINV-2026-00273 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00295-1 / QuickBooks Invoice 1080 ERPNext 0.00, QuickBooks -120.00; Sales Invoice ACC-SINV-2026-00295-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00079 / QuickBooks Invoice 393 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00079 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00078 / QuickBooks Invoice 391 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00078 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00335 / QuickBooks Sales Receipt 1212 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00335 has no entry on this account
✗ Discounts given                    (not linked)                       USD        500.68         0.00    -500.68
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 17 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00349-1 / QuickBooks Invoice 1276 ERPNext 0.00, QuickBooks 105.00; Sales Invoice ACC-SINV-2026-00349-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks 50.25; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00351-2 / QuickBooks Invoice 1279 ERPNext 0.00, QuickBooks 50.00; Sales Invoice ACC-SINV-2026-00351-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00348-3 / QuickBooks Invoice 1274 ERPNext 0.00, QuickBooks 40.00; Sales Invoice ACC-SINV-2026-00348-3 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00016 / QuickBooks Invoice 39 ERPNext 0.00, QuickBooks 30.50; Sales Invoice ACC-SINV-2026-00016 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00350 / QuickBooks Invoice 1278 ERPNext 0.00, QuickBooks 30.00; Sales Invoice ACC-SINV-2026-00350 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00299-1 / QuickBooks Invoice 1109 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00299-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00338 / QuickBooks Invoice 1229 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00338 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00347-2 / QuickBooks Invoice 1272 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00347-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00346-1 / QuickBooks Invoice 1270 ERPNext 0.00, QuickBooks 20.00; Sales Invoice ACC-SINV-2026-00346-1 has no entry on this account
✗ Equipment Rental                   (not linked)                       USD        112.00         0.00    -112.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00072 / QuickBooks Expense 51 ERPNext 0.00, QuickBooks 112.00; Purchase Invoice ACC-PINV-2026-00072 has no entry on this account
✗ Exchange Gain or Loss              (not linked)                       USD        -21.20         0.00      21.20
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: exchange differences: each system books its own (revaluation is not sent)
      cause: 8 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Payment Entry ACC-PAY-2026-00031 / QuickBooks Payment 430 ERPNext 0.00, QuickBooks -4.00; Payment Entry ACC-PAY-2026-00031 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00051 / QuickBooks Payment 444 ERPNext 0.00, QuickBooks -4.00; Payment Entry ACC-PAY-2026-00051 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00026 / QuickBooks Payment 331 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00026 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00030 / QuickBooks Payment 401 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00030 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00222 / QuickBooks Payment 1144 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00222 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00239 / QuickBooks Payment 1200 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00239 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00254-1 / QuickBooks Payment 1267 ERPNext 0.00, QuickBooks -2.40; Payment Entry ACC-PAY-2026-00254-1 has no entry on this account
      QuickBooks only: Payment Entry ACC-PAY-2026-00059 / QuickBooks Payment 506 ERPNext 0.00, QuickBooks -1.20; Payment Entry ACC-PAY-2026-00059 has no entry on this account
✗ Freight and Forwarding Charges     Freight and Forwarding Charges - U USD       -303.20      -202.55     100.65
      cause: 6 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00298-1 / QuickBooks Invoice 1106 ERPNext 0.00, QuickBooks -25.65; Sales Invoice ACC-SINV-2026-00298-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00299-1 / QuickBooks Invoice 1109 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00299-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00330-1 / QuickBooks Invoice 1202 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00330-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00338 / QuickBooks Invoice 1229 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00338 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00318-1 / QuickBooks Invoice 1161 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00318-1 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00345-1 / QuickBooks Invoice 1268 ERPNext 0.00, QuickBooks -15.00; Sales Invoice ACC-SINV-2026-00345-1 has no entry on this account
✓ Insurance                          Insurance - UTC                    USD        241.23       241.23       0.00
✓ Job Expenses                       Job Expenses - UTC                 USD        155.07       155.07       0.00
✗ Job Expenses:Job Materials:Decks a (not linked)                       USD        234.04         0.00    -234.04
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 3 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00014 / QuickBooks Bill 25 ERPNext 0.00, QuickBooks 103.55; Purchase Invoice ACC-PINV-2026-00014 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00078 / QuickBooks Expense 81 ERPNext 0.00, QuickBooks 88.09; Purchase Invoice ACC-PINV-2026-00078 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00103 / QuickBooks Credit Card Expense 143 ERPNext 0.00, QuickBooks 42.40; Purchase Invoice ACC-PINV-2026-00103 has no entry on this account
✗ Job Expenses:Job Materials:Plants  (not linked)                       USD       2338.12         0.00   -2338.12
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 15 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00049 / QuickBooks Bill 333 ERPNext 0.00, QuickBooks 540.00; Purchase Invoice ACC-PINV-2026-00049 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00065 / QuickBooks Bill 403 ERPNext 0.00, QuickBooks 540.00; Purchase Invoice ACC-PINV-2026-00065 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00064 / QuickBooks Bill 398 ERPNext 0.00, QuickBooks 260.00; Purchase Invoice ACC-PINV-2026-00064 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00030 / QuickBooks Bill 255 ERPNext 0.00, QuickBooks 175.00; Purchase Invoice ACC-PINV-2026-00030 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00082 / QuickBooks Expense 85 ERPNext 0.00, QuickBooks 158.08; Purchase Invoice ACC-PINV-2026-00082 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00044 / QuickBooks Bill 315 ERPNext 0.00, QuickBooks 150.00; Purchase Invoice ACC-PINV-2026-00044 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00066 / QuickBooks Bill 409 ERPNext 0.00, QuickBooks 150.00; Purchase Invoice ACC-PINV-2026-00066 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00105 / QuickBooks Expense 310 ERPNext 0.00, QuickBooks 95.00; Purchase Invoice ACC-PINV-2026-00105 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00107 / QuickBooks Expense 404 ERPNext 0.00, QuickBooks 90.00; Purchase Invoice ACC-PINV-2026-00107 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00083 / QuickBooks Expense 86 ERPNext 0.00, QuickBooks 89.09; Purchase Invoice ACC-PINV-2026-00083 has no entry on this account
✗ Job Expenses:Job Materials:Sprinkl (not linked)                       USD        215.66         0.00    -215.66
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00079 / QuickBooks Expense 83 ERPNext 0.00, QuickBooks 215.66; Purchase Invoice ACC-PINV-2026-00079 has no entry on this account
✗ Landscaping Services               (not linked)                       USD      -2777.50         0.00    2777.50
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 1 QuickBooks transaction(s) not in ERPNext (records not pulled yet)
      cause: 29 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00151 / QuickBooks Invoice 157 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00151 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00134 / QuickBooks Credit Memo 163 ERPNext 0.00, QuickBooks 300.00; Sales Invoice ACC-SINV-2026-00134 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00079 / QuickBooks Invoice 393 ERPNext 0.00, QuickBooks -200.00; Sales Invoice ACC-SINV-2026-00079 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00078 / QuickBooks Invoice 391 ERPNext 0.00, QuickBooks -200.00; Sales Invoice ACC-SINV-2026-00078 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00150 / QuickBooks Invoice 146 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00150 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00014 / QuickBooks Invoice 153 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00014 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00137 / QuickBooks Invoice 155 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00137 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00125 / QuickBooks Invoice 171 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00125 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00152 / QuickBooks Invoice 166 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00152 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00124 / QuickBooks Invoice 170 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00124 has no entry on this account
✗ Landscaping Services:Job Materials (not linked)                       USD      -2246.50         0.00    2246.50
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 10 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks -455.00; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00004 / QuickBooks Invoice 93 ERPNext 0.00, QuickBooks -422.00; Sales Invoice ACC-SINV-2026-00004 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00138 / QuickBooks Invoice 103 ERPNext 0.00, QuickBooks -320.00; Sales Invoice ACC-SINV-2026-00138 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00012 / QuickBooks Invoice 96 ERPNext 0.00, QuickBooks -275.00; Sales Invoice ACC-SINV-2026-00012 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00007 / QuickBooks Invoice 67 ERPNext 0.00, QuickBooks -275.00; Sales Invoice ACC-SINV-2026-00007 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00016 / QuickBooks Invoice 39 ERPNext 0.00, QuickBooks -275.00; Sales Invoice ACC-SINV-2026-00016 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00006 / QuickBooks Invoice 99 ERPNext 0.00, QuickBooks -84.00; Sales Invoice ACC-SINV-2026-00006 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00023 / QuickBooks Invoice 70 ERPNext 0.00, QuickBooks -48.00; Sales Invoice ACC-SINV-2026-00023 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00013 / QuickBooks Invoice 130 ERPNext 0.00, QuickBooks -47.50; Sales Invoice ACC-SINV-2026-00013 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00008 / QuickBooks Invoice 106 ERPNext 0.00, QuickBooks -45.00; Sales Invoice ACC-SINV-2026-00008 has no entry on this account
✗ Landscaping Services:Job Materials (not linked)                       USD      -2351.97         0.00    2351.97
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 7 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00011 / QuickBooks Invoice 12 ERPNext 0.00, QuickBooks -1750.00; Sales Invoice ACC-SINV-2026-00011 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00006 / QuickBooks Invoice 99 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00006 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00007 / QuickBooks Invoice 67 ERPNext 0.00, QuickBooks -150.00; Sales Invoice ACC-SINV-2026-00007 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00005 / QuickBooks Invoice 95 ERPNext 0.00, QuickBooks -131.25; Sales Invoice ACC-SINV-2026-00005 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00139 / QuickBooks Invoice 129 ERPNext 0.00, QuickBooks -100.00; Sales Invoice ACC-SINV-2026-00139 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00086 / QuickBooks Expense 88 ERPNext 0.00, QuickBooks 54.92; Purchase Invoice ACC-PINV-2026-00086 has no entry on this account
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00077 / QuickBooks Expense 80 ERPNext 0.00, QuickBooks 24.36; Purchase Invoice ACC-PINV-2026-00077 has no entry on this account
✗ Landscaping Services:Job Materials (not linked)                       USD       -138.00         0.00     138.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 2 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00023 / QuickBooks Invoice 70 ERPNext 0.00, QuickBooks -108.00; Sales Invoice ACC-SINV-2026-00023 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00016 / QuickBooks Invoice 39 ERPNext 0.00, QuickBooks -30.00; Sales Invoice ACC-SINV-2026-00016 has no entry on this account
✗ Landscaping Services:Labor:Install (not linked)                       USD       -250.00         0.00     250.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00018 / QuickBooks Invoice 49 ERPNext 0.00, QuickBooks -250.00; Sales Invoice ACC-SINV-2026-00018 has no entry on this account
✗ Landscaping Services:Labor:Mainten (not linked)                       USD        -50.00         0.00      50.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00024 / QuickBooks Invoice 71 ERPNext 0.00, QuickBooks -50.00; Sales Invoice ACC-SINV-2026-00024 has no entry on this account
✓ Legal & Professional Fees          Legal & Professional Fees - UTC    USD         75.00        75.00       0.00
✓ Legal & Professional Fees:Accounti Accounting - UTC                   USD        640.00       640.00       0.00
✓ Legal & Professional Fees:Bookkeep Bookkeeper - UTC                   USD         55.00        55.00       0.00
✓ Legal & Professional Fees:Lawyer   Lawyer - UTC                       USD        400.00       400.00       0.00
✗ Maintenance and Repair             (not linked)                       USD        185.00         0.00    -185.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: 1 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Purchase Invoice ACC-PINV-2026-00094 / QuickBooks Check 133 ERPNext 0.00, QuickBooks 185.00; Purchase Invoice ACC-PINV-2026-00094 has no entry on this account
✓ Maintenance and Repair:Equipment R Equipment Repairs - UTC            USD        755.00       755.00       0.00
✓ Meals and Entertainment            Meals and Entertainment - UTC      USD         84.49        84.49       0.00
✓ Miscellaneous                      Miscellaneous - UTC                USD       2916.00      2916.00       0.00
✓ Office Expenses                    Office Expenses - UTC              USD        112.30       112.30       0.00
✗ Pest Control Services              (not linked)                       USD       -110.00         0.00     110.00
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 8 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00091 / QuickBooks Credit Memo 73 ERPNext 0.00, QuickBooks 100.00; Sales Invoice ACC-SINV-2026-00091 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00276 / QuickBooks Refund 66 ERPNext 0.00, QuickBooks 87.50; Sales Invoice ACC-SINV-2026-00276 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00270 / QuickBooks Sales Receipt 38 ERPNext 0.00, QuickBooks -87.50; Sales Invoice ACC-SINV-2026-00270 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00022 / QuickBooks Invoice 69 ERPNext 0.00, QuickBooks -70.00; Sales Invoice ACC-SINV-2026-00022 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00005 / QuickBooks Invoice 95 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00005 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00026 / QuickBooks Invoice 10 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00026 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00025 / QuickBooks Invoice 75 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00025 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00024 / QuickBooks Invoice 71 ERPNext 0.00, QuickBooks -35.00; Sales Invoice ACC-SINV-2026-00024 has no entry on this account
✓ Rent or Lease                      Rent or Lease - UTC                USD       1830.00      1830.00       0.00
✗ Sales                              Sales - UTC                        USD       -160.00    -36852.72  -36692.72
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 242 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Sales Invoice ACC-SINV-2026-00011 ERPNext -2194.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 12)
      ERPNext only: Sales Invoice ACC-SINV-2026-00287 ERPNext -2000.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 1068)
      ERPNext only: Sales Invoice ACC-SINV-2026-00289 ERPNext 1000.00, QuickBooks 0.00; in QuickBooks on another account (CreditMemo 1071)
      ERPNext only: Sales Invoice ACC-SINV-2026-00018 ERPNext -954.75, QuickBooks 0.00; in QuickBooks on another account (Invoice 49)
      ERPNext only: Sales Invoice ACC-SINV-2026-00015 ERPNext -750.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 16)
      ERPNext only: Sales Invoice ACC-SINV-2026-00138 ERPNext -582.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 103)
      ERPNext only: Sales Invoice ACC-SINV-2026-00045 ERPNext -530.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 249)
      ERPNext only: Sales Invoice ACC-SINV-2026-00033 ERPNext -495.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 201)
      ERPNext only: Sales Invoice ACC-SINV-2026-00139 ERPNext -477.50, QuickBooks 0.00; in QuickBooks on another account (Invoice 129)
      ERPNext only: Sales Invoice ACC-SINV-2026-00079 ERPNext -450.00, QuickBooks 0.00; in QuickBooks on another account (Invoice 393)
✗ Sales of Product Income            (not linked)                       USD     -24497.75         0.00   24497.75
      cause: QuickBooks account not linked to ERPNext (unmapped): add an Account Link
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 189 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00287 / QuickBooks Invoice 1068 ERPNext 0.00, QuickBooks -2000.00; Sales Invoice ACC-SINV-2026-00287 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00289 / QuickBooks Credit Memo 1071 ERPNext 0.00, QuickBooks 1000.00; Sales Invoice ACC-SINV-2026-00289 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00351-2 / QuickBooks Invoice 1279 ERPNext 0.00, QuickBooks -390.00; Sales Invoice ACC-SINV-2026-00351-2 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00036 / QuickBooks Invoice 222 ERPNext 0.00, QuickBooks -360.00; Sales Invoice ACC-SINV-2026-00036 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00045 / QuickBooks Invoice 249 ERPNext 0.00, QuickBooks -360.00; Sales Invoice ACC-SINV-2026-00045 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00052 / QuickBooks Invoice 281 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00052 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00128 / QuickBooks Invoice 177 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00128 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00130 / QuickBooks Invoice 182 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00130 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00047 / QuickBooks Invoice 259 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00047 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00132 / QuickBooks Invoice 193 ERPNext 0.00, QuickBooks -300.00; Sales Invoice ACC-SINV-2026-00132 has no entry on this account
✗ Services                           Services - UTC                     USD      -1621.75         0.00    1621.75
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold
      cause: 7 QuickBooks transaction(s) booked on another account in ERPNext
      QuickBooks only: Sales Invoice ACC-SINV-2026-00011 / QuickBooks Invoice 12 ERPNext 0.00, QuickBooks -400.00; Sales Invoice ACC-SINV-2026-00011 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00082 / QuickBooks Invoice 402 ERPNext 0.00, QuickBooks -261.60; Sales Invoice ACC-SINV-2026-00082 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00063 / QuickBooks Invoice 332 ERPNext 0.00, QuickBooks -261.60; Sales Invoice ACC-SINV-2026-00063 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00033 / QuickBooks Invoice 201 ERPNext 0.00, QuickBooks -255.00; Sales Invoice ACC-SINV-2026-00033 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00044 / QuickBooks Invoice 248 ERPNext 0.00, QuickBooks -170.00; Sales Invoice ACC-SINV-2026-00044 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00045 / QuickBooks Invoice 249 ERPNext 0.00, QuickBooks -170.00; Sales Invoice ACC-SINV-2026-00045 has no entry on this account
      QuickBooks only: Sales Invoice ACC-SINV-2026-00017 / QuickBooks Invoice 27 ERPNext 0.00, QuickBooks -103.55; Sales Invoice ACC-SINV-2026-00017 has no entry on this account
✗ Truck:Depreciation                 Capital Equipments - UTC, Deprecia USD          0.00       300.00     300.00
      cause: linked across statements: a Profit and Loss account on one side, a Balance Sheet account on the other; check the Account Link (or the same-name match)
✓ Utilities                          Utilities - UTC                    USD        140.00       140.00       0.00
✓ Utilities:Gas and Electric         Gas and Electric - UTC             USD        200.53       200.53       0.00
✓ Utilities:Telephone                Telephone - UTC                    USD        220.36       220.36       0.00
✓ Write Off                          Write Off - UTC                    USD        215.00       215.00       0.00
✗ (not linked)                       Decks and Patios - UTC             USD          0.00       234.04     234.04
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 3 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00014 ERPNext 103.55, QuickBooks 0.00; in QuickBooks on another account (Bill 25)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00078 ERPNext 88.09, QuickBooks 0.00; in QuickBooks on another account (Purchase 81)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00103 ERPNext 42.40, QuickBooks 0.00; in QuickBooks on another account (Purchase 143)
✗ (not linked)                       Equipment Rental - UTC             USD          0.00       112.00     112.00
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00072 ERPNext 112.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 51)
✗ (not linked)                       Exchange Gain/Loss - UTC           USD          0.00       -21.20     -21.20
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: exchange differences: each system books its own (revaluation is not sent)
      cause: 8 ERPNext document(s) not in QuickBooks (records not synced yet)
      ERPNext only: Journal Entry ACC-JV-2026-00006 ERPNext -4.00, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00015 ERPNext -4.00, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00004 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00005 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00112 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00120 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00128 ERPNext -2.40, QuickBooks 0.00; not in QuickBooks
      ERPNext only: Journal Entry ACC-JV-2026-00017 ERPNext -1.20, QuickBooks 0.00; not in QuickBooks
✗ (not linked)                       Maintenance and Repair - UTC       USD          0.00       185.00     185.00
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00094 ERPNext 185.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 133)
✗ (not linked)                       Plants and Soil - UTC              USD          0.00      2417.40    2417.40
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 17 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00049 ERPNext 540.00, QuickBooks 0.00; in QuickBooks on another account (Bill 333)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00065 ERPNext 540.00, QuickBooks 0.00; in QuickBooks on another account (Bill 403)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00064 ERPNext 260.00, QuickBooks 0.00; in QuickBooks on another account (Bill 398)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00030 ERPNext 175.00, QuickBooks 0.00; in QuickBooks on another account (Bill 255)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00082 ERPNext 158.08, QuickBooks 0.00; in QuickBooks on another account (Purchase 85)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00044 ERPNext 150.00, QuickBooks 0.00; in QuickBooks on another account (Bill 315)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00066 ERPNext 150.00, QuickBooks 0.00; in QuickBooks on another account (Bill 409)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00105 ERPNext 95.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 310)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00107 ERPNext 90.00, QuickBooks 0.00; in QuickBooks on another account (Purchase 404)
      ERPNext only: Purchase Invoice ACC-PINV-2026-00083 ERPNext 89.09, QuickBooks 0.00; in QuickBooks on another account (Purchase 86)
✗ (not linked)                       Sprinklers and Drip Systems - UTC  USD          0.00       215.66     215.66
      cause: ERPNext account not linked to QuickBooks: add it in Quickbooks Setting > Account Links
      cause: 1 ERPNext document(s) booked on another account in QuickBooks
      ERPNext only: Purchase Invoice ACC-PINV-2026-00079 ERPNext 215.66, QuickBooks 0.00; in QuickBooks on another account (Purchase 83)

Profit and Loss: 18 match, 27 mismatch

{"kind": "Profit and Loss", "period": ["2026-01-01", "2026-12-23"], "match": 18, "mismatch": 27}
```
