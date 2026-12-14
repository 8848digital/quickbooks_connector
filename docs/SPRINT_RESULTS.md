# Sprint 15–17 Dec 2026: live results

Scope and decisions: [FULL_TWO_WAY_PLAN.md](FULL_TWO_WAY_PLAN.md), "Sprint 15–17 Dec 2026".

**Setup**
- **QuickBooks:** sandbox "Sandbox Company US 6941", minorversion 75, multi-currency on (EUR).
- **ERPNext:** `site1.local`, company "US Test Co", ERPNext v15.
- **Test data:** a new customer and supplier for each run, `D1 Lakeside 141810` and `D1 Greenleaf 141810`.
- **Background jobs:** auto push ran on the real RQ worker (`frappe worker`), not inline.

## Day 1: Payment Entry push (run on 14 Dec 2026)

| # | Scenario | ERPNext | QuickBooks result | |
|---|---|---|---|---|
| L1 | Receive against three invoices, one of them partly paid | PE ACC-PAY-2026-00052 (200) | Payment 490: Invoice 487 = 100, 488 = 50, 489 = 50; deposited to Checking. Invoice balances 0 / 0 / 30, as in ERPNext | ✅ |
| L2 | Customer advance into cash, auto push; then an invoice that uses the advance (advances table) | PE 00057 (30, Cash), SINV 00118 | Background job → Payment 500, unapplied 30, deposited to **Undeposited Funds**. After the invoice was submitted, a second job rewrote the lines to Invoice 501 = 30: unapplied 0, invoice balance 0 | ✅ after fix 1 |
| L3 | Payment with a write-off deduction | PE 00053 (95 + 5 write-off) | JE 492 (Dr Write Off 5 / Cr A/R 5, customer) applied inside Payment 493: Invoice 491 = 100, JE = 5, total 95. Invoice balance 0 | ✅ |
| L4 | Payment against an invoice and a credit note | PE 00054 (40): SINV 00116 = 60, credit note 00117 = −20 | Payment 496: Invoice 494 = 60, CreditMemo 495 = 20, total 40. Invoice and credit balances 0 | ✅ |
| L5 | Bill paid by check, then by credit card | PE 00055 (50, Checking) and PE 00056 (30, Visa) | BillPayment 498 (Check, DocNumber LIVE-52114) and BillPayment 499 (CreditCard). Bill 497 balance 0 | ✅ |
| L6 | Supplier advance, auto push; then a bill that uses the advance | PE 00058 (25), PINV 00113 (40) | JE 502: Dr A/P 25 (vendor) / Cr Checking 25. After the bill: $0 BillPayment 504 linking Bill 503 = 25 and JE 502 = 25. Bill balance 15 | ✅ |
| L7 | EUR customer, invoice at rate 1.10, payment at 1.12 into USD Checking | SINV 00119 (€100), PE 00059 (€60) | Payment 506: EUR, ExchangeRate 1.12, total 60, Invoice 505 = 60, deposited to Checking. Invoice balance €40 | ✅ |
| L8 | Cancel a customer payment, then amend it | PE 00060 → 00060-1 | Cancel: Payment 508 set to 0 (QuickBooks refuses void), invoice balance back to 70. Amend: the **same Payment 508** filled again (Invoice 507 = 70), invoice balance 0 | ✅ |
| L9 | Cancel a bill payment, then amend it | PE 00061 → 00061-1 | Cancel: BillPayment 510 **deleted**. The comment and the Sync Log entry ("BillPayment deleted (ERPNext Payment Entry cancelled)") were written first. Bill balance back to 60. Amend: new BillPayment 511, bill balance 0 | ✅ |
| L10 | Cancel a payment that has a deduction journal | PE 00062 (48 + 2 write-off) | Payment 514 set to 0 first, then JE 513 deleted. Entity Map: Payment Cancelled, JE "Deleted in QuickBooks" | ✅ |
| L11 | Pull right after the pushes (echo) | scheduled pull | Every pushed Payment / BillPayment (490 … 514) skipped as "own push from ERPNext (same SyncToken)". 0 created. The 13 invoice/bill updates were SyncToken-only (applying a payment changes the invoice's token) | ✅ |
| L12 | Bulk push from the list: one new PE and one already pushed | PE 00063 + PE 00052 | `{"pushed": 2, "failed": 0}`. 00063 → Payment 516 (Invoice 515 = 25); 00052 unchanged ("already has these allocations") | ✅ |

**Not supported yet.** Each of these opens a Sync Issue "Not supported yet: …" (unit tests):
- refunds (Pay → Customer, Receive ← Supplier);
- Employee and Shareholder parties;
- Internal Transfer;
- taxes on a Payment Entry;
- Journal Entry references in a Payment Entry (Day 2).

### Bugs found by the live run (fixed the same day, each with a unit test)

1. **Re-allocating a customer Payment failed.** A sparse Payment update without `CustomerRef` gets QuickBooks error 2020. The connector now sends the customer with the new lines. Found in L2.
2. **A failed background push showed "Pending".** The job's rollback also removed the Error status. The Sync Issue was kept, but the form did not show the failure. The job now writes the Error status again after the rollback.
3. **The deduction journal was not shown on the form.** "QuickBooks Journal ID" now shows the deduction JE.
4. **Pull skipped 15 open QuickBooks documents.** They carried names of ERPNext documents, because the naming series was reused after test data was deleted. These are imported now under the rule in the plan's "safe defaults".
5. **Pull put a whole credit on one invoice.** QuickBooks Payment 164 applied CreditMemo 163 to Invoice 145 (108.25) and Invoice 34 (216.50). Invoice 145 was missing in ERPNext, so all 324.75 went to Invoice 34. Fixes:
   - each invoice now gets at most what QuickBooks applied to it;
   - a missing invoice raises a Sync Issue;
   - the wrong entry, ACC-JV-2026-00018, was cancelled and the link pulled again correctly.
6. **Invoices 103 and 129 failed on every pull** with "UOM Nos cannot be removed … Item Price". Moving the item to a fractional unit now moves its Item Prices first.

### End of day 1 checks

| Check | Result |
|---|---|
| Unit tests, whole suite in one process | 307 / 307 ✅ |
| Push regression E1–E6 (live) | ✅: E1 SINV 00140 → Invoice 517, total 108.25 and tax 8.25 equal ERPNext · E2 voided · E3 amend → same Invoice 517, 324.75 · E4 CreditMemo 519 and VendorCredit 521 deleted · E5 Bill 522 deleted, amend → Bill 523 (70) · E6 rename → DisplayName updated |
| `reconcile.run` | Customers 53 match, 0 mismatch · Vendors 33 match, 0 mismatch ✅ (before: 8 + 2 mismatches, all bugs 4–6) |
