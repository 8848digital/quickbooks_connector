# Bank, cash and card movements

Money that moves between accounts, or comes back to a customer or from a supplier, now syncs too: bank deposits, transfers, credit card payments, sales receipts, refunds and sales tax payments. With these, the **bank, cash and credit card balances** match between ERPNext and QuickBooks (check them with the [Balance check](balance-check.md)).

## 1. What each record becomes

| QuickBooks | ERPNext | Direction |
|---|---|---|
| **Bank deposit** | **Journal Entry** (Bank Entry) | QuickBooks → ERPNext |
| **Transfer** between two bank, cash or card accounts in one currency | **Payment Entry**, Internal Transfer | Both ways |
| **Transfer** to another kind of account, or between two currencies | **Journal Entry** | QuickBooks → ERPNext |
| **Credit card payment** (pay down a card) | **Payment Entry**, Internal Transfer, bank → card | QuickBooks → ERPNext |
| **Sales receipt** | **Sales Invoice**, paid (Is POS) | Both ways |
| **Refund receipt** | **Credit note** + refund **Payment Entry** (Pay to the customer) | QuickBooks → ERPNext |
| **Check** with an Accounts Receivable line | **Payment Entry**, Pay to a Customer (refund) | ERPNext → QuickBooks |
| **Deposit** with an Accounts Payable line | **Payment Entry**, Receive from a Supplier (refund) | ERPNext → QuickBooks |
| **Sales tax payment** | **Journal Entry**: debit the tax payable account, credit the bank | QuickBooks → ERPNext |

Every pulled document shows the QuickBooks ID and the **QuickBooks Entity** (Deposit, Transfer, CreditCardPayment, SalesReceipt, RefundReceipt) in its QuickBooks section.

**Accounts:** the ERPNext account linked to the QuickBooks account is used (Account Links, an earlier match, or the same name). A missing account is created with its real type under the parent group in **Account Type Map**. If it can't be created, the record is not pulled and a **Missing Mapping** Sync Issue names the QuickBooks account; the next pull tries again.

**Edits made in QuickBooks** (the same for every record on this page):

| Change in QuickBooks | What happens in ERPNext at the next pull |
|---|---|
| Memo or reference only | The same document gets the new remark. |
| Date, account, customer, line or amount | The document is cancelled and amended ("-1"), with a comment. |
| Void or delete | The document is cancelled, with a comment. |

## 2. Bank deposits

A QuickBooks bank deposit moves money from **Undeposited Funds** (and other accounts) into a bank account. It becomes a Journal Entry:

- **debit** the deposit-to account for the deposit total;
- **credit** the ERPNext account linked to Undeposited Funds (usually `Cash - UTC`) for the payments and sales receipts the deposit includes;
- **credit** the line's own account for other money on the deposit (for example Opening Balance Equity), with the customer or vendor when the account is Accounts Receivable or Payable;
- **debit** the cash-back account when the deposit has **Cash back**.

**Example:** deposit 121 puts $868.15 into Checking, with $200 cash back to Savings, from four payments of $1,068.15. Journal Entry: Dr Checking 868.15, Dr Savings 200, Cr `Cash - UTC` 1,068.15.

A deposit to a **EUR** account is booked in EUR at the QuickBooks exchange rate.

## 3. Transfers

### ERPNext → QuickBooks

