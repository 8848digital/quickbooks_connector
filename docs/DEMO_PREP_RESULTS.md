<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# Demo practice guide: PREP run results

The whole [demo practice guide](DEMO_PRACTICE_GUIDE.md) was run once, with run code **PREP**, before it was given to the presenter.

- **Date:** 18 Dec 2026.
- **ERPNext:** site1.local, integration-master ef3fbb9 (version 0.8.0), company US Test Co.
- **QuickBooks:** sandbox "Sandbox Company US 6941" (US, Automated Sales Tax on, automatic credits and bill payments off).

## How it was run

- **ERPNext steps** were run by a script. It made and submitted the documents with the same values as the cues.
- **QuickBooks steps** used the QuickBooks API with the same values. The QuickBooks menu paths in the guide (**+ New > …**, **More > Void**) were not clicked in PREP, so check them on the first rehearsal (P1).
- **Pulls** used the same function as **Sync now**.
- **Settings:** the script changed no setting. On site1, **Enable Auto Pull** stayed on, so the 5-minute pull sometimes brought a record in before the script pulled. The guide turns auto pull off (cue 0.3).

Cue numbers below are the guide's. Document names and QuickBooks IDs are from PREP, so each run gets new ones.

## Results

| Cue | ERPNext | QuickBooks | Result |
|---|---|---|---|
| 0.2 | Company info read (Test Connection was not clicked: it saves the settings) | Sandbox Company US 6941, US | ✓ |
| 0.4 | 10 open Sync Issues before PREP (known, older) | – | Note |
| A2–A3 | Customer Sunrise Landscaping PREP (contact Maria Lopez, maria.prep@example.com, +1 510 555 0101, 1 Broadway, Oakland CA 94607); Supplier Greenleaf Nursery PREP; Item HOSE-PREP "Garden Hose 50 ft", no stock | Not created until the first document | ✓ |
| A4 | ACC-SINV-2026-00301, 2 × 50 = 100.00, Synced | Invoice 1113, $100.00. Customer created with address, email and phone; item HOSE-PREP, type Service, description "Garden Hose 50 ft" | ✓ |
| A5 | Customer Name → Sunrise Landscaping Inc PREP; address line 1 "2 Broadway"; contact mobile +1 510 555 0199 | Renamed, BillAddr 2 Broadway, phone +1 510 555 0199 | ✓ |
| A6 | Sync Issue QBI-01895, Conflict: "…created in ERPNext, so the ERPNext version was kept and the other side overwritten. Both versions are in Details." | Email billing.prep@example.com | ✓ |
| B1 | ACC-SINV-2026-00299: net 180.00, taxes 34.35 (19.35 + freight 15.00), grand total 214.35 | Invoice 1109, $214.35: 200.00 HOSE-PREP, 15.00 "ERPNext charge - Freight and Forwarding Charges", discount 20.00, tax 19.35 | ✓ |
| B2 | ACC-PAY-2026-00211, 100, Cheque, Checking, SL-PREP-1; invoice outstanding 114.35 | Payment 1110 into Checking, applied; balance 114.35 | ✓, then bug #70 |
| B3 | ACC-PAY-2026-00212, 50, Cash - UTC, unallocated 50 | Payment 1111, unapplied 50, Undeposited Funds | ✓ |
| B4 | ACC-SINV-2026-00300, 1 × 50, advance 50 allocated, Paid | Invoice 1112, balance 0; Payment 1111 applies it | ✓ |
| B5 | ACC-SINV-2026-00302 (−50, unticked); comment "Applied to ACC-SINV-2026-00301 in QuickBooks too (CreditMemo 1114 → Invoice 1113, 50.0)."; A4 outstanding 50 | CreditMemo 1114 applied to 1113; balance 50 | ✓ |
| B6 | ACC-SINV-2026-00303 (−50, ticked); Payment Reconciliation → ACC-JV-2026-00107 (Credit Note), Synced; both 0 | CreditMemo 1116 unapplied 50, then linked by a $0 payment; both 0 | ✓ |
| B7 | UnReconcile on ACC-PAY-2026-00211-1: unallocated 100; B1 invoice 214.35 | Payment 1110 unapplied 100; balance 214.35 | ✓ (on the `-1` copies, bug #70) |
| B8 | Cancel: Voided. Amend ACC-PAY-2026-00211-2, 100 allocated; outstanding 114.35 | Payment 1110: $0, memo "cancelled in ERPNext"; after the amend 100 applied again; balance 114.35 | ✓ |
| B9 | ACC-SINV-2026-00304, POS, Cash 50, Paid | SalesReceipt 1118, Undeposited Funds | ✓ |
| C1 | ACC-PINV-2026-00220, 4 × 25, write-off 5; outstanding 95 | Vendor created; Bill 1119: 100 HOSE-PREP, −5 Write Off; balance 95 | ✓, then bug #70 (false "needs manual amend") |
| C2 | ACC-PAY-2026-00213, 95, Cheque, GL-PREP-PAY1 | BillPayment 1120, type Check, Checking; bill 0 | ✓ |
| C3 | ACC-PINV-2026-00221, 50; ACC-PAY-2026-00214 from Visa - UTC, Credit Card | Bill 1121; BillPayment 1122, type CreditCard; bill 0 | ✓ |
| C4 | ACC-PAY-2026-00215, advance 30 from Checking; ACC-PINV-2026-00222, 50, advance 30, outstanding 20 | JournalEntry 1123 (Dr A/P 30, Cr Checking 30); Bill 1124, balance 20; $0 BillPayment 1125, memo "supplier advance applied to bills" | ✓, then bug #71 |
| C5 | ACC-PAY-2026-00216, 20 from Cash - UTC on the C4 bill; Paid | JournalEntry 1126 (Dr A/P, Cr Undeposited Funds) and $0 BillPayment 1127; bill 0 | ✓, but "Synced with Warning" (bug #71) |
| C6 | ACC-PINV-2026-00223, Is Paid, Checking, 40 | Purchase 1128, type Check, Checking | ✓ |
| D1 | ACC-SINV-2026-00305, grand total 221.50, four tax rows (California State 12.50, Alameda County District 6.00, Contra Costa County 2.00, Oakland City District 1.00); customer Lakeside Gardens PREP with address | Customer 140; Invoice 1129, 2 × 100, tax 21.50, total 221.50 | ✓ |
| D2 | Account "Bank of Oakland PREP - UTC" (Bank, under Bank Accounts - UTC) created; ACC-PAY-2026-00217, 100; outstanding 121.50 | Bank account 1150040008; Payment 1130, $100.00 | ✓ |
| D3 | ACC-SINV-2026-00305-1: 332.25, outstanding 232.25; payment moved (-1); "edited in QuickBooks: amended with 1 payment(s) moved (lines, tax, total)" | Qty 3, total 332.25, balance 232.25 | ✓ |
| D4 | -1 cancelled, Voided; payment re-made as ACC-PAY-2026-00217-2, unallocated 100; both comments as in the guide | Invoice 1129 voided | ✓ |
| D5 | ACC-PINV-2026-00224, paid, Credit Card, Visa - UTC, 70; ACC-PINV-2026-00225 return −25 | Vendor 200000711; Expense 1131 (Visa, Fuel, 70); card credit 1132 (25) | ✓ |
| D6 | ACC-PINV-2026-00224 cancelled, comment "Cancelled because the expense was deleted in QuickBooks (Id 1131)." | Expense 1131 deleted | ✓ (the QuickBooks Sync Status field still says Synced) |
| E1 | ACC-JV-2026-00108, 300; push message "QuickBooks JournalEntry 1133 created" | JournalEntry 1133, Rent or Lease / Checking, 300 | ✓, but "Synced with Warning" (bug #71) |
| E2 | ACC-JV-2026-00109, EUR Petty Cash €100 @ 1.10 / Checking 110, Synced | JournalEntry 1134, EUR, rate 1.1, 100 / 100 | ✓ |
| E3 | ACC-JV-2026-00110 (45) → ACC-JV-2026-00110-1 (55), comment "Replaces ACC-JV-2026-00110: …"; then cancelled, comment "Cancelled because the journal entry was deleted in QuickBooks (Id 1135)." | JournalEntry 1135 created, edited, deleted | ✓ |
| F1 | ACC-JV-2026-00111, Bank Entry, Dr Checking - UTC 100, Cr Cash - UTC 100 | Deposit 1136 of Payment 1111 and SalesReceipt 1118 | ✓ |
| F2 | ACC-PAY-2026-00218, transfer Checking → Savings 200; ACC-PAY-2026-00219, Internal Transfer Savings → Checking 75 | Transfer 1137; Transfer 1138 | ✓ |
| F3 | ACC-SINV-2026-00306 (−50, against B4); refund ACC-PAY-2026-00220 from Checking, 50 | CreditMemo 1139; Purchase 1140 (Check, A/R line 50) and $0 Payment 1141; credit memo 0 | ✓ |
| F4 | ACC-PAY-2026-00221, Internal Transfer Checking → Visa, 100 | CreditCardPayment 1142 | ✓ |
| F5 | – | – | Not run: QuickBooks screen only |
| G1 | ACC-SINV-2026-00307, EUR 200 @ 1.1 (220.00), Debtors EUR - UTC, outstanding 80; ACC-PAY-2026-00222, 120 @ 1.12 (134.40); ACC-JV-2026-00112, Exchange Gain Or Loss, 2.40 | Customer 141 (EUR); Invoice 1143; Payment 1144 | ✓ |
| H1 | 5 templates from QuickBooks tax codes, before and after (no change) | – | ✓ |
| H2 | – | – | Not run: it changes settings |
| I1 | ACC-SINV-2026-00308, 42.12, Synced with Warning; QBI-01897, Total Mismatch, "Total check: QuickBooks Invoice 1145 total is 42.11, ERPNext total is 42.12 (difference -0.01)…"; Mark Resolved → "Marked resolved"; cancelled → Voided | Invoice 1145, 42.11, then $0 | ✓ |
| I2 | ACC-SINV-2026-00309: Error; QBI-01898, Validation, "Cannot create Customer 'Shell Station PREP' in QuickBooks: the name is already used by another QuickBooks customer, vendor or employee. …"; rename + Retry → "Synced: issue resolved" | Invoice 1146 | ✓ |
| I3 | ACC-PAY-2026-00223: orange dialog "QuickBooks will refuse this payment" (text as in the guide); after Submit, Error and QBI-01899 (Validation) "QuickBooks rule: … How to fix: cancel ACC-PAY-2026-00223, amend it, use an account in USD, and submit it again."; Cancel → Resolved | Nothing sent | ✓ |
| I4 | ACC-SINV-2026-00310: pull "voided in QuickBooks: kept and flagged", status Voided in QuickBooks, QBI-01900; Push to QuickBooks → "Invoice synced to QuickBooks. QB Invoice ID: 1148", comment "QuickBooks Invoice 1147 was voided in QuickBooks; sent again as Invoice 1148."; issue Resolved | Invoice 1147 voided; Invoice 1148 | ✓ |
| I5 | Sync now (used for every pull) | – | ✓ |
| J1 | Every PREP party and account ✓: Sunrise Landscaping PREP 144.35, Lakeside Gardens PREP net −100 (the D4 advance), Shell Station PREP 50, Berlin Gartenbau PREP €80, Bank of Oakland PREP 100. Summary "Net Customers: 71 match, 1 mismatch (Travis Waldron −81) · Net Vendors 48/0 · Customers 68/0 · Vendors 46/0 · Accounts 7/0" | Same balances | ✓ |

## Cues changed after PREP

| Cue | Change | Why |
|---|---|---|
| A2–A4 | Masters reach QuickBooks with their first document; A4 (a small invoice) shows them there. The guide does not use **Two-way Master Sync**. | No button pushes one customer on its own. Two-way Master Sync would also push leftover sandbox test records. |
| A5–A6 | The QuickBooks edits (rename, address, phone) and the conflict example come after A4. | The customer must be in QuickBooks first. |
| D2 | "Payment into Savings, account auto-created" became a payment into a new QuickBooks bank account, Bank of Oakland {X}. | Savings - UTC already exists, so nothing would be created. |
| I2 | Error text and type: "Cannot create Customer '…' in QuickBooks: the name is already used by another QuickBooks customer, vendor or employee…", type Validation. | The old wording "Duplicate Name Exists" is no longer shown. The wiki troubleshooting and limitations pages are fixed too. |
| I5 | "Background pull with a completion alert" became **Sync now** and its alert. **Import from QuickBooks** is mentioned as the background job. | No background pull with a completion alert exists. |
| I1 | It ends with **Mark Resolved** and a cancel. | This keeps the balance check (J1) clean. |
| F5 | Optional, mention only. | The US sales tax payment can only be entered in QuickBooks's screens, so PREP did not run it. |
| 0.3 | Auto pull off; every Auto Push on, including Journal Entry. | The audience sees each pull happen, and E1 pushes on submit. |

## Bugs found

- **#70:** a pull after a payment amends an ERPNext invoice that has a freight or rounding line. B1 was cancelled and replaced by ACC-SINV-2026-00299-1, with payment ACC-PAY-2026-00211-1, and freight became an item row. The write-off bill of C1 got a false "needs manual amend" comment and a Has Payments issue. Balances stay equal.
- **#71:** every Journal Entry pushed to QuickBooks gets "Synced with Warning" and a false Total Mismatch issue, because QuickBooks reports TotalAmt 0 for journals. This hit E1, C4 and C5.

Fix both before the demo. Until then, the guide says what to do.

## Clean-up

The PREP records are removed with `quickbooks_connector.repairs.demo_reset` (run code PREP).

The dry run listed:
- 32 documents, in a cancel order proven by a rolled-back cancel in ERPNext, with none blocked;
- 6 parties, 1 item and 1 account to disable;
- 4 open Sync Issues to close.

The real run waits for approval.
