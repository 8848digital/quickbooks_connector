# Overview

The QuickBooks Connector keeps ERPNext and QuickBooks Online in step, so your accountant can work in either system and both show the same customers, invoices, bills, payments and balances.

## 1. What syncs in each direction

| Document | ERPNext → QuickBooks | QuickBooks → ERPNext | Notes |
|---|---|---|---|
| Customer | ✅ Created when first needed; name (also **Rename**), contact, billing and shipping address, payment terms and Disabled sent when they change | ✅ Created when a pulled document needs it; edits (name, addresses, contact, terms, Active) pulled | A customer and a vendor can't share a name in QuickBooks. Changed in both: the creator wins (Conflict issue) |
| Supplier | ✅ Same as Customer | ✅ Same as Customer | |
| Item | ✅ Created when first needed; Item Code (also **Rename**), description, selling price, cost and Disabled sent when they change | ✅ Created when a pulled document needs it; name, description, sales price and Active pulled | |
| Sales Invoice | ✅ Invoice (submit, amend, cancel) | ✅ Invoice (new, edit, void, delete) | Discount, freight and other charges, and rounding are sent as extra lines (US) |
| Credit note (Sales Invoice return) | ✅ Credit Memo | ✅ Credit Memo | Credits applied in QuickBooks are linked in ERPNext |
| Purchase Invoice | ✅ Bill | ✅ Bill | Discount, charges, rounding and write-off included (US) |
| Debit note (Purchase Invoice return) | ✅ Vendor Credit | ✅ Vendor Credit | |
| Purchase Order | ✅ Purchase Order (submit, close, re-open, amend, cancel); closed when fully billed | – | Needs QuickBooks Plus or Advanced. See [Purchase orders](purchase-orders.md) |
| Payment Entry, customer (Receive) | ✅ Payment | ✅ Payment | Advances, deductions and credit notes included |
| Payment Entry, supplier (Pay) | ✅ Bill Payment (check or credit card) | ✅ Bill Payment | A supplier advance goes as a Journal Entry |
| Paid Purchase Invoice (**Is Paid**) / QuickBooks Expense, Check, Credit card credit | ✅ Expense | ✅ Paid Purchase Invoice or Journal Entry | Paid from the Cash/Bank Account |
| Account | ✅ Created when a payment needs it | ✅ **Sync Accounts**; created when a pulled document needs it | |
| Journal Entry | ✅ Journal Entry (submit, amend, cancel); invoice references linked by a $0 payment | ✅ Journal Entry (new, edit, delete) | See [Journal Entry](journal-entry.md) |
| Payment Reconciliation, Unreconcile Payment | ✅ The payment or credit is re-linked | ✅ Link changes re-link the same Payment Entry | See [Reconciliation](reconciliation.md) |
| Payment Entry, Internal Transfer | ✅ Transfer | ✅ Transfer, credit card payment | See [Bank, cash and card movements](bank-cash-and-card-movements.md) |
| Refunds (Pay to a Customer, Receive from a Supplier) | ✅ Check / Deposit, linked to the credit or debit note | ✅ Refund receipt → credit note + refund Payment Entry | See [Bank, cash and card movements](bank-cash-and-card-movements.md) |
| Bank deposit, sales tax payment | – | ✅ Journal Entry | |
| Sales receipt | ✅ Paid Sales Invoice (Is POS): submit, cancel (void), amend | ✅ Paid Sales Invoice (Is POS) | See [Bank, cash and card movements](bank-cash-and-card-movements.md#5-sales-receipts) |
| Classes and locations (optional, off by default) | ✅ Cost center → class, **QuickBooks Location** → location | ✅ Class → cost center, location → **QuickBooks Location** | See [Classes and locations](classes-and-locations.md) |
| Tax rates and tax codes (US) | – | ✅ **Sync Tax Masters**: a tax account per rate, a `QBO - <tax code>` template per code | See [US sales tax](us-sales-tax.md#4-tax-masters-from-quickbooks) |

## 2. How it works

```mermaid
flowchart LR
    subgraph ERPNext
      A[Submit / Cancel / Amend]
      P[Pulled documents]
    end
    subgraph QuickBooks Online
      Q[Records]
    end
    A -- "push (on submit, button or bulk)" --> Q
    Q -- "pull (button or every 5 minutes)" --> P
    A -. "Entity Map + SyncToken" .- Q
```

1. **Push.** When you submit, cancel or amend a document in ERPNext, the connector sends it to QuickBooks: at once for invoices and bills, in the background for payments.
2. **Pull.** QuickBooks records created or changed since the last pull are brought into ERPNext, when you press **Pull from QuickBooks** or every 5 minutes if auto pull is on.
3. **No loops.** A pulled document is never pushed back, and a pushed record is never pulled back as a new document.
4. **Every failure is kept.** A record that can't sync opens a Sync Issue with a plain reason. It is retried automatically, and you can retry it by hand.
5. **Totals are checked.** After every push, the total QuickBooks saved is compared with the ERPNext total. A difference shows **Synced with Warning** and a Sync Issue with both totals.

## 3. Key terms

| Term | Meaning |
|---|---|
| Push | Sending a record from ERPNext to QuickBooks. |
| Pull | Bringing a record from QuickBooks into ERPNext. |
| Entity Map | The list that says which ERPNext document belongs to which QuickBooks record (**QuickBooks Entity Map**). One row per link. |
| Sync Issue | A record that failed to sync, with the reason and the retry schedule (**QuickBooks Sync Issue**). |
| SyncToken | QuickBooks' version number for a record. It goes up every time the record changes. The connector stores it to tell "changed in QuickBooks" from "the same record we sent". |
| Sync Log | The history of every call to QuickBooks (**Quickbooks Sync Log**). |
| $0 link | A QuickBooks payment of $0 that only connects a credit (a credit memo, an advance, a journal) to an invoice or bill. See [How the $0 bill payment works](zero-dollar-bill-payment.md). |

More terms: [Glossary](glossary.md).

:::note
The connector works with **one ERPNext company** and **one QuickBooks company**, both set in Quickbooks Setting. Documents of other companies are not synced.
:::

## 4. The example used in this guide

Every page uses the same fictional US company, so you can follow it from start to end:

| What | Name |
|---|---|
| Customer (US sales tax) | **Sunrise Landscaping**, Oakland, CA |
| Item | **HOSE-01**, "Garden Hose 50 ft" |
| Supplier | **Greenleaf Nursery** |
| EUR customer | **Berlin Gartenbau** |

The full story is on [End-to-end example](end-to-end-example.md).

## Related topics

- [Installation and connecting to QuickBooks](installation-and-connecting.md)
- [Settings reference](settings-reference.md)
- [Payment Entry](payment-entry.md)
- [How pulling works](how-pulling-works.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
