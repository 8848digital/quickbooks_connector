# Troubleshooting

Symptoms you may see, why they happen, and how to fix them. Most problems also show up as a Sync Issue on the [Sync Dashboard](sync-dashboard-and-sync-issues.md), with the reason.

## 1. Connection and pull

| Symptom | Cause | Fix |
|---|---|---|
| "Not connected to QuickBooks", token errors, 401 | The access token couldn't be refreshed. | Quickbooks Setting > **Refresh Tokens**, then **Test Connection**. If it still fails, **Connect to QuickBooks** again. |
| Connect opens an Intuit error about the redirect URI | **Redirect URI** differs from the Intuit app. | Make them exactly the same. See [Installation](installation-and-connecting.md). |
| Nothing new after **Pull from QuickBooks** | QuickBooks saved the record a few seconds late, or it wasn't saved. | Wait 10 seconds and pull again. Check that you clicked **Save** in QuickBooks. |
| "Another pull is already running; try again in a minute" | The 5-minute job or another user is pulling. | Wait a minute and press again. |
| A row shows *Failed* in the pull window | That record couldn't be brought in. | Open the Sync Dashboard: the issue gives the reason. Fix it and click **Retry**. |

## 2. Push

| Symptom | Cause | Fix |
|---|---|---|
| Invoice or bill submitted in ERPNext but not in QuickBooks | Auto push is off. | Tick **Auto Push Sales Invoice on Submit** / **Auto Push Purchase Invoice on Submit**, or use **QuickBooks > Push to QuickBooks** on the document. |
| Payment Entry stays **Pending** | The background job hasn't run: workers stopped. | Start the bench workers. Then reload the form; or use **Push to QuickBooks**. |
| Payment Entry **Error** "Not supported yet: …" | Shareholder party, taxes, deductions on a supplier advance or a refund, or taxes, deductions or a foreign currency on an employee payment. | Not built yet. Enter it in QuickBooks by hand, then **Ignore** the issue. See [Limitations and roadmap](limitations-and-roadmap.md). |
| Journal Entry or Payment Entry **Error** "Not supported yet: employee … on account …, which is linked to QuickBooks Accounts Payable" | QuickBooks allows only a vendor on A/P and only a customer on A/R. | Link the account to another QuickBooks account type (e.g. *Other Current Assets* for advances) in **Quickbooks Setting → Account Links**, then **Retry**. See [Employees](employees.md#4-employees-on-transactions). |
| Internal Transfer **Error** "QuickBooks doesn't allow transfers between currencies — use a Journal Entry" | The two accounts are in two different foreign currencies (a Payment Entry submitted before 0.4.2; Submit now stops it). | Cancel the Payment Entry and book the move as a Journal Entry. |
| Sync Issue on a Payment Entry: "QuickBooks rule: …" (orange message "QuickBooks will refuse this payment" on save) | The bank account is in a third currency, a customer payment goes into a credit card account, or a transfer is between two foreign currencies. Nothing was sent to QuickBooks. | Cancel the Payment Entry, amend it with the account the message names, and submit it again. See [Payment Entry](payment-entry.md#payments-quickbooks-refuses). |
| Sales Invoice **Error** "Not supported yet: a paid (POS) return …", "… not fully paid …", "… more than one account …" | A POS invoice that QuickBooks can't take as one sales receipt. | Cancel and amend it: one payment account, paid in full, no write-off. A POS return: make the return against an unpaid invoice, or record the refund in QuickBooks. |
| "… the name is already used by another QuickBooks customer, vendor or employee" (or "… by a QuickBooks customer, vendor or employee") | Customers, vendors and employees can't share a name in QuickBooks. | Rename the ERPNext customer, supplier or employee, then **Retry**. |
| "QuickBooks can't make vendor … inactive while it has an open balance" (orange message) | The supplier has open bills in QuickBooks. | Untick **Disabled**, Save; cancel or pay the open bills; tick **Disabled** again. The Sync Issue closes by itself. |
| Bill payment fails: the account is not a bank or credit card account | The ERPNext account maps to a QuickBooks account of another type (for example Undeposited Funds). | Add a row in **Account Links** that maps it to a QuickBooks bank or card account. |
| A QuickBooks account is missing for a payment | No account with the same name and no Account Link. | Add an **Account Links** row, or create the account in QuickBooks with the same name. |
| Error mentions a closed accounting period | The posting date is in a period closed in QuickBooks or ERPNext. | Open the period, or use a date in an open period, then **Retry**. |
| Invoice status **Synced with Warning** | QuickBooks' sales tax differs from ERPNext's. | Compare the tax on both invoices. See [US sales tax](us-sales-tax.md). |
| **Synced with Warning** and a Sync Issue "Total check: QuickBooks … total is …, ERPNext total is …" | The QuickBooks record's total differs from ERPNext's, for example a UK invoice with a discount, or an item line QuickBooks changed. | Compare both documents, fix the wrong one (amend in ERPNext, or edit in QuickBooks), then **Mark Resolved**. |
| A bill for a **paid** Purchase Invoice (**Is Paid**) is open in QuickBooks | It was pushed before version 0.7.2, which sends paid invoices as expenses. | Ask the administrator to run the #55 repair (it deletes the bill and sends the invoice as an expense). A bill with a payment applied in QuickBooks is left for you to fix by hand. |

## 3. Credits and balances

| Symptom | Cause | Fix |
|---|---|---|
| Credit memo unapplied in QuickBooks; ERPNext asks you to reconcile later | **Update Outstanding for Self** was ticked on the credit note. | Expected: both systems keep the credit open. Make the credit note with it unticked to apply it at once, or allocate it in a Payment Entry. |
| A credit was applied to **another** invoice in QuickBooks | QuickBooks' **Automatically apply credits** is on: it applies credits to the oldest open invoice. | Turn it off in QuickBooks (**Settings > Account and settings > Advanced > Automation**). The pull follows what QuickBooks did, so both systems still agree. |
| A pulled payment fails: "QuickBooks CreditMemo … applied by Payment … is not in ERPNext" | The credit memo or the invoice it was applied to isn't in ERPNext. | Pull or import the missing document (**Import from QuickBooks**), then **Retry**. |
| Balance check shows a mismatch | See [Balance check](balance-check.md). | |

## 4. Items and quantities

| Symptom | Cause | Fix |
|---|---|---|
| Quantity like 3.5 refused | The item is a stock item with stock movements, and its unit must be a whole number. | Use a whole quantity, or allow fractions on the unit. Items without stock movements are moved to the unit **QuickBooks Unit** automatically. |
| "UOM Nos cannot be removed from the Item as Item Price … uses it" | Older versions couldn't move an item with prices to **QuickBooks Unit**. | Fixed: the item's prices move with it. Pull again. |
| "QuickBooks invoice … has no lines ERPNext can use" | The QuickBooks invoice has only description or subtotal lines (seen on Intuit sample data). | Add a product line in QuickBooks, or **Ignore** the issue. |

## 5. Still stuck

1. Open the Sync Issue and read **Details**.
2. Open **Quickbooks Sync Log** for the full request and answer.
3. Run the [balance check](balance-check.md) to see what differs.

## Related topics

- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Balance check](balance-check.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
- [Settings reference](settings-reference.md)
