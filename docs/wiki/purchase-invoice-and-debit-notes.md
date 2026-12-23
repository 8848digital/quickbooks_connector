# Purchase Invoice and debit notes

A submitted Purchase Invoice becomes a QuickBooks **Bill**. A **paid** Purchase Invoice (**Is Paid** ticked) becomes a QuickBooks **Expense** (entity *Purchase*), see [section 6](#6-paid-purchase-invoices-is-paid). A debit note (Purchase Invoice return) becomes a QuickBooks **Vendor Credit**.

## 1. Where to see the sync

The QuickBooks fields are at the top of the Purchase Invoice form: **QuickBooks Sync Status** (Pending, Synced, Synced with Warning, Error, Voided, Deleted), **QuickBooks Sync Error**, **QuickBooks Bill ID**, **QuickBooks Entity** (Bill, VendorCredit or Purchase), **QuickBooks Doc Number** and **QuickBooks Last Sync**.

In the **Purchase Invoice list**, the status indicator stays ERPNext's own (Paid, Unpaid, Overdue…), or **Sync Error** when the push failed. **QuickBooks Sync Status** is a list column and a filter.

## 2. Push a bill

| Way | How |
|---|---|
| Automatically | Tick **Auto Push Purchase Invoice on Submit** in Quickbooks Setting. |
| One bill | On a submitted Purchase Invoice without a QuickBooks ID, click **QuickBooks > Push to QuickBooks**. |
| Several bills | In the Purchase Invoice list, select them, then **Actions > Push to QuickBooks**. |

### Item lines or account lines

Each line is booked to the same account as in ERPNext: the row's **Expense Account**, mapped to its QuickBooks account (Account Links, else an account with the same name, else a new one). QuickBooks books an item line to the **item's** expense account, not to an account on the line, so:

| ERPNext row | QuickBooks bill line |
|---|---|
| Item in QuickBooks whose expense account **is** the row's account | Item line (the item, quantity and price) |
| Item in QuickBooks with another expense account | Account line on the row's account. Description: item name, description and quantity × rate, for example `Pump: Garden pump (4 x 10.00)` |
| Item that is not in QuickBooks, or can't be purchased there | Account line on the row's account |
| Row on an **asset** account (a laptop on *Office Equipment*, a prepaid on *Prepaid Expenses*) | Account line on that asset account, so an asset is never booked as an expense in QuickBooks |
| Row on a **stock or clearing** account: account type *Stock*, *Stock Received But Not Billed* or *Asset Received But Not Billed*, or the company's inventory / received-but-not-billed accounts | As before: item line when the item can be purchased in QuickBooks, else the default expense account. ERPNext owns stock and Purchase Receipts are not synced, so a line on these accounts would leave a balance in QuickBooks that never clears. |

The same rule applies to debit notes (Vendor Credits), paid invoices (Expenses) and [Purchase orders](purchase-orders.md). To keep item lines, give each QuickBooks item the same expense account as the ERPNext item.

### Discount, charges, rounding and write-off (US)

The QuickBooks bill's balance equals what ERPNext owes the supplier:

| ERPNext | QuickBooks bill |
|---|---|
| **Additional Discount** | Each line is sent after the discount (QuickBooks bills have no discount line). |
| A row in **Purchase Taxes and Charges** that is not sales tax (freight) | An account line on that row's account. A *Deduct* row is negative; a *Valuation* row is not sent (it doesn't add to the bill). |
| A **tax** row (account type *Tax*, for example *ST 6% - UTC*) | An account line "Sales tax" on the QuickBooks account of that row's account (Account Links, else the same name, else a new account). QuickBooks US bills have no sales tax. Before 0.10.2 the tax went on the items' expense account: see the repair in the changelog. |
| **Rounding Adjustment** | An account line on the company's **Round Off** account. |
| **Write Off Amount** | A negative account line on the write-off account. |

**Example:** Items 100, freight 15, **Write Off Amount** 5. ERPNext grand total 115, outstanding 110. QuickBooks bill: lines 100, 15 and −5, balance **$110**.

After the push the totals are compared; a difference sets **Synced with Warning** and opens a *Total Mismatch* Sync Issue.

