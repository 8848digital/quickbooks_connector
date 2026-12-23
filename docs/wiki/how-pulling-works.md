# How pulling works

The pull brings records created, changed, voided or deleted in QuickBooks into ERPNext, so work done in QuickBooks shows up in your ERPNext books.

## 1. Pull now

**Go to:** Quickbooks Setting > Sync > Pull from QuickBooks

1. Click **Sync > Pull from QuickBooks**.
2. Wait for the result window.

**Expected result:** a window "Pull from QuickBooks" with "Created *n*, updated *n*, skipped *n*, failed *n*" and a table: **Result**, **QB Number**, **QuickBooks**, **ERPNext Document** (with a link) and **Reason**.

The **Sync now** button on the Sync Dashboard does the same.

## 2. Pull automatically

**Go to:** Quickbooks Setting > QuickBooks → ERPNext Pull

1. Tick **Enable Auto Pull (every 5 minutes)**.
2. Click **Save**.

**Expected result:** every 5 minutes the connector pulls the changes since **Last Pull At**. Each run writes a "QuickBooks Pull" entry in the Sync Log.

:::tip
For a demo, keep auto pull **off** and press **Pull from QuickBooks** after each step, so the audience sees each change arrive.
:::

## 3. What "Created / Updated / Skipped / Failed" means

| Result | Meaning |
|---|---|
| Created | A new ERPNext document was made for a new QuickBooks record. |
| Updated | An existing ERPNext document was changed: remarks and SyncToken, an amendment, a cancel, or a payment moved. |
| Skipped | Nothing to do: already in ERPNext, same version as last time, our own push coming back, or out of scope. The **Reason** says which. |
| Failed | The record couldn't be brought in. A Sync Issue was opened with the reason; nothing half-done is left behind. |

## 4. What is pulled, and in which order

1. **Currencies** used by the QuickBooks company, with today's exchange rate.
   **Tax masters** (tax rates and tax codes), at most once an hour. See [US sales tax](us-sales-tax.md#4-tax-masters-from-quickbooks).
   **Customers, vendors, items and employees** changed in QuickBooks. See [Employees](employees.md).
2. **Documents**: Invoices, Credit Memos, Bills, Vendor Credits, Expenses (cash, check and card purchases, card refunds), Sales Receipts and Refund Receipts.
3. **Payments**: customer Payments, then Bill Payments, which allocate to the documents above.
4. **Bank movements**: Deposits, Transfers (also sales tax payments), Credit Card Payments. See [Bank, cash and card movements](bank-cash-and-card-movements.md).
5. **Voids and deletes** since the last pull.

Customers, vendors, employees, items, accounts and tax accounts a document needs are created on the way, or linked when a record with the same name exists. With [classes and locations](classes-and-locations.md) on, so are its cost centers and locations.

## 5. Which period

- **Last Pull At** is the point the next pull starts from. Each pull moves it forward.
- Each pull also looks 5 minutes further back, so a record QuickBooks saved a moment late is not missed. Records already in ERPNext are skipped.
- If **Last Pull At** is empty, the first pull starts from the **Sync Start Date**, else from 30 days ago.
- To bring in older history once, use **Import from QuickBooks**. See [Initial setup and first import](initial-setup-and-first-import.md).

## 6. One pull at a time

The button and the 5-minute job never run together. If you press the button during a pull, you see "Another pull is already running; try again in a minute".

## 7. No loops

- A document created or changed by the pull is never pushed back to QuickBooks.
- A record ERPNext pushed comes back in the next pull with the same SyncToken and is skipped ("own push from ERPNext (same SyncToken)").
- A QuickBooks document carrying the number of an ERPNext document is treated as ERPNext's own, unless that ERPNext document is linked to another QuickBooks record **and** belongs to another party.
- Every record is pulled inside its own save point: a failure rolls back that record only, and the pull goes on with the next one.

## Related topics

- [Invoices, credit memos and sales tax](invoices-credit-memos-and-sales-tax.md)
- [Bills, vendor credits, expenses and card refunds](bills-vendor-credits-and-expenses.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
