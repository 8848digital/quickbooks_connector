# Full regression R1: live results (16 Dec 2026)

Run code **R1**: every party, item and account made for this run has "R1" in its name (for example `D1 Lakeside R1-1404`, `AUD C R1-1420`, `MS Cust R1-1442`). The run covers every case from Day 1, Day 2, the audit fixes, the pulled-payment accounts and the master sync, live on the sandbox.

**Setup**
- **QuickBooks:** sandbox "Sandbox Company US 6941", minorversion 75, multi-currency on (EUR).
- **ERPNext:** `site1.local`, company "US Test Co".
- **Code:** branch `feature/master-sync-both-ways` (PR #15), version 0.2.0.
- **Settings during the run:** auto push for Sales Invoice, Purchase Invoice and Payment Entry on; auto pull on. Auto push for Journal Entry off: those cases use the button.

**Result:** every case behaves as expected. The run found one new bug (B1 below); it is fixed and checked live. The known open gaps G4, G6 and G9 behave as documented.

## 1. Day 1: Payment Entry push

| # | Case | ERPNext | QuickBooks | Expected | |
|---|---|---|---|---|---|
| L1 | Receive against three invoices, one partly paid | PE ACC-PAY-2026-00116 (200) | Payment 771: Invoice 768 = 100, 769 = 50, 770 = 50, Checking | Balances 0 / 0 / 30 | ✅ |
| L2 | Customer advance in cash (auto push), then an invoice uses it | PE 00125 (30), SINV 00224 | Payment 791 unapplied 30 in Undeposited Funds, then Invoice 792 = 30 | Unapplied 0, invoice 0 | ✅ |
| L3 | Payment with a write-off deduction | PE 00117 (95 + 5) | JE 773 + Payment 774: Invoice 772 = 100, JE 773 = 5 | Invoice 0 | ✅ (see B1) |
| L4 | Payment against an invoice and a credit note | PE 00118 (40) | Payment 777: Invoice 775 = 60, CreditMemo 776 = 20 | Both 0 | ✅ |
| L5 | Bill paid by check, then by card | PE 00119 (50), PE 00120 (30, Visa) | BillPayment 779 (Check), 780 (CreditCard) | Bill 778 at 0 | ✅ |
| L6 | Supplier advance (auto push), then a bill uses it | PE 00121 (25), PINV 00170 | JE 782 (Dr A/P 25, vendor); $0 BillPayment 784 = Bill 783 + JE 782 | Bill 15 | ✅ |
| L7 | EUR invoice at 1.10, payment at 1.12 into USD Checking | SINV 00222 (€100), PE 00122 (€60) | Payment 786, EUR, rate 1.12, Invoice 785 = 60 | Invoice €40 | ✅ |
| L8 | Cancel a customer payment, then amend | PE 00123 → 00123-1 | Payment 788 set to 0 (invoice 70), then the **same** 788 filled again | Invoice 0 | ✅ |
| L9 | Cancel a bill payment, then amend | PE 00126 → 00126-1 | BillPayment 794 deleted (comment and Sync Log first), bill 60; amend → BillPayment 795 | Bill 0 | ✅ |
| L10 | Cancel a payment that has a deduction journal | PE 00127 (48 + 2) | Payment 798 set to 0, then JE 797 deleted | Invoice 50 | ✅ |
| L11 | Pull right after the pushes | pull | Own pushes (771, 774, 777, 791, 779, 780, 795) skipped "own push"; 0 created | Nothing created | ✅ |
| L12 | Bulk push: one new and one already pushed | PE 00128 + PE 00116 | `pushed 2, failed 0`; Payment 800 = Invoice 799 | 00116 unchanged | ✅ |

## 2. Day 2: reconciliation and Journal Entries

| # | Case | ERPNext | QuickBooks | Expected | |
|---|---|---|---|---|---|
| J1 | Write-off journal against an invoice ($100, $30), button | JE ACC-JV-2026-00063 | JE 802; $0 Payment 803 = Invoice 801 + JE 802 | Invoice 70 | ✅ |
| J2 | Cancel J1 | JE 00063 Deleted | 803 deleted, then 802 | Invoice 100 | ✅ |
| J3 | Amend J1 to $40 (hook, no button) | JE 00063-1 | JE 804 and its link | Invoice 60 | ✅ |
| J4 | Supplier journal against a bill, then cancel | JE 00064 | JE 807 + $0 BillPayment 808, bill 60; cancel → both deleted | Bill 80 | ✅ |
| J5 | Payment Entry that pays a journal | JE 00066, PE 00129 | JE 815 pushed first; Payment 816 line JournalEntry 815 = 45 | No "Not supported" | ✅ |
| R1 | Credit note, "Update Outstanding for Self" ticked, then Payment Reconciliation | SINV + credit note, system JE 00065 | $0 Payment 811 (Credit Link) | Invoice 65, credit 0 | ✅ |
| R2 | Return with "Update Outstanding for Self" unticked | SINV 00230, return 00231 | Credit Memo applied | Invoice 40 | ✅ |
| R3 | Unreconcile Payment on a pushed PE | PE 00130 | Payment 817: no lines, unapplied 40 | Invoice 40 | ✅ |
| R4 | Customer advance used by an invoice | PE 00131 (50), SINV 00232 (30) | Payment applies Invoice 819 = 30, unapplied 20 | Invoice 0 in both | ✅ ¹ |
| R5 | Rest of the advance re-allocated (Payment Reconciliation) | SINV (Invoice 820) | Same Payment: 819 = 30 + 820 = 20, unapplied 0 | Invoice 20 | ✅ |
| R6 | Supplier advance used by a bill | PE 00132 (25), PINV 00174 (60) | JE 821 + $0 BillPayment 823 | Bill 35 in both | ✅ ¹ |
| P1 | QBO: invoice added to the unapplied Payment 817, pull | PE 00130 | – | Same PE allocated 40, no amend, invoice 0 | ✅ |
| P2 | QBO: new journal entry (Dr Advertising / Cr A/R, customer), pull | JE 00067 | JE 824 | Created | ✅ |
| P3 | QBO: journal amounts changed to 20, pull | JE 00067 → 00067-1 | – | Cancelled and amended | ✅ |
| P4 | QBO: memo only changed, pull | – | – | "not financial", no new JE | ✅ |
| P5 | QBO: journal deleted, pull | JE 00067-1 cancelled | – | Cancelled with a comment | ✅ |

¹ The script's first check ran a few seconds before the background push finished. The end state was checked afterwards and matches in both systems.

## 3. Audit fixes and gap checks

| # | Case | ERPNext | QuickBooks | Expected | |
|---|---|---|---|---|---|
| A1 | QBO payments pulled | PE 00135 (Checking - UTC), 00136 (Cash - UTC), 00137 (80) + credit JE 00068, 00138 (from Checking); JE 00069 (EUR, $11), JE 00070 | Payments 836 (Checking), 837 (Undeposited Funds), 838 (Invoice 100 + CreditMemo 20), BillPayment 839, JE 840 (EUR), JE 841 | The QBO bank account is used (G1) | ✅ |
| A1 | QBO journal applied to an invoice by a $0 payment | SINV 00240 (i8): outstanding 60 | $0 Payment 842 applies JE 841 (15) to the invoice: balance 45 | – | ❌ known G4 |
| A2 | QBO edits: amount 50 → 60; link moved; bill payment link moved; pushed PE re-linked | 00135 → 00135-1 (60); 00136, 00138, 00133 re-linked, no amend | – | Pushed PE 00133 keeps Checking - UTC | ✅ |
| A3 | QBO deletes, pull | Every PE and JE cancelled; credit JE 00068 of Payment 838 cancelled (G5) | – | All cancelled | ✅ |
| A3 | Deduction JE of a deleted pushed payment | PE 00134 cancelled | JE 844 stayed in QBO | – | ❌ known G6 |
| B1 | Bank / Cash / Credit Card / Contra / Opening / Depreciation Entry, push, cancel | JE 00071 – 00076 | JE 846 – 851, deleted on cancel | Right accounts | ✅ |
| B1 | Deferred Revenue, Exchange Gain Or Loss | JE 00077, 00078 | – | Not sent, by design | ✅ |
| B2 | EUR journal | JE 00079 | JE 852, EUR, rate 1.1 | Deleted on cancel | ✅ |
| B3 | Mixed EUR + USD journal | JE 00080 | – | "Not supported yet" Sync Issue | ✅ |
| B4 | Hand-made Credit Note and Debit Note journals | JE 00082, 00083 | JE 862 (A/R, customer), 863 (A/P, vendor) | Deleted on cancel | ✅ |
| C1 | Debit note (ticked) + Payment Reconciliation, then Unreconcile | PINV 00177 / 00178, system JE 00081 | $0 BillPayment 855, bill 45; Unreconcile → 855 deleted | Bill 60 | ✅ |
| C2 | Supplier advance applied, then Unreconcile | PE 00139 | JE 856 + BillPayment 858 (bill 15); then 858 deleted | Bill 40 | ✅ |
| C3 | Bill payment loses every allocation | PE 00140 | – | "Not supported yet" Sync Issue | ✅ (known G9) |
| C4 | Unreconcile on a QBO payment that applies a credit | PE 00142 (QBO Payment 866) | – | "Not supported yet" Sync Issue | ✅ (known G9) |
| C5 | PE against a Sales Order | PE 00141 | Payment 861, unapplied 25, no lines | – | ✅ |
| X1 | Supplier return, "Update Outstanding for Self" unticked | – | VendorCredit applied | Bill 50 in both | ✅ |
| X2 | Supplier advance moved from bill A to bill B | – | BillPayment 872 deleted, 874 made | A 50, B 10 in both | ✅ |
| X3 | QBO EUR payment €30 at 1.15, pull, delete | PE 00145 (Debtors EUR, paid to **Checking - UTC**) | – | Invoice €70 in both; delete → cancelled | ✅ |
| X4 | QBO bill payment 20 → 25, pull, delete | PE 00146 → 00146-1 | – | Delete → cancelled | ✅ |
| X5 | Pushed payment amount changed in QBO, pull, delete | PE 00144 → 00144-1 | – | Delete → cancelled | ✅ |
| X6 | Cancel through the hook | PE 00147 | Payment 882 voided | Invoice 30 | ✅ |
| G2 | Auto push job and button at the same time | PE 00148 – 00151, JE 00086 | Payments 886 – 888, BillPayment 890, JE 894: **one** record each | No duplicates | ✅ |
| G3 | Advance allocated while its push job runs | PE 00152, PINV 00187 | JE 891 + $0 BillPayment 893 | Bill 15 in both | ✅ |
| Dup | Two pulls of one new QBO invoice at the same time | SINV 00251 | Invoice 896 | One created, the other skipped | ✅ |
| G7 | Cancel a pulled credit journal (CreditApplication) | JE 00084 | No write call to QBO; Payment 866 unchanged | No error, no Sync Issue | ✅ |
| G8 | Failing pull, issue marked Ignored, pull again | Issue QBI-01060 | Payment 895 | Skipped "ignored", no new issue | ✅ |

## 4. Pulled-payment accounts and payment edits

| # | Case | ERPNext | QuickBooks | Expected | |
|---|---|---|---|---|---|
| PA1 | Payment deposited to Savings | PE 00153 → Savings - UTC | Payment 898 | Linked account used; 2nd pull skipped | ✅ |
| PA2 | Payment into a new QBO bank account | Account "R1 Bank R1-1440 - UTC" (Bank, Bank Accounts) created; PE 00154 | Account 1150040005, Payment 900 | Account created and linked; 2nd pull skipped | ✅ |
| PA3 | Card bill payment from a new QBO credit card account | Account "R1 Card R1-1440 - UTC" (Bank, Current Liabilities) created; PE 00155 | Account 1150040006, BillPayment by card | Account created and linked; 2nd pull skipped | ✅ |
| PA4 | Payment deposited to a non-bank account (Prepaid Expenses) | No PE | Payment 895 | Missing Mapping issue, no account created | ✅ |
| PA5 | QBO edits a pulled payment: account Checking → Savings, date 10 Dec, reference G2-B; then amount 60 → 80 | PE 00156 → 00156-1 → 00156-2 | – | Each change amended; invoice outstanding 20; pull again skipped | ✅ |
| PA6 | QBO edits the EUR rate 1.10 → 1.20 | PE 00157 → 00157-1 (received 55 → 60) | – | Amended | ✅ |
| PA7 | Repair of the Savings payment (run with approval) | ACC-PAY-2026-00110 → 00110-1, Savings - UTC | Payment 743 (no call) | Zero QBO calls | ✅ |

## 5. Masters both ways

| # | Case | ERPNext | QuickBooks | Expected | |
|---|---|---|---|---|---|
| M0 | Customer with addresses, contact and terms, pushed | MS Cust R1-1442 | Customer 126: Ann Lee, 1 Bill St, 9 Ship Rd, terms "MS Net 15" | All fields | ✅ |
| M1 | Customer name field, then document rename | → "… Ltd", "… Renamed" | Same customer 126 renamed | Same ID | ✅ |
| M2 | QBO rename, setting off, then on | Customer Name changed; with the setting the document renamed "… Doc" | – | As set | ✅ |
| M3 | Shipping address and contact edited in ERPNext | – | 10 New Ship Rd, new email and phone | Background push | ✅ |
| M4 | QBO edits addresses and contact | 5 QBO Bill, 77 QBO Way, contact Bea | – | 2nd pull skipped | ✅ |
| M5 | Supplier: rename both ways; disable / inactive both ways | MS Supp R1-1443 | Vendor renamed; inactive; active again → Disabled unticked | – | ✅ |
| M5b | Disable a supplier with an open bill | – | Vendor stays active | Partial Sync Issue | ✅ |
| M6 | Item: rename the code; price 40 → QBO; QBO price 55 + description; ERPNext price 60 | MS-ITEM-R1-1444-R | Item renamed; UnitPrice 40, then 60 | Prices both ways | ✅ |
| M7 | Payment terms both ways | Net 30 from QBO | "MS Net 15" from ERPNext | – | ✅ |
| M8 | Conflict on an ERPNext-created customer | Issue QBI-01061 (Open) | Phone = ERPNext value | ERPNext wins | ✅ |
| M8b | Conflict on a QBO-created customer | Name restored; issue QBI-01064 (Open) | Unchanged | QuickBooks wins | ✅ |
| M9 | Name clash with QBO vendor "ABC", then a free name | Validation issue, then resolved | Renamed after the fix | – | ✅ |

## 6. Bug found by this run (fixed)

**B1. Push and pull at the same moment made a second journal.** Auto pull ran while PE 00117 (L3) was being pushed. The pull saw the deduction JournalEntry 773 in QuickBooks before ERPNext had committed the Entity Map row, and created ACC-JV-2026-00061. The write-off was counted twice in ERPNext (D1 Lakeside R1-1404: −5.00 in reconcile).
- **Fix (9fbe9b6):** before the pull creates a Payment Entry or Journal Entry, it reads the QuickBooks PrivateNote ("ERPNext <name>", which every push writes). If that ERPNext document exists, the record is skipped.
- **Checked:** unit tests; live, QBO JournalEntry 908 with the note of PE 00117 and no Entity Map row → skipped, nothing created. A search of all history found only this one case. JE 00061 was cancelled with the pull flag (QuickBooks not changed).

## 7. End checks

| Check | Result |
|---|---|
| Unit tests, whole suite | 409 / 409 ✅ |
| Push regression E1–E6 | ✅ E1 SINV 00256 → Invoice 909, 108.25 / tax 8.25 · E2 voided · E3 amend → same 909, 324.75 · E4 CreditMemo 911 and VendorCredit 913 deleted · E5 Bill 914 deleted, amend → Bill 915 (70) · E6 rename |
| `reconcile.run` before clean-up | 3 R1 differences, all explained: AUD C +16 (G8 test Payment 895 not pulled by design, 11; G6 journal 844, 5); D1 Lakeside −5 (bug B1); AUD S +30 (C3, not supported) |
| `reconcile.run` after clean-up | Net customers 66 match, 1 mismatch (Travis Waldron, −81) · net vendors 43 match · customers 64 match · vendors 43 match ✅ Nothing new |

**Account check after clean-up**

| Account | QBO | ERPNext | QBO − ERPNext | Why |
|---|---|---|---|---|
| A/R (USD) | 19,805.96 | 19,724.96 | +81.00 | Invoice 42 (Travis Waldron), not imported |
| A/R (EUR) | 853.20 | 853.20 | 0 | |
| A/P (USD) | −7,410.82 | −7,410.82 | 0 | |
| A/P (EUR) | −1,080.00 | −1,080.00 | 0 | |
| Visa | −401.40 | −401.40 | 0 | |
| Mastercard | −97.72 | −97.72 | 0 | |
| Write Off | 130.00 | 130.00 | 0 | |
| Checking | 1,268.20 | −5,624.80 | +6,893.00 | Same as 15 Dec: only records not pulled yet (deposits, sales receipts, sales tax payments, a refund) |
| Savings | 839.00 | 39.00 | +800.00 | The sandbox's opening-balance Deposit 5 (27 Oct), not pulled. The 39.00 is the repaired payment |
| Cash - UTC ↔ Undeposited Funds | 6,942.94 | 8,534.09 | −1,591.15 | −1,476.15 as on 15 Dec (deposits and sales receipts not pulled) and −115.00 for ACC-PAY-2026-00113 (QBO Payment 755, deposited to Prepaid Expenses; on hold for the client's decision) |

## 8. Clean-up

- **Cancelled:** every R1 document (103 actions). The pushes voided or deleted the QuickBooks side.
- **QuickBooks-only test records deleted:** the orphan deduction journal 844 (G6) and test Payment 895.
- **Inactive in both systems:** the 15 R1 customers and 8 R1 suppliers, at balance 0. Also the items `D1-SVC-R1-1404` and `MS-ITEM-R1-1444-R`, and the accounts `R1 Bank R1-1440` and `R1 Card R1-1440`.
- **Kept:**
  - `Savings - UTC`, the real account.
  - ACC-PAY-2026-00113 and its open Missing Mapping issue QBI-00962, on hold.

## 9. After Step 3: open gaps closed (16 Dec 2026)

Each fix has unit tests and a live sandbox run. The test records were cancelled after the runs; their parties are inactive in both systems.

| Item | Commit | Live run | Result |
|---|---|---|---|
| Echo check: push registry first, PrivateNote second | 5e60003 | PE ACC-PAY-2026-00159 (Payment 921, deduction JE 920). Both memos edited in QBO. Pull with the Entity Map hidden | Skipped, no new document ✅ |
| Test isolation guard | 594be8b | – | No app test writes Quickbooks Setting. The setting that was switched off came from a scratch live script, not a test |
| G4: QBO payment line on a journal | e121657, 85ac26c | $0 Payment 927 (Invoice 922 + JE 924); Payment 928 (85 + JE 925 15); Payment 929 pays charge JE 926; Payment 931 deleted | Invoices equal in both systems. PE 00161 is allocated to JV 00091. The delete opens a Sync Issue, which closes after Unreconcile ✅ |
| G6: deduction JE of a payment deleted in QBO | ac61e75 | PE ACC-PAY-2026-00162, Payment 934 deleted in QBO | PE cancelled, JE 933 deleted in QBO ✅ |
| C3: supplier payment loses every allocation | 00895a9 | PE 00163 (pushed BillPayment 937), PE 00164 (QBO BillPayment 938) | The BillPayments were deleted and the money became advance JEs 939 and 940. Bills equal in both systems. The PEs stay submitted after the pull ✅ |
| C4: re-allocate a QBO payment that applies credits | 0f91a06 | Payment 944 (Invoice 941 50 + CreditMemo 943 20) → PE 00165, unreconciled, then reconciled to SINV 00265 | The credit stays applied. Invoices equal in both systems after each step ✅ |

**End checks:**
- Unit tests: 439 OK.
- E1–E6: all ok.
- `reconcile.run`: only Travis Waldron (−81).
- The settings are unchanged.
