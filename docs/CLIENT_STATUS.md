# QuickBooks connector: status, 16 December 2026

**In short:** ERPNext and QuickBooks Online now stay in step in both directions for sales, purchases, payments, journals, master records and, new today, bank, cash and card movements. The bank, savings, euro cash and credit card balances now match in both systems to the cent. On 16 December we tested every case on the QuickBooks sandbox. Every case passed.

## What syncs both ways

- **Customers, suppliers and items.** Names, renames, addresses, contacts, payment terms, active / inactive and item prices. If someone changes the same record in both systems before a sync, the system that created the record wins. A Sync Issue keeps both versions for review.
- **Sales invoices, credit notes, bills and debit notes.** Created, edited, cancelled and amended on either side.
- **Payments:**
  - customer payments and bill payments, including partial payments, advances, write-offs, credit notes and euro payments;
  - a payment made in QuickBooks lands on the same bank or card account in ERPNext; a missing account is created;
  - later changes in QuickBooks (amount, account, date, exchange rate) update ERPNext at the next pull;
  - a supplier payment that loses all its bills in ERPNext becomes a supplier advance in QuickBooks;
  - a QuickBooks payment that also uses credit notes can be re-allocated in ERPNext; the credits stay applied.
- **Journal entries** of all common types, and the links that apply them to invoices and bills (also when the link is made in QuickBooks).
- **Bank, cash and card movements** (new):
  - bank deposits, transfers between accounts (also dollars ↔ euros), credit card payments and sales tax payments made in QuickBooks arrive in ERPNext;
  - transfers made in ERPNext go to QuickBooks;
  - sales receipts made in QuickBooks arrive as paid sales invoices;
  - refunds both ways: a refund to a customer or from a supplier made in ERPNext goes to QuickBooks and closes the credit note there too; a refund receipt made in QuickBooks arrives as a credit note and its refund payment;
  - edits and deletes on either side follow, as for invoices.
- **Safety:** each record is sent once, even when two pushes start together or someone edits its memo in QuickBooks. When a payment is deleted in QuickBooks, its write-off journal is deleted there too. Anything the connector can't do yet opens a clear Sync Issue instead of being skipped silently.

## Balances today

- **Customers and suppliers:** match, except Travis Waldron (below).
- **Checking, Savings, EUR Petty Cash, Visa, Mastercard:** match to the cent.
- **Undeposited Funds:** differs by $115, payment 755 (below).

## Not synced yet

- A paid (POS) sales invoice made in ERPNext is not sent to QuickBooks as a sales receipt yet. It shows a clear Sync Issue instead of arriving in QuickBooks as an unpaid invoice.
- A sales tax payment deleted in QuickBooks: QuickBooks doesn't report it. Cancel its journal entry in ERPNext by hand.

## Known items

- **Travis Waldron, $81:** one old QuickBooks invoice (no. 42) can't be imported because it has no item lines. The payment for it is in ERPNext as an advance.
- **Payment 755 ($115):** it was deposited to "Prepaid Expenses" in QuickBooks, which is not a bank account. **Your decision:**
  - change its deposit account to a bank account in QuickBooks, and ERPNext updates itself;
  - or ask us to support such payments as journal entries.
- **Rare case not supported yet:** journals in two currencies. Such a journal shows a Sync Issue.
