# How the $0 bill payment works

Why QuickBooks shows a **Bill Payment of $0.00** after you use a supplier advance, a debit note or a journal entry on a bill in ERPNext, and why that is correct.

## 1. In short

QuickBooks can't record a supplier advance as a bill payment, and it has no way to "apply a journal entry to a bill" except a bill payment. So the connector does what QuickBooks itself does when you apply a credit in **Pay Bills**: it makes a bill payment that lists the bill **and** the credit, for the same amount. The two cancel out, so the payment is **$0**. No money moves in it.

## 2. Step by step

| Step | ERPNext | QuickBooks |
|---|---|---|
| 1. Pay the supplier in advance | Payment Entry **Pay**, no bill. The bank goes down. | A **Journal Entry**: debit Accounts Payable (the supplier), credit the bank. The bank goes down here. The supplier shows a credit. (QuickBooks refuses a bill payment without a bill.) |
| 2. The bill arrives | Purchase Invoice, pushed as usual. | A **Bill**. The supplier owes nothing net: bill minus credit. |
| 3. Use the advance on the bill | **Get Advances Paid** on the Purchase Invoice, **Payment Reconciliation**, or a payment against the bill. | A **Bill Payment of $0**: one line for the bill, one for the advance journal, same amount. The bill is paid; the credit is used up. |

The money left the bank in step 1. A bill payment for the full amount in step 3 would take it out a second time.

## 3. Example

1. Payment Entry **Pay** to **Greenleaf Nursery**, $100 from `Checking - UTC`, no bill. Submit.
2. Purchase Invoice for **Greenleaf Nursery**, $100. Submit.
3. On the Purchase Invoice, **Get Advances Paid**, allocate $100 (or use **Payment Reconciliation**).

**Expected result in QuickBooks**

| Record | Amount | Effect |
|---|---|---|
| Journal Entry (step 1) | $100 | Checking −$100, supplier credit $100 |
| Bill (step 2) | $100 | Supplier owes $100 |
| Bill Payment (step 3) | **$0.00**: bill $100, journal $100 | Bill **Paid**, credit used, Checking unchanged |

The bill payment's memo says it is a supplier advance applied to bills. It names a QuickBooks bank account because QuickBooks requires one, but it moves no money there.

## 4. Other $0 links

| ERPNext | QuickBooks |
|---|---|
| A **debit note** allocated to a bill | A $0 Bill Payment: the bill and the vendor credit |
| A **credit note** allocated to an invoice | A $0 Payment: the invoice and the credit memo |
| A **Journal Entry** row that references an invoice or bill | A $0 Payment or Bill Payment: the invoice or bill and the journal |

A normal payment against a bill (no advance first) is a real Bill Payment for the full amount, not $0.

## 5. Changes and cancels

- Change the allocation in ERPNext (**Unreconcile Payment**, another **Payment Reconciliation**): the $0 payment is updated, or deleted when nothing is allocated any more.
- Cancel the advance Payment Entry: the $0 payment is deleted first, then the journal.

## Related topics

- [Payment Entry](payment-entry.md)
- [Reconciliation](reconciliation.md)
- [Glossary](glossary.md)