A submitted **Payment Entry, Internal Transfer** becomes a QuickBooks **Transfer** (from-account → to-account). **Cancel** deletes the Transfer (QuickBooks can't void one); **Amend** sends a new Transfer.

A transfer between a USD and a EUR account is sent in **EUR**, with the EUR amount and exchange rate; QuickBooks accepts it. A transfer between two *different* foreign currencies is refused by QuickBooks: the push fails with a Sync Issue (see [Payment Entry](payment-entry.md#payments-quickbooks-refuses)). Book the move as two transfers through a USD account.

### QuickBooks → ERPNext

- Between two bank, cash or card accounts in the same currency: **Payment Entry, Internal Transfer**.
- Between accounts in two currencies, or to an account that is not a bank, cash or card account: **Journal Entry** (Dr to-account, Cr from-account).

## 4. Credit card payments

**Pay down credit card** in QuickBooks becomes a **Payment Entry, Internal Transfer** from the bank account to the card account. The QuickBooks memo is the remark.

## 5. Sales receipts

A QuickBooks sales receipt (a sale paid on the spot) becomes a **paid Sales Invoice**, with the customer, items, discount and tax per jurisdiction pulled as for invoices. The invoice has **Is POS** ticked and one payment row on the ERPNext account of the receipt's **Deposit to** account, so it is paid in the same document (outstanding $0).

ERPNext takes the payment row's account from its **Mode of Payment**. The connector uses an enabled mode whose default account (for the company) is the deposit account, for example **Cheque** for Checking. When there is none, it creates one, for example **QuickBooks Savings**. No POS Profile is needed.

**Example:** sales receipt 1014, $140, deposited to Undeposited Funds, becomes a paid Sales Invoice with payment row `Cash` / `Cash - UTC` $140.

### ERPNext → QuickBooks

A paid (**Is POS**) Sales Invoice made in ERPNext goes to QuickBooks as a **sales receipt**, the same way and at the same moment as an unpaid invoice goes as an invoice (**Auto Sync Sales Invoice**, or **QuickBooks > Push to QuickBooks**).

| ERPNext | QuickBooks sales receipt |
|---|---|
| Customer, items, taxes, currency and exchange rate | As for an invoice (see [Sales Invoice](sales-invoice-and-credit-notes.md)) |
| The account of the payment rows | **Deposit to** (`Cash - UTC` → Undeposited Funds, `Checking - UTC` → Checking) |
| The Mode of Payment of the payment row | **Payment method**, when QuickBooks has one with the same name |
| No due date, no payment terms | – |

| You do in ERPNext | In QuickBooks |
|---|---|
| Submit | A new sales receipt; the Sales Invoice shows **QuickBooks Entity** *SalesReceipt* and its ID |
| Cancel | The sales receipt is **voided** (it stays, with $0) |
| Amend and submit | A new sales receipt (the voided one stays) |

Not supported yet. The push sends nothing, and the Sales Invoice shows *Error* with a Sync Issue:

- a paid (Is POS) return (QuickBooks needs a refund receipt);
- a POS invoice that is not fully paid, or that has a write-off;
- payment rows on two different accounts (QuickBooks puts a sales receipt into one account);
- a payment account in a third currency, for example a EUR invoice paid into a GBP account.

**Example:** POS Sales Invoice for `Test cus 1`, item `Consulting` $75, paid with Mode of Payment `Cash` into `Cash - UTC`. After submit, QuickBooks has a sales receipt for $75, deposited to Undeposited Funds, and the Sales Invoice shows **QuickBooks Entity** *SalesReceipt*. The next pull leaves it as it is.

## 6. Refunds

### ERPNext → QuickBooks

| ERPNext | QuickBooks |
|---|---|
| Payment Entry **Pay** to a **Customer** (for example **Create > Payment** on a credit note) | A **Check** from the bank (or a **credit card** charge from a card account) to the customer, with one Accounts Receivable line. Each credit note the refund pays is linked to the Check by a $0 Payment, so the Credit Memo balance is $0 in QuickBooks too. |
| Payment Entry **Receive** from a **Supplier** (for example **Create > Payment** on a debit note) | A **Deposit** to the bank with one Accounts Payable line for the vendor. Each debit note is linked to the Deposit by a $0 Bill Payment. |

**Cancel** deletes the links first, then the Check or Deposit. **Amend** sends the refund again. A refund can be paid only from a bank or credit card account: a cash account (Undeposited Funds) is refused with a clear message.

:::note
Why a Check and not a QuickBooks refund receipt: a refund receipt needs item lines, so it can't record "pay back a customer's credit balance".
:::

### QuickBooks → ERPNext

A QuickBooks **refund receipt** becomes:

1. a **credit note** (Sales Invoice return) with the items, discount and tax;
2. a **Payment Entry, Pay** to the customer from the ERPNext account of the refund's **Refund from** account, allocated to the credit note.

**Example:** refund receipt 1020, $87.50 to Pye's Cakes from Checking: credit note −$87.50 and Payment Entry Pay $87.50 from `Checking - UTC`; the credit note is fully paid.

An edit with a financial change cancels both and makes both again. A void or delete cancels both (the payment is not kept as an advance).

## 7. Sales tax payments

QuickBooks' sales tax payment can't be read through its own API on US companies ("not supported for this region"). QuickBooks stores it as a **Transfer** from the bank to the tax agency's payable account, which the normal change list doesn't show. The pull finds these in the **Transaction List** report (type "Sales Tax Payment") and books each as a **Journal Entry**, remark "QuickBooks sales tax payment …": debit the agency's payable account (for example **Arizona Dept. of Revenue Payable**), credit the bank.

:::note
QuickBooks doesn't report a **deleted** sales tax payment. If you delete one in QuickBooks, cancel its Journal Entry in ERPNext by hand; the [Balance check](balance-check.md) account table shows the difference until you do.
:::

## 8. Old records

The pull reads records changed since the last pull. To bring in older deposits, transfers, receipts or refunds once (for example after an update), run:

```
bench --site <site> execute quickbooks_connector.pull.first_import.import_entities --kwargs "{'entities': ['Deposit', 'Transfer', 'SalesReceipt', 'RefundReceipt', 'CreditCardPayment'], 'since': '2026-01-01'}"
```

It lists what it would create and changes nothing. Add `'dry_run': 0` to create the documents.

## Related topics

- [Payment Entry](payment-entry.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Edits, voids and deletes](edits-voids-and-deletes.md)
- [Multi-currency](multi-currency.md)
- [Balance check](balance-check.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