### Example

1. Create a Purchase Invoice: Supplier **Greenleaf Nursery**, Item **HOSE-01**, Qty 2, Rate 25.
2. Enter **Supplier Invoice No** `GL-1`.
3. Click **Save**, then **Submit**.

**Expected result**
- **ERPNext:** total $50, QuickBooks Sync Status **Synced**, QuickBooks Bill ID filled.
- **QuickBooks:** **Expenses > Vendors** lists `Greenleaf Nursery`. A Bill of $50 with the item line `HOSE-01`.

## 3. Cancel a bill

1. Open the Purchase Invoice.
2. Click **Cancel** and confirm.

**Expected result**
- **ERPNext:** QuickBooks Sync Status **Deleted**. A comment records what the bill was (QuickBooks ID, number, amount, date) before it was deleted.
- **QuickBooks:** the Bill is **deleted**. QuickBooks can't void a bill.

## 4. Amend a bill

1. Open the cancelled Purchase Invoice.
2. Click **Amend**, change what you need, then **Save** and **Submit**.

**Expected result:** the amendment is always sent (even with auto push off). Because the old bill was deleted on cancel, a **new** Bill is created in QuickBooks. If it failed, use **QuickBooks > Update QB Bill**.

## 5. Debit notes

1. On a submitted Purchase Invoice, click **Create > Return / Debit Note**, then **Save** and **Submit**.
2. If auto push is off, click **QuickBooks > Create Vendor Credit in QB**.

**Expected result:** a QuickBooks **Vendor Credit** for the same amount; the button shows **Vendor Credit Synced ✓**. Cancelling the debit note **deletes** the Vendor Credit, with a comment first.

:::caution
QuickBooks won't make a vendor inactive while it has an open bill, and ERPNext won't cancel a bill of a disabled supplier. Cancel first, then disable.
:::

## 6. Paid Purchase Invoices (Is Paid)

A Purchase Invoice with **Is Paid** ticked is paid in the invoice itself, from its **Cash/Bank Account**. A Bill would show the supplier unpaid, so it is sent as a QuickBooks **Expense** (a *Purchase*): the same lines, tax, discount, charges, rounding and write-off as a bill, paid from the QuickBooks account of the **Cash/Bank Account**.

| ERPNext | QuickBooks expense |
|---|---|
| Supplier | Payee (vendor) |
| **Cash/Bank Account** | **Payment account**: the linked QuickBooks account. An ERPNext Cash account goes to **Undeposited Funds**. |
| Bank account, **Mode of Payment** with "Cheque" or "Check" in its name | Payment type **Check** |
| Bank account, any other Mode of Payment | Payment type **Cash** |
| Credit card account | Payment type **Credit Card** |
| Any other account (Undeposited Funds) | Payment type **Cash** |
| Remarks | Memo `ERPNext <invoice>: <remarks>` |
| Currency | The same currency and rate. The payment account must be in the company currency or the invoice currency. |

**Cancel** deletes the expense in QuickBooks, as for a bill. **Amend** creates a new expense (the old one was deleted on cancel). An amendment with **Is Paid** unticked becomes a Bill, and the other way round.

**Example:** a Purchase Invoice for $50 with **Is Paid** ticked, **Cash/Bank Account** `Checking - UTC`, **Mode of Payment** `Cheque`. QuickBooks: an **Expense** (type Check) of $50 from **Checking**, payee the supplier. The supplier has no open bill.

"Not supported yet" Sync Issue, nothing sent:
- an invoice that is not fully paid (outstanding not 0);
- no **Cash/Bank Account**;
- a payment account in a third currency (for example a EUR invoice paid from a GBP account);
- a paid **return** (**Is Paid** on a debit note: money back into the account). Make the return against an unpaid invoice, or record the refund in QuickBooks.

## Related topics

- [Payment Entry](payment-entry.md)
- [Customers, suppliers and items](customers-suppliers-and-items.md)
- [Bills, vendor credits, expenses and card refunds](bills-vendor-credits-and-expenses.md) (from QuickBooks)
- [Limitations and roadmap](limitations-and-roadmap.md)
