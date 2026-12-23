# Limitations and roadmap

What QuickBooks itself doesn't allow, what the connector doesn't do yet, and the QuickBooks settings we recommend.

## 1. What QuickBooks can't do

| QuickBooks limit | What the connector does instead |
|---|---|
| A **Bill**, **Vendor Credit**, **Credit Memo**, **Bill Payment** or **Transfer** can't be voided. | Cancelling in ERPNext **deletes** it in QuickBooks, after recording what it was in a comment and the Sync Log. |
| A customer **Payment** can't be voided through the connection. | It is **set to $0**, which frees the invoices the same way. |
| A customer or vendor can't be made inactive while it has an open balance. | The other changes are saved; a Sync Issue explains why it stays active. |
| A customer and a vendor can't share a name. | The push fails with "… the name is already used by another QuickBooks customer, vendor or employee"; rename and Retry. |
| An **employee** can't be on an Accounts Receivable or Accounts Payable line (only customers and vendors), and has no currency. | An employee row on an account linked to A/R or A/P stops with the fix (link the account to another type); employee payments are in the company currency. See [Employees](employees.md). |
| **Employees** can't be deleted, only made inactive. | Set the ERPNext status to Left or Inactive; it is sent as inactive. |
| A transfer between two **different foreign currencies** (EUR → GBP) is refused. (USD ↔ EUR is accepted when sent in EUR.) | The push stops with "QuickBooks doesn't allow transfers between currencies — use a Journal Entry". |
| The **sales tax payment** API is "not supported for this region" (US). | Sales tax payments are found in the Transaction List report and pulled as Journal Entries. |
| A **refund receipt** needs item lines. | A refund pushed from ERPNext is a **Check** (customer) or **Deposit** (supplier), linked to its credit or debit note. |
| Reference numbers longer than **21 characters** are refused. | Longer numbers are shortened automatically. |
| Multicurrency can't be turned off once on. | Test on a sandbox first. |
| A **Bill** or **Vendor Credit** has no discount line. | Each line is sent after the invoice discount. |
| An invoice line always needs an item. | Freight and other charges go on a service item **ERPNext charge - <account>**, made when first needed. |
| An **invoice line can't carry its own income account**: the income account comes from the QuickBooks item. | Since 0.10.4 the connector keeps them aligned: the side that made the item sets its income account (an item made in ERPNext sends it to QuickBooks; an item made in QuickBooks sets the ERPNext Item Default). See [Balance check](balance-check.md). |
| A **bill can't be linked to a purchase order** through the API (the link is refused or dropped). | The purchase order is **closed** when the ERPNext order is fully billed, and its note lists the bills. See [Purchase orders](purchase-orders.md). |
| **Purchase orders** need QuickBooks Online Plus or Advanced, with purchase orders turned on. | Without them the push stops with a Sync Issue that says so. |
| QuickBooks has **no receipt record** for goods received. | Purchase Receipts are not sent; **% Received** is only in ERPNext. |
| **Sales orders** are not a QuickBooks Online record. | Sales Orders stay in ERPNext. A payment's Sales Order reference is sent as an unapplied amount. |
| QuickBooks has **no API for leads**. | Leads are managed in ERPNext. |
| **Item receipts** exist only in QuickBooks Desktop. | Purchase Receipts stay in ERPNext (see the receipt row above). |
| **Payroll** (paychecks, payroll liabilities, pay items) is not in the QuickBooks Accounting API. Intuit's Payroll API is for approved partners only. | Run payroll in QuickBooks or ERPNext; bring the totals over as a Journal Entry. Employees themselves are synced: see [Employees](employees.md). |
| **1099 forms** and the 1099 account mapping are not in the API. | The vendor's 1099 flag and tax ID are synced; file the forms in QuickBooks (Expenses > Contractors > Prepare 1099s). |
| **Delayed charges and delayed credits** are not in the API. | Use an invoice or a credit memo. |
| **Projects** can't be created through the Accounting API (it only reads the project flag of a customer). | Projects stay in ERPNext. |

## 2. Not built yet

| Not built yet | What happens today |
|---|---|
| A paid (**Is Paid**) **debit note** (money back into the account) | "Not supported yet" Sync Issue. |
| A paid (**Is POS**) **return** as a QuickBooks refund receipt | "Not supported yet" Sync Issue. |
| A **write-off** on a paid (POS) Sales Invoice | "Not supported yet" Sync Issue. |
| Refund allocations changed **after** the refund was sent | Not sent again: cancel and amend the refund. |
| A **sales tax payment deleted** in QuickBooks | QuickBooks doesn't report it: cancel its Journal Entry by hand. |
| Merging records, sub-customers / jobs, sub-accounts | Not synced. A merge opens a "Not supported yet" Sync Issue. |
| Classes and locations on bill payments, deposits and transfers | Not sent or read. Customer payments have none in QuickBooks. |
| Discount, charges, rounding and write-off lines in the **UK** region | Not sent. The document still syncs, but shows **Synced with Warning** and a **Total Mismatch** Sync Issue with the difference ([total check](sync-dashboard-and-sync-issues.md#error-types)). Correct the QuickBooks document by hand. |
| Stock quantities, cost of goods sold, inventory value | Not synced: ERPNext owns stock (decision in the go-live runbook). |
| **Webhooks** (an instant pull) | Pull every 5 minutes or on the button. |
| Purchase orders **made in QuickBooks** | Not imported into ERPNext (an optional pull is on the backlog). |
| **Edits in QuickBooks** to a purchase order sent from ERPNext | Not pulled: the next push from ERPNext overwrites them. |
| A Payment Entry that refers to a **Purchase Order** | Sent as an **unapplied** amount, as before. |

Journal Entries: rows in two different foreign currencies are not sent (QuickBooks refuses them), nor parties other than Customer, Supplier and Employee (a Sync Issue says so).

What was built, and when: see the [Changelog](changelog.md).

## 3. Recommended QuickBooks settings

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
