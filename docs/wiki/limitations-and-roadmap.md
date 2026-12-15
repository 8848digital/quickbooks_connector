# Limitations and roadmap

What QuickBooks itself doesn't allow, what the connector doesn't do yet, and the QuickBooks settings we recommend.

## 1. What QuickBooks can't do

| QuickBooks limit | What the connector does instead |
|---|---|
| A **Bill**, **Vendor Credit**, **Credit Memo**, **Bill Payment** or **Transfer** can't be voided. | Cancelling in ERPNext **deletes** it in QuickBooks, after recording what it was in a comment and the Sync Log. |
| A customer **Payment** can't be voided through the connection. | It is **set to $0**, which frees the invoices the same way. |
| A customer or vendor can't be made inactive while it has an open balance. | The other changes are saved; a Sync Issue explains why it stays active. |
| A customer and a vendor can't share a name. | The push fails with "Duplicate Name Exists"; rename and Retry. |
| A transfer between a **USD** and a **EUR** account is refused. | – |
| Reference numbers longer than **21 characters** are refused. | Longer numbers are shortened automatically. |
| Multicurrency can't be turned off once on. | Test on a sandbox first. |

## 2. Coming next

:::note
These items are **not built yet**. They are planned for the next days of the current sprint.
:::

| Coming next | Today |
|---|---|
| **Internal Transfer** → QuickBooks Transfer | "Not supported yet" Sync Issue. |
| **Refunds** (pay a customer, receive from a supplier) | "Not supported yet" Sync Issue. |
| **Master renames both ways** (Rename of the ERPNext document, pulling name changes), shipping addresses, contacts, payment terms, item prices, accounts | Customer / supplier name, email, phone, billing address and Disabled, and item description and Disabled are pushed on save. |
| Conflict handling when both systems change the same master record | No conflict check yet. |
| **Webhooks** (instant pull instead of every 5 minutes) | Pull every 5 minutes or on the button. |

## 3. Done in this sprint

| Built | Where to read |
|---|---|
| **Reconciliation both ways**: Payment Reconciliation, credit / debit note allocation, Unreconcile Payment, "Update Outstanding for Self", link changes made in QuickBooks (15 Dec) | [Reconciliation](reconciliation.md) |
| **Journal Entry** push and pull, and Payment Entries that pay a Journal Entry (15 Dec) | [Journal Entry](journal-entry.md) |
| **Net balance per party** in the balance check (15 Dec) | [Balance check](balance-check.md) |

Still not synced for Journal Entries: rows in two or more currencies, and parties other than Customer and Supplier (a Sync Issue says so).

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
