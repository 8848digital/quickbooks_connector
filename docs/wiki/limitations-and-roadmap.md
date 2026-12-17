# Limitations and roadmap

What QuickBooks itself doesn't allow, what the connector doesn't do yet, and the QuickBooks settings we recommend.

## 1. What QuickBooks can't do

| QuickBooks limit | What the connector does instead |
|---|---|
| A **Bill**, **Vendor Credit**, **Credit Memo**, **Bill Payment** or **Transfer** can't be voided. | Cancelling in ERPNext **deletes** it in QuickBooks, after recording what it was in a comment and the Sync Log. |
| A customer **Payment** can't be voided through the connection. | It is **set to $0**, which frees the invoices the same way. |
| A customer or vendor can't be made inactive while it has an open balance. | The other changes are saved; a Sync Issue explains why it stays active. |
| A customer and a vendor can't share a name. | The push fails with "Duplicate Name Exists"; rename and Retry. |
| A transfer between two **different foreign currencies** (EUR → GBP) is refused. (USD ↔ EUR is accepted when sent in EUR.) | The push stops with "QuickBooks doesn't allow transfers between currencies — use a Journal Entry". |
| The **sales tax payment** API is "not supported for this region" (US). | Sales tax payments are found in the Transaction List report and pulled as Journal Entries. |
| A **refund receipt** needs item lines. | A refund pushed from ERPNext is a **Check** (customer) or **Deposit** (supplier), linked to its credit or debit note. |
| Reference numbers longer than **21 characters** are refused. | Longer numbers are shortened automatically. |
| Multicurrency can't be turned off once on. | Test on a sandbox first. |

## 2. Coming next

:::note
These items are **not built yet**. They are planned for the next days of the current sprint.
:::

| Coming next | Today |
|---|---|
| Paid (**Is POS**) **return** → QuickBooks **Refund Receipt** | "Not supported yet" Sync Issue. |
| Refund allocations changed **after** the refund was sent | Not sent again: cancel and amend the refund. |
| A **sales tax payment deleted** in QuickBooks | Not reported by QuickBooks: cancel its Journal Entry by hand. |
| Merging records, sub-customers / jobs, accounts and classes | Not synced. A merge opens a "Not supported yet" Sync Issue. |
| Classes and locations on bill payments, deposits and transfers | Not sent or read. Customer payments have none in QuickBooks. |
| **Webhooks** (instant pull instead of every 5 minutes) | Pull every 5 minutes or on the button. |

## 3. Done in this sprint

| Built | Where to read |
|---|---|
| **Reconciliation both ways**: Payment Reconciliation, credit / debit note allocation, Unreconcile Payment, "Update Outstanding for Self", link changes made in QuickBooks (15 Dec) | [Reconciliation](reconciliation.md) |
| **Journal Entry** push and pull, and Payment Entries that pay a Journal Entry (15 Dec) | [Journal Entry](journal-entry.md) |
| **Net balance per party** in the balance check (15 Dec) | [Balance check](balance-check.md) |
| **Tax masters from QuickBooks**: tax rates → tax accounts, tax codes → `QBO - <tax code>` templates, one way (17 Dec) | [US sales tax](us-sales-tax.md#4-tax-masters-from-quickbooks) |
| **Classes and locations** (optional): QuickBooks Class ↔ Cost Center, Location ↔ accounting dimension *QuickBooks Location*, both ways (17 Dec) | [Classes and locations](classes-and-locations.md) |
| **Customers, suppliers and items both ways**: renames, addresses, contacts, payment terms, item prices, conflicts (16 Dec) | [Customers, suppliers and items](customers-suppliers-and-items.md) |
| **Bank, cash and card movements**: deposits, transfers both ways, credit card payments, sales receipts, refunds both ways, sales tax payments (16 Dec) | [Bank, cash and card movements](bank-cash-and-card-movements.md) |
| **Documents deleted in QuickBooks**: a document made in ERPNext is kept and flagged (or cancelled, by setting) and can be sent again (17 Dec) | [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-in-quickbooks) |
| **Bank / card account of pulled payments** from the QuickBooks account; one push per document at a time; no duplicate documents when two pulls meet; ignored Sync Issues stay ignored; credit entries cancelled with their QuickBooks payment; pulled journals never deleted in QuickBooks (15 Dec) | [Payments from QuickBooks](payments-from-quickbooks.md), [Payment Entry](payment-entry.md), [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md), [Journal Entry](journal-entry.md) |

Still not synced for Journal Entries: rows in two different foreign currencies (the company currency plus one foreign currency is sent), and parties other than Customer and Supplier (a Sync Issue says so).

## 4. Recommended QuickBooks settings

| QuickBooks setting | Recommended | Why |
|---|---|---|
| **Automatically apply credits** (Advanced > Automation) | Off | Otherwise QuickBooks applies credits to the oldest invoice, which may not be the one ERPNext chose. |
| **Automatically apply bill payments** (Advanced > Automation) | Off | Same reason, for bills. |
| **Multicurrency** (Advanced > Currency) | On only if you need it | It can't be turned off. |
| **Custom transaction numbers** (Sales form content) | On | So invoices keep the ERPNext number. |

## Related topics

- [Overview](overview.md)
- [Payment Entry](payment-entry.md)
- [Troubleshooting](troubleshooting.md)
- [Changelog](changelog.md)
