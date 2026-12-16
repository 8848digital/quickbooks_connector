# QuickBooks connector: status, 16 December 2026

**In short:** ERPNext and QuickBooks Online now stay in step in both directions for sales, purchases, payments, journals and master records. On 16 December we tested every case again on the QuickBooks sandbox. Every case passed. The test found one new problem, which is fixed.

## What syncs both ways

- **Customers, suppliers and items.** Names, renames, addresses, contacts, payment terms, active / inactive and item prices. If someone changes the same record in both systems before a sync, the system that created the record wins. A Sync Issue keeps both versions for review.
- **Sales invoices, credit notes, bills and debit notes.** Created, edited, cancelled and amended on either side.
- **Payments:**
  - customer payments and bill payments, including partial payments, advances, write-offs, credit notes and euro payments;
  - a payment made in QuickBooks lands on the same bank or card account in ERPNext; a missing account is created;
  - later changes in QuickBooks (amount, account, date, exchange rate) update ERPNext at the next pull.
- **Journal entries** of all common types, and the links that apply credits to invoices.
- **Safety:** each record is sent once, even when two pushes start together. Anything the connector can't do yet opens a clear Sync Issue instead of being skipped silently.

## Next phase (not synced yet)

Bank deposits, transfers between accounts, refunds, sales receipts, credit card payments and sales tax payments. Until then, bank and cash balances differ between the two systems by exactly these records. Customer and supplier balances already match.

## Known items

- **Travis Waldron, $81:** one old QuickBooks invoice (no. 42) can't be imported because it has no item lines. The payment for it is in ERPNext as an advance.
- **Payment 755 ($115):** it was deposited to "Prepaid Expenses" in QuickBooks, which is not a bank account. **Your decision:**
  - change its deposit account to a bank account in QuickBooks, and ERPNext updates itself;
  - or ask us to support such payments as journal entries.
- **Rare cases not supported yet:** each of these shows a Sync Issue:
  - a QuickBooks journal applied to an invoice;
  - removing every allocation from a bill payment;
  - re-allocating a QuickBooks payment that also uses credits;
  - journals in two currencies;
  - the write-off journal of a payment stays in QuickBooks when that payment is deleted there.
