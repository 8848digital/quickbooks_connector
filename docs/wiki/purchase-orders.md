# Purchase orders

A submitted ERPNext **Purchase Order** can be sent to QuickBooks as a **Purchase Order**. The sync goes one way, from ERPNext to QuickBooks. ERPNext stays the place where orders are made, received and billed.

:::note
QuickBooks has purchase orders only in **QuickBooks Online Plus** and **Advanced**, and only with **Purchase orders** turned on (**Settings > Account and settings > Expenses > Purchase orders**). Without them, the push stops with a Sync Issue that says so. Nothing else is affected.
:::

## 1. What is sent

| ERPNext Purchase Order | QuickBooks Purchase Order |
|---|---|
| Supplier | Vendor. A missing vendor is created first when **Create missing masters in QuickBooks** is on. |
| Items: item, description, quantity, rate, expense account | One line per item, on the row's expense account, as on a bill ([Item lines or account lines](purchase-invoice-and-debit-notes.md#item-lines-or-account-lines)). |
| Taxes, charges, rounding (US) | Sent as on a bill: a sales tax line, one line per charge, a rounding line. |
| **Date** | Purchase order date |
| **Required By** | Due date (expected date) |
| **Shipping Address** | Ship to |
| **Terms** (plain text) | Memo (printed on the purchase order) |
| Purchase Order number | Purchase order number (shortened above 21 characters, as for other documents) |
| Currency and exchange rate | Currency and exchange rate |
| Cost centers / location | Class on each line / Location, when **Classes and Locations** are on ([Classes and locations](classes-and-locations.md)) |
| Status **Closed**, or fully billed | Status **Closed**. Otherwise **Open**. |
| Purchase Invoices made from it | Listed in the **private note**, with their QuickBooks bill numbers |

The total that QuickBooks saved is compared with the ERPNext **Rounded Total** (else the **Grand Total**). A difference gives the status **Synced with Warning** and a **Total Mismatch** Sync Issue ([total check](sync-dashboard-and-sync-issues.md#error-types)).

## 2. Three ways to push

| Way | How |
|---|---|
| Automatically | Tick **Auto Push Purchase Order on Submit** in Quickbooks Setting (off by default). The push runs a few seconds after you submit, in the background. |
| One order | On a submitted Purchase Order, click **QuickBooks > Push to QuickBooks** (or **Update in QuickBooks** once it is there). |
| Many orders | In the Purchase Order list, select the orders and click **Actions > Push to QuickBooks**. With nothing selected, every submitted order not yet in QuickBooks is sent (up to 1,000). |

The form header shows **QuickBooks: Synced (Open)**, **Synced (Closed)**, **Pending**, **Error**, **Skipped**, **Closed** or **Deleted**. The fields are in the **QuickBooks** section at the bottom: QuickBooks PO ID, QuickBooks PO Status, sync status, last sync and the error.

Orders of another company than the one linked to QuickBooks are **Skipped**.

## 3. Billing: how QuickBooks shows the order billed

In QuickBooks, a bill can be linked to a purchase order so that the order shows its lines billed. **The QuickBooks API doesn't allow this link.** We tested it in the sandbox: a bill line linked to a purchase order is refused or silently dropped. So the connector does this instead:

| In ERPNext | In QuickBooks |
|---|---|
| A Purchase Invoice made from the order is pushed as a bill | The bill is a normal bill. The purchase order's **private note** lists the invoice and its bill number. The order stays **Open**. |
| The order is **fully billed** (% Billed = 100) | The purchase order is set to **Closed**. |
| A bill is cancelled and the order is no longer fully billed | The purchase order is **re-opened** and the note is updated. |

In QuickBooks, the purchase order lines don't show as received or billed, and the bill doesn't show **Linked transactions**. Use ERPNext for **% Received** and **% Billed**.

## 4. Close, re-open, cancel and amend

| Action in ERPNext | QuickBooks |
|---|---|
| **Close** (Status > Close) | The purchase order is set to **Closed**. The note says "Closed in ERPNext." |
| **Re-open** | Set to **Open** again (unless it is fully billed). |
| **Cancel** | The purchase order is **deleted**. What it was is recorded in a comment and the Sync Log. ERPNext lets you cancel an order only after its Purchase Invoices are cancelled, so their bills are gone from QuickBooks too. |
| **Cancel**, while a bill of it is still in QuickBooks (rare: for example the bill's delete failed) | The purchase order is **closed**, not deleted, so the bill keeps its history. The note says "Cancelled in ERPNext." |
| **Amend** and submit | A **new** QuickBooks purchase order is created when the old one was deleted (the usual case). If the old one was only closed, it is updated with the new lines and opened again. An amendment is always sent, whatever the auto push setting says. |

A status update that fails opens a Sync Issue. **Retry** on the issue sends the status again.

## 5. Example: order, part bill, full bill

1. Purchase Order for **Tim Philip Masonry**: 10 × *Pump* at $10 and 1 × *Fountain* at $125 ($225). **Submit**, then **QuickBooks > Push to QuickBooks**.
   **Expected:** QuickBooks purchase order, $225, status **Open**, same number as the Purchase Order.
2. **Create > Purchase Invoice** from the order, keep only 4 pumps ($40). Submit and push.
   **Expected:** QuickBooks bill $40. The purchase order stays **Open**; its note says "Billed in ERPNext by ACC-PINV-… (QuickBooks Bill …)".
3. **Create > Purchase Invoice** again for the rest (6 pumps and the fountain, $185). Submit and push.
   **Expected:** a second bill, $185. The Purchase Order is 100% billed, so the QuickBooks purchase order is **Closed** and its note lists both bills.

## 6. What is not synced

| Not synced | Why, and what happens |
|---|---|
| Edits made in QuickBooks to a purchase order sent from ERPNext | Not pulled. The next push from ERPNext overwrites them: **ERPNext wins**. |
| Purchase orders made in QuickBooks | Not imported into ERPNext. (An optional pull is on the backlog.) |
| **Purchase Receipts** | QuickBooks has no receipt record. **% Received** is only in ERPNext. |
| The link from a bill to its purchase order | Not allowed by the QuickBooks API (section 3). |
| A **Payment Entry** that refers to a Purchase Order (an advance) | Unchanged: sent as an **unapplied** amount, as before ([Payment Entry](payment-entry.md#8-not-supported-yet)). |

## Related topics

- [Purchase Invoice and debit notes](purchase-invoice-and-debit-notes.md)
- [Settings reference](settings-reference.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
