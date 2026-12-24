# Changelog

What changed in the connector, newest first.

## 24 Dec 2026: Old module paths removed (0.12.0)

- **Developers:** the shims kept at the old module paths after #99 are removed: `qb_pull.py`, every `qb_*.py`, `reconcile*.py` and `test_guard.py`. `api.py` keeps only `oauth_callback`, the OAuth redirect URI registered with Intuit, which does not change. Use the new paths, for example `quickbooks_connector.reports.reconcile.run`. See [Developer reference](developer-reference.md#old-module-paths). (#102)
- **Changed:** the four scheduled jobs (token refresh, daily sync, 5-minute pull, retries) run from their new paths. `bench migrate` renames their Scheduled Job Type rows and keeps their last run, Stopped flag and log history, so no job runs twice or is skipped.
- **Updating:** pause the scheduler while the code and the database differ, so no job runs by an old path in between:
  `bench --site <site> scheduler pause`, update the code, `bench --site <site> migrate`, restart, `bench --site <site> scheduler resume`. A job that fell due during the pause runs once after the resume.

## 24 Dec 2026: A location set on the rows reaches QuickBooks (0.11.1)

- **Fixed:** a location set only on the item rows of a Purchase Invoice (or a Sales Invoice, credit or debit note) was not sent: the push read only the header's QuickBooks Location, and QuickBooks keeps one location per document. Now the header location is sent, else the location the rows share. Rows with different locations and no header location send none, and a comment on the document says why. The pull's edit check uses the same rule. Example: ACC-PINV-2026-00249 (*Boston* on its item row). See [Classes and locations](classes-and-locations.md#3-where-they-go). (#108)

## 24 Dec 2026: Employees (0.11.0)

- **New:** ERPNext Employees and QuickBooks Employees follow each other both ways: name, email, mobile, current address, status (Left with the relieving date ↔ inactive with the release date) and employee number. Same snapshots and conflict rule as customers. An employee is linked by display name or created on the other side when it is first needed; new QuickBooks employees come in with the pull (inactive ones only when a transaction needs them). See [Employees](employees.md). (#104)
- **New:** party type **Employee** on Journal Entry rows, pushed and pulled (it used to stop with "Not supported yet"). A Payment Entry to an employee is a QuickBooks **Check**, from an employee a **Deposit**. Expenses, checks and deposits pulled with an employee get that employee in ERPNext. QuickBooks allows only customers on A/R and vendors on A/P: an employee row there stops with the fix. (#104)
- **Changed:** the QuickBooks Entity Map has the new entity **Employee** (run `bench migrate`).
- Payroll stays out: the QuickBooks API has none ([Limitations and roadmap](limitations-and-roadmap.md)).

## 23 Dec 2026: Code in sub-packages (0.10.9)

- **Developers:** the code moved from long modules at the top of the package into sub-packages by area: `core/`, `masters/`, `tax/`, `sales/`, `purchases/`, `payments/`, `journals/`, `pull/`, `reports/` (and `attachments/` for the next feature). `api.py` (about 4,300 lines) and `qb_pull.py` (about 1,700) are split into files of one job each. Tests mirror the packages. Nothing changes for users. (#99)
- The old module paths keep working: scheduled jobs, the OAuth redirect URI registered with Intuit (`quickbooks_connector.api.oauth_callback`), pages opened before the update and `bench execute` commands in older notes. A test checks every one. See [Developer reference](developer-reference.md#old-module-paths).
- `bench execute` commands in this guide name the new modules, for example `quickbooks_connector.reports.reconcile.run`.

## 23 Dec 2026: What QuickBooks can't do (0.10.8)

- **Docs:** [Limitations and roadmap](limitations-and-roadmap.md) lists what the QuickBooks Online API can't do, with what to do instead: item receipts (QuickBooks Desktop only), payroll, 1099 forms, sales orders, delayed charges and credits, leads, project creation. The roadmap issue text is up to date. (#100)

## 23 Dec 2026: 1099 contractors (0.10.7)

- **New:** a supplier's **Is IRS 1099 reporting required for supplier?** and **Tax ID** follow the QuickBooks vendor's **Track payments for 1099** and tax ID, both ways, with the same snapshots and conflict rule as the other supplier fields. QuickBooks shows only the last digits of a tax ID: a masked tax ID is never written to ERPNext, and a changed one leaves a comment on the supplier. The full tax ID is sent only when it changed in ERPNext. 1099 forms are filed in QuickBooks. See [Customers, suppliers and items](customers-suppliers-and-items.md#6-1099-contractors). (#97)
- **Developers:** new code goes into sub-packages by area (`masters/`, `sales/`, `purchases/`, …): see [Developer reference](developer-reference.md#code-layout).

## 23 Dec 2026: Wiki publishes again (0.10.6)

- **Fixed:** the wiki publish stopped at the 0.10.3 entry below: it linked to the go-live runbook, which is not a wiki page. The entry names the file instead. (#95)

## 23 Dec 2026: Classes stay on the right rows (0.10.5)

- **Fixed:** a Sales Invoice with freight (or a rounding) pulled from QuickBooks put the class of each line on the item row before it: the freight line is a taxes-table row in ERPNext, not an item row. Example: ACC-SINV-2026-00352-4, *Cappuccino* on `Main - UTC` while its QuickBooks line has class *West*. Now each item row takes the class of its own line, the freight row the class of its charge line, and a class removed in QuickBooks gives the default cost center. (#93)
- **Fixed:** the edit check counted the class of charge and US purchase tax lines in QuickBooks but not the cost center of their rows in ERPNext, and with *One to entire transaction* compared the header class with each row. A document that did not change could be amended for "class", and a class changed on a freight line was not seen. Now both sides count the same lines. (#93)
- **Fixed:** a Journal Entry amended from QuickBooks put back the cost center of the original row, so a class changed or removed in QuickBooks was lost. Now the QuickBooks class wins; the old cost center stays only when it is the default and QuickBooks has no class. (#93)
- **Check:** `quickbooks_connector.repairs.issue_93_class_check.run` lists the documents whose classes or location differ from QuickBooks. Read-only.
- The header **Cost Center** of a Sales / Purchase Invoice is not a class (ERPNext books only the A/R or A/P on it): see [Classes and locations](classes-and-locations.md#3-where-they-go).

## 23 Dec 2026: The item's income account follows the side that made it (0.10.4)

- **Fixed:** a QuickBooks invoice line books to the item's income account, but the connector never set it from ERPNext, and the pull never set the ERPNext income account from QuickBooks. Sales went to *Sales* in ERPNext and to *Sales of Product Income*, *Design income* or *Landscaping Services* in QuickBooks. Now the side that made the item (Entity Map origin) owns its income account:
  - **made in ERPNext:** a new item, and an item whose income account changes, gets the QuickBooks account of its ERPNext income account (Item Default, Item Group default, Brand default, company default). Without a QuickBooks account for it, the setting **Income Account ID for New Items** is used as before;
  - **made in QuickBooks:** QuickBooks is not changed; the pull sets the ERPNext **Item Default** income account (for the company) to the ERPNext account of the item's income account, created like other pulled accounts when missing.
  - *ERPNext charge - …* items are left alone. The income account is part of the item snapshots; snapshots from before this version are not seen as a change. Invoices already posted keep their accounts. (#91)
- **Repair:** `quickbooks_connector.repairs.issue_91_item_income_accounts.run` lists every linked item and what changes on which side (and the ERPNext accounts it creates). Dry run by default.

## 23 Dec 2026: Go-live rule for sales tax and purchase tax accounts (0.10.3)

- **Docs:** the go-live runbook (`docs/GO_LIVE_RUNBOOK.md`, 2.4) asks for two separate ERPNext accounts: sales tax payable (a liability linked to the tax agency's QuickBooks account) and purchase tax (an expense, or in the item cost). One account for both can't match QuickBooks. (#89)

## 23 Dec 2026: Purchase tax goes to the tax row's account (0.10.2)

- **Fixed:** a US Purchase Invoice, debit note, paid invoice (Expense) or Purchase Order with tax was sent with one line "Sales tax" on the expense account of the items (for example Cost of Goods Sold), while ERPNext books the tax on the tax row's account. Now each tax row is a line "Sales tax" on the QuickBooks account of the row's account (Account Links, Entity Map, the same name, else a new account), with the row's class, as for item and charge rows. A *Deduct* tax row is negative, a *Valuation* row is not sent. The pull's edit check counts all these lines as the tax. (#87)
- **Repair:** `quickbooks_connector.repairs.issue_87_purchase_tax_lines.run` lists the documents pushed from ERPNext whose tax lines are not on the tax account, and with `dry_run=0` moves the lines in QuickBooks. A tax account with no QuickBooks account yet is created, as the push does. Dry run by default.
- Use separate ERPNext accounts for sales tax payable and purchase tax: one account used for both (for example *ST 6% - UTC*) gets one QuickBooks account for both, and the sales tax side goes to the tax agency's liability account in QuickBooks.

## 23 Dec 2026: Same-name accounts match only an account of the same kind (0.10.1)

- **Fixed:** QuickBooks can have several accounts with the same short name, for example *Truck:Depreciation* (fixed asset) and *Depreciation* (other expense), or an expense and an income *Plants and Soil*. The push took the first one, so `Depreciation - UTC` was linked to *Truck:Depreciation*. The pull put a QuickBooks line on an income *Plants and Soil* on the expense account `Plants and Soil - UTC`. Now the same-name match takes only an account of the same kind (asset, liability, equity, income, expense) and a top-level account first. When the ERPNext account with the name is of another kind, the pull uses (or creates) an account with the full QuickBooks name, for example `Truck Depreciation`. The Trial Balance Check uses the same rule. (#85)
- **Repair:** `quickbooks_connector.repairs.issue_85_account_links.run` adds the Account Links of the same-name accounts, links `Depreciation - UTC` to *Depreciation*, and lists the documents on each account with the QuickBooks accounts on their lines. Dry run by default.

## 22 Dec 2026: Trial Balance and Profit and Loss check (0.10.0)

- **New:** a read-only check of every account: the QuickBooks **Trial Balance** (as of a date) or **Profit and Loss** (a date range) against the ERPNext general ledger, per linked account, with the difference, its likely cause (unlinked account, stock and cost of goods sold owned by ERPNext, income account from the QuickBooks item, opening balances, exchange differences, records not synced) and the documents behind it. In the QuickBooks workspace as the report **Trial Balance Check**, and as the last block of `reconcile.run`. Large companies are read in parts, below the QuickBooks 400,000-cell report limit. See [Balance check](balance-check.md#4-trial-balance-and-profit-and-loss).
- A parent account (with sub-accounts) is compared on its own amount in the Profit and Loss too, and its document list leaves out the sub-accounts. A document that is in both systems but on another account is named as such, not as "not pulled" or "not synced". A Profit and Loss account linked to a Balance Sheet account gets its own cause. The documents of all differing accounts are read in one General Ledger request a month (about 12 requests for a year instead of one per account and month), so the report no longer times out. The report runs in the background (prepared report, up to 30 minutes). QuickBooks transactions are matched on type and id (Invoice 74 and Payment 74 are two transactions), and a $0 payment that applies a credit is found through its credit application. Documents that are zero on the account (voided, $0 link payments) are no longer listed.
- After the update, run `bench migrate` (new report and workspace shortcut).

## 22 Dec 2026: The tax template survives an edit in QuickBooks (0.9.4)

- **Fixed:** every taxed US invoice was sent with the setting's **US Sales Tax Code ID** (on the sandbox code 2, *California*, one rate of 8 %), whatever its template. After an edit in QuickBooks, QuickBooks calculated the tax again at that rate, and the pull put it on one row (`California - UTC`) without the template. Now an invoice whose template came from QuickBooks (`QBO - <tax code>`) sends that tax code, so QuickBooks keeps the template's rates.
- **Fixed:** the pull sets the template of the QuickBooks tax code and puts each tax line on its rate's account in the template's order. An amendment of an invoice pushed before this version keeps its template; QuickBooks' tax total is split over its rows by rate. See [US sales tax](us-sales-tax.md#5-tax-on-invoices-pulled-from-quickbooks). (#79)

## 22 Dec 2026: Pushed invoices are not amended after a payment (0.9.3)

- **Fixed:** a Sales Invoice made in ERPNext with freight (a charge row in Sales Taxes and Charges) or a rounding adjustment, and a Purchase Invoice with a write-off, was cancelled and amended (or flagged *Has Payments*) by the next pull after a payment was applied in QuickBooks, as if it had been edited there ("lines, tax"). The edit check now counts the lines the push adds as the rows they come from, compares the tax without the charges, and the total as sent. A real edit is still found. US region only, as the lines themselves. (#70)
- **Fixed:** an amendment from QuickBooks turned the freight into an item row *ERPNext charge - Freight and Forwarding Charges* and the template's tax rows into one row. Now the freight is a taxes-table row on its account again, and when the tax, charges and discount did not change in QuickBooks, the amendment keeps the template, the tax rows and the discount of the cancelled invoice. See [Edits, voids and deletes](edits-voids-and-deletes.md). (#70)
- Invoices already amended this way (for example ACC-SINV-2026-00299-1, ACC-SINV-2026-00330-1) are not changed: amend them by hand if the tax split matters.

## 22 Dec 2026: Journal entries made in ERPNext follow edits in QuickBooks (0.9.2)

- **Fixed:** a Journal Entry made in ERPNext and pushed to QuickBooks was never updated when its QuickBooks journal was edited: every pull skipped it as "own push from ERPNext Journal Entry". Now an edit of an amount, account, name or date cancels and amends it ("-1"), keeping the ERPNext remark, cost centers and accounts of the unchanged rows; any other edit only updates the sync token. A Journal Entry with rows that reference invoices or bills gets a Sync Issue *Has Payments* instead (amend it by hand). Deletes and voids are unchanged. See [Journal Entry](journal-entry.md#3-quickbooks--erpnext). (#78)

## 22 Dec 2026: Bill lines on the ERPNext row's account (0.9.1)

- **Fixed:** a Bill, Vendor Credit, Expense or Purchase Order line now lands on the same account as the ERPNext row's **Expense Account**. Before, an item line took the QuickBooks item's expense account, and an account line the first expense account linked to QuickBooks, so the QuickBooks P&L could differ from ERPNext. An item line is kept when the QuickBooks item books to the row's account; otherwise the row goes as an account line on its account, with quantity × rate in the description. Rows on asset accounts (Office Equipment, Prepaid Expenses) go on that account, so an asset is never booked as an expense. Rows on stock and clearing accounts (type Stock, Stock / Asset Received But Not Billed, the company's inventory account) are sent as before: ERPNext owns stock. See [Item lines or account lines](purchase-invoice-and-debit-notes.md#item-lines-or-account-lines).
- **Docs:** an invoice line can't carry its own income account in QuickBooks (it comes from the item): keep item income accounts aligned ([Limitations](limitations-and-roadmap.md)). The go-live runbook asks to set the company's Default Expense Account and Item Defaults first.

## 22 Dec 2026: Purchase Orders sent to QuickBooks (0.9.0)

- **New:** a submitted Purchase Order can be sent to QuickBooks as a **Purchase Order**: supplier, items, quantities, rates, expected date, ship-to, terms as the memo, currency, classes and location, taxes and charges as on a bill. New setting **Auto Push Purchase Order on Submit** (off by default), a **QuickBooks > Push to QuickBooks** button and a list action for many orders. The total check covers it. See [Purchase orders](purchase-orders.md).
- **New:** **Close** / **Re-open** in ERPNext sets the QuickBooks status. A fully billed order is closed in QuickBooks, and its note lists the Purchase Invoices and their bills. The QuickBooks API doesn't allow a link from a bill to a purchase order (tested in the sandbox), so this replaces it.
- **New:** cancel deletes the QuickBooks purchase order, or closes it when bills made from it are in QuickBooks; amend updates the same purchase order.
- **Not synced:** edits made in QuickBooks (ERPNext wins on the next push), purchase orders made in QuickBooks, Purchase Receipts. A payment's Purchase Order reference is still sent as unapplied.
- Purchase orders need QuickBooks Online Plus or Advanced; otherwise the push stops with a clear Sync Issue.
- After the update, run `bench migrate` (new Purchase Order fields, setting and Entity Map entity).
## 21 Dec 2026: No false Total Mismatch on journals (0.8.2)

- **Fixed:** every Journal Entry pushed to QuickBooks, and every Payment Entry sent as a QuickBooks journal (supplier advance, supplier payment from Cash), was marked **Synced with Warning** with a false **Total Mismatch** Sync Issue ("QuickBooks JournalEntry … total is 0.00"). QuickBooks always reports a journal's TotalAmt as 0, so the total check now adds up the journal's debit lines instead. A real difference is still flagged. (#71)
- Total Mismatch issues already open for journals are not closed automatically: check each one and **Mark Resolved**.

## 18 Dec 2026: Demo practice guide and reset script (0.8.1)

- **Added:** `docs/DEMO_PRACTICE_GUIDE.html` and `.md`, a run sheet for rehearsing and giving the demo: one company's story in cues (where, do, expect in both systems, what to say), a run code in every name, tick boxes per run, a 45- and a 20-minute order, troubleshooting, likely questions. Every cue was run on the sandbox; results in `docs/DEMO_PREP_RESULTS.md`.
- **Added:** `quickbooks_connector.repairs.demo_reset.run` removes one run's records from both systems. Dry run by default: it lists the plan and proves the cancel order in ERPNext, then rolls back. See [End-to-end example](end-to-end-example.md).
- **Docs:** the duplicate-name error is now quoted as shown ("… the name is already used by another QuickBooks customer, vendor or employee").

## 18 Dec 2026: Voided in QuickBooks follows the delete setting (0.8.0)

- **Changed:** a document made in ERPNext and **voided** in QuickBooks is now handled like one deleted there. The setting is renamed **When a document made in ERPNext is deleted or voided in QuickBooks**; the value chosen before is kept. With *Keep and flag* (default) the document stays submitted with status *Voided in QuickBooks*, a comment and an open Sync Issue *Voided in QuickBooks*; **Push to QuickBooks** sends it again as a **new** QuickBooks record (a voided record can't be reused); cancelling it in ERPNext closes the issue. With *Cancel in ERPNext* it is cancelled. This covers every record QuickBooks can void: invoices, sales receipts, refund receipts, payments, bill payments, checks, expenses and journal entries. Before, a void always cancelled the document. See [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks).
- **Unchanged:** a document made in QuickBooks and voided there is cancelled, as before. The connector's own voids (cancel in ERPNext voids the invoice; a cancelled payment is voided or set to $0) are not flagged.
- After the update, run `bench migrate` (new status and Sync Issue type).

## 18 Dec 2026: Amendments never drop a line (0.7.3)

- **Fixed:** the amendment of a Sales Invoice left out a line whose item was not in QuickBooks (with **Create missing masters in QuickBooks** off), so the QuickBooks invoice was short. The amendment now handles items as a new invoice does: a missing item is created in QuickBooks first; if it can't be, nothing is sent and the error names the item.
- **Fixed:** the amendment of a Purchase Invoice left out rows of 0 or less (for example a negative adjustment row). Every row is now sent, as for a new bill.

## 18 Dec 2026: Paid Purchase Invoices sent as QuickBooks expenses (0.7.2)

- **Fixed:** a paid Purchase Invoice (**Is Paid**) was sent as an **open Bill**, so QuickBooks showed the supplier unpaid. It is now a QuickBooks **Expense** (*Purchase*) paid from the QuickBooks account of its **Cash/Bank Account** (Check, Cash or Credit Card), with the same lines, tax, charges and write-off as a bill. Cancel deletes it; amend creates it again. The pull doesn't bring it back, and the total check covers it. A paid debit note, an invoice not fully paid and a payment account in a third currency open a "Not supported yet" Sync Issue. See [Purchase Invoice and debit notes](purchase-invoice-and-debit-notes.md#6-paid-purchase-invoices-is-paid).
- **Fixed:** cancelling a Purchase Invoice pulled from a QuickBooks expense failed with a Sync Issue; it now deletes the expense in QuickBooks, as for a bill.
- **Repair:** `quickbooks_connector.repairs.issue_55_paid_bills.run` lists paid Purchase Invoices already sent as bills (dry run by default). With approval it deletes each bill and sends the invoice again as an expense. A bill with a payment applied in QuickBooks is skipped.

## 18 Dec 2026: Docs: stock decision, glossary, $0 bill payment (0.7.1)

- **New (docs):** [Glossary](glossary.md) and [How the $0 bill payment works](zero-dollar-bill-payment.md). The go-live runbook records the stock decision: ERPNext owns stock, QuickBooks items stay Non-Inventory, cost of goods sold and inventory value are not synced, and each QuickBooks Inventory item needs a decision at go-live.
- **Changed (docs):** [Limitations and roadmap](limitations-and-roadmap.md) lists what is not built yet without dates (what was built is here in the changelog), [Overview](overview.md) adds classes and locations, tax masters and the total check.

## 18 Dec 2026: Total check after every push (0.7.0)

- **New:** after every push, the total QuickBooks saved is compared with the ERPNext total, to the cent: Sales Invoices (rounded, else grand total), Purchase Invoices (less the write-off), Payment Entries (amount in the party currency) and Journal Entries in the company currency. On a difference the document shows **Synced with Warning** and a Sync Issue of type **Total Mismatch** gives both totals. It is not retried automatically; review the document in QuickBooks, then **Mark Resolved**. All regions. See [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md).
- **Changed:** Purchase Invoice, Payment Entry and Journal Entry can show the sync status **Synced with Warning** (migrate needed).

## 18 Dec 2026: Purchase Invoice write-off sent to QuickBooks (0.6.5)

- **Fixed:** the **Write Off Amount** of a Purchase Invoice lowers what ERPNext owes the supplier, but the QuickBooks bill kept the full amount (grand total 100, write-off 6: ERPNext owes 94, QuickBooks 100). The bill, and a debit note, now get a negative line on the write-off account (the invoice's, else the company's), so the QuickBooks balance equals the ERPNext outstanding. A write-off on a paid (POS) Sales Invoice still opens a "Not supported yet" Sync Issue. US region only.

## 18 Dec 2026: Rounding adjustment sent to QuickBooks (0.6.4)

- **Fixed:** the **Rounding Adjustment** was not sent. With rounded totals on and a currency that rounds to whole units (CAD, GBP, INR), the party owed the rounded total in ERPNext but the exact total in QuickBooks. The adjustment is now a line on the company's **Round Off** account (a line on its *ERPNext charge* item for invoices, sales receipts and credit notes; an account line for bills and debit notes). It can be negative. USD and EUR round to the cent, so they have no adjustment. US region only.

## 18 Dec 2026: Freight and other charges sent to QuickBooks (0.6.3)

- **Fixed:** rows of the **Taxes and Charges** table that are not sales tax (freight, handling, insurance) were not sent, so QuickBooks showed a lower total (100 + 6 tax + 15 freight: 106 instead of 121). On invoices, sales receipts and credit notes each charge is now a line on a QuickBooks service item **ERPNext charge - <account>** (made when missing), not taxable. Its income account is always the QuickBooks account linked to the charge account, and is corrected when it differs, so the QuickBooks profit and loss shows the charge where ERPNext does. On bills and debit notes each charge is a line on the charge account; a *Deduct* row is negative and a *Valuation* row is left out. US region only. See [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md).

## 18 Dec 2026: Invoice discount sent to QuickBooks (0.6.2)

- **Fixed:** the **Additional Discount** of an invoice was not sent, so QuickBooks showed the total before the discount (sandbox: 105.40 instead of 95.40). Invoices, sales receipts and credit notes now get a QuickBooks discount line, with tax worked out after the discount. Bills and debit notes, which take no discount line in QuickBooks, are sent with each line after the discount. Amendments too. US region only; UK is unchanged. See [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md).

## 17 Dec 2026: Go-live runbook (0.6.1)

- **New (docs):** `docs/GO_LIVE_RUNBOOK.md`: Intuit production keys and client access, chart-of-accounts mapping (Account Links, account type groups, Petty Cash to a QuickBooks bank-type cash account, Undeposited Funds for receipts only, classes decision), the go-live value of every setting, the first import with a dry run on a staging copy and the reconcile, the cut-over day with its rollback, and the daily checks after go-live. See [Initial setup and first import](initial-setup-and-first-import.md).

## 17 Dec 2026: Tax masters from QuickBooks (0.6.0)

- **New:** button **Sync > Sync Tax Masters** on Quickbooks Setting, and the same pull with **Enable Auto Pull** (at most once an hour). Each QuickBooks tax rate gets a tax account, and each tax code a Sales (and, for purchase rates, Purchase) Taxes and Charges Template `QBO - <tax code>`. It reuses the tax accounts the invoice pull made, links them in the Entity Map (*TaxRate*), and never deletes anything. See [US sales tax](us-sales-tax.md#4-tax-masters-from-quickbooks).
- **Changed:** a pulled invoice in another state uses the tax account already linked to its tax rate, instead of making a new `<state> - <rate>` account.

## 17 Dec 2026: Classes and locations (0.5.0)

- **New (optional, off by default):** **Sync Classes (Cost Centers)** and **Sync Locations** in Quickbooks Setting. QuickBooks classes ↔ ERPNext cost centers and QuickBooks locations ↔ the new accounting dimension **QuickBooks Location**, both ways, on invoices, credit notes, sales receipts, bills, debit notes, expenses and Journal Entries. A missing class, cost center or location is created on the other side and linked in the Entity Map. A setting can't be turned on while QuickBooks tracking is off. While both are off, nothing changes. See [Classes and locations](classes-and-locations.md).

## 17 Dec 2026: Journal Entries in two currencies (0.4.9)

- **New:** a Journal Entry with rows in the company currency (USD) and in **one** foreign currency (for example EUR) goes to QuickBooks as a EUR journal at the EUR rows' rate. Each USD row is converted into EUR, and a rounding cent goes on the largest converted row. With an uneven rate, the USD amount QuickBooks shows for a converted row can differ from ERPNext by $0.01. Before, any Journal Entry with two currencies opened a "Not supported yet" Sync Issue. Two different foreign currencies (EUR and GBP) in one Journal Entry are still not supported, because QuickBooks refuses them. See [Journal Entry](journal-entry.md).

## 17 Dec 2026: Paid (POS) Sales Invoices go to QuickBooks as sales receipts (0.4.8)

- **New:** a paid (**Is POS**) Sales Invoice made in ERPNext goes to QuickBooks as a **sales receipt**, deposited to the account of its payment rows (`Cash - UTC` → Undeposited Funds). Cancel voids the sales receipt; an amendment makes a new one. Taxes and foreign currency are sent as for invoices. POS returns, POS invoices not fully paid and payments into two accounts open a "Not supported yet" Sync Issue. See [Bank, cash and card movements](bank-cash-and-card-movements.md#5-sales-receipts).

## 17 Dec 2026: Payment Entries QuickBooks refuses can be submitted (0.4.7)

- **Changed:** **Submit** no longer stops a Payment Entry that QuickBooks refuses (bank account in a third currency, customer payment into a credit card account, transfer between two foreign currencies). On **Save** an orange message tells you why the push will fail. After submit, the push does not call QuickBooks: it fails with a Sync Issue that states the QuickBooks rule and how to fix it. That issue is not retried automatically, and it closes by itself when you cancel the Payment Entry. See [Payment Entry](payment-entry.md#payments-quickbooks-refuses).

## 17 Dec 2026: Test suite runs on a blank test site (0.4.6)

- **Changed (developers):** the first test run sets up a blank test site by itself: ERPNext's test setup, plus company **US Test Co**, its accounts and a Quickbooks Setting that is not connected. No test uses the data of a working site any more. The full suite (582 tests) passes on `qbtest.local`. See [Developer reference](developer-reference.md).

## 17 Dec 2026: No duplicates when a push fails half-way (0.4.5)

- **Fixed:** a push that creates a QuickBooks record and then fails on a later step no longer creates the record again on **Retry**. The retry reuses the record and does only the missing step. This covers payments with deductions, refunds and their link to the credit notes, cash bill payments, supplier advance links, transfers, journal entries, and Sales and Purchase Invoices, credit notes and debit notes.
- **Fixed:** a refund whose link to the credit notes failed gets the link on **Retry** (before, only a link deleted in QuickBooks was made again).

## 17 Dec 2026: Tests only on a test site (0.4.4)

- **Changed (developers):** the connector's tests run only on a test site (`quickbooks_test_site: 1` in its site config). On any other site they stop before the first test. During a test run no background job is queued and no call reaches QuickBooks. See [Developer reference](developer-reference.md).

## 17 Dec 2026: Automatic retry fixed (0.4.3)

- **Fixed:** an open Sync Issue whose automatic retry failed with an error was retried every 5 minutes without end, and its **Tries** and **Next retry** didn't change. A failed retry now counts as a try and waits 1 min, 5 min, 30 min, 2 h and 6 h, then waits for you.
- **Fixed:** an open Sync Issue with no **Next retry** (after the last try, or a *Deleted in QuickBooks* issue) was still retried every 5 minutes. It now waits for **Retry**. A retry that ends without an error but leaves the issue open also counts as a try.
- **Fixed:** a supplier payment from **Cash - UTC** whose $0 Bill Payment failed made a new QuickBooks journal at each retry. The journal is now kept with the Payment Entry, and a retry only makes the link again.

## 17 Dec 2026: Payment Entry checked before submit (0.4.2)

- **New:** when QuickBooks is connected, **Submit** stops a Payment Entry that QuickBooks would refuse: a customer or supplier payment with a bank account in a third currency (for example a USD customer paid into EUR Petty Cash), a customer payment into a QuickBooks credit card account (Mastercard, Visa), and a transfer between two different foreign currencies. Before, these were submitted and failed later as a Sync Issue (QuickBooks errors 6000 and 6430). See [Payment Entry](payment-entry.md#payments-quickbooks-refuses). Changed in 0.4.6: submit is no longer stopped.

## 17 Dec 2026: Supplier advance paid from cash (0.4.1)

- **Fixed:** a supplier advance paid from an account that is not a bank or card account in QuickBooks (for example **Cash - UTC**, QuickBooks Undeposited Funds) could not be applied to a bill: the bill stayed due in QuickBooks and a Sync Issue said "QuickBooks can't pay bills from Undeposited Funds". The $0 bill payment that applies the advance moves no money, so it now names a QuickBooks bank account. Click **Update in QuickBooks** on such an advance (or **Retry** on its Sync Issue) to apply it.
- **Fixed:** a supplier payment against bills from **Cash - UTC** (QuickBooks Undeposited Funds) was refused, because QuickBooks pays bills only from a bank or card account. It now goes to QuickBooks as a JournalEntry (Dr A/P, Cr Undeposited Funds) and a $0 Bill Payment applies it to the bills. Deductions on such a payment are not supported yet (Sync Issue).
- **Fixed:** a taxed US bill pushed from ERPNext was taken for "edited in QuickBooks (lines, tax)" when a payment or advance was later applied to it, so the pull cancelled and amended the bill and the payments on it. The pull now reads the bill's "Sales tax" line as the tax.
- **Fixed:** a payment the pull re-makes against an amended invoice now keeps its QuickBooks records (payment, advance journal, $0 links), so its next push updates them instead of making a second payment.

## 17 Dec 2026: Documents deleted in QuickBooks (0.4.0)

- **New:** setting **When a document made in ERPNext is deleted in QuickBooks**: *Keep and flag* (default) keeps the document with status *Deleted*, a comment and an open Sync Issue *Deleted in QuickBooks*; *Cancel in ERPNext* cancels it. Documents made in QuickBooks are cancelled as before.
- **New:** **Push to QuickBooks** and Sync Issue **Retry** send a document whose QuickBooks record was deleted again, with a new id; deleted deduction journals and $0 links are made again too.
- **Fixed:** a supplier advance (sent as a QuickBooks JournalEntry) deleted in QuickBooks stayed *Synced* in ERPNext; deletes of every record a document owns in QuickBooks are now found.
- **Fixed:** **Update in QuickBooks** on a supplier advance whose journal was deleted said "Supplier advance … is not allocated in QuickBooks" instead of sending it again.
- After the update, run `bench migrate`. For deletes made before the update, see the rescan in [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks).

## 16 Dec 2026: Bank, cash and card movements both ways

- **New:** QuickBooks **bank deposits** are pulled as Journal Entries (Dr bank, Cr Undeposited Funds for the payments they include, Cr the line's account for other money, cash back on its own line).
- **New:** **Internal Transfer** Payment Entries are sent as QuickBooks Transfers (also USD ↔ EUR); cancel deletes the Transfer. QuickBooks Transfers are pulled as Internal Transfers, or as Journal Entries between two currencies or to a non-bank account.
- **New:** QuickBooks **credit card payments** are pulled as Internal Transfers, bank → card.
- **New:** QuickBooks **sales receipts** are pulled as paid Sales Invoices (Is POS, one payment row on the deposit account).
- **New:** **refunds both ways**: Pay to a Customer → QuickBooks Check, Receive from a Supplier → QuickBooks Deposit, each linked to its credit or debit note; QuickBooks refund receipts → credit note + refund Payment Entry.
- **New:** QuickBooks **sales tax payments** are pulled as Journal Entries (Dr tax payable, Cr bank).
- **New:** the [Balance check](balance-check.md) compares bank, cash and card account balances.
- **Changed:** a paid (Is POS) Sales Invoice is no longer sent as an unpaid QuickBooks invoice; it opens a "Not supported yet" Sync Issue.
- **Fixed:** Sync Issue **Retry** works for deposits, transfers and card payments; QuickBooks errors written in lower case show their message.
- After the update, run `qb_pull.import_entities` once to bring in older records (see [Bank, cash and card movements](bank-cash-and-card-movements.md#8-old-records)).

## 16 Dec 2026: Payment and journal gaps closed

- **New:** a QuickBooks payment that applies a journal entry to an invoice or bill (often a $0 payment) reconciles that Journal Entry in ERPNext. A payment that pays a journal entry charge is allocated to it.
- **New:** a supplier payment that loses all its bills in ERPNext (Unreconcile Payment) becomes a supplier advance journal entry in QuickBooks; the Bill Payment is deleted.
- **New:** a payment made in QuickBooks that also applies credits can be re-allocated in ERPNext; the credits stay applied.
- **Fixed:** when a payment pushed with deductions is deleted or voided in QuickBooks, its deduction journal is deleted there too (before, the customer kept a credit in QuickBooks).
- **Fixed:** a payment or journal whose memo was edited in QuickBooks while its push was still saving could come back as a second document. Each push now registers its record at once.

## 16 Dec 2026: Accounts of pulled payments

- **Fixed:** a payment pulled from QuickBooks into a bank, card or Undeposited Funds account with no ERPNext account (for example **Savings**) went silently to the fallback account. Now the ERPNext account is created and linked, as for bills and expenses.
- **Removed:** the **Fallback account for pulled payments** setting. When the account can't be created, the payment is not pulled and a **Missing Mapping** Sync Issue names the QuickBooks account; the next pull tries again.
- **New:** any change to a pulled payment in QuickBooks (deposit / bank / card account, amount, exchange rate, date, reference, customer or vendor, currency) amends the Payment Entry at the next pull. Before, only the amount and the invoices were checked.
- **New:** the account repair (`repoint_pulled_payments`) also lists Payment Entries pulled onto the fallback account; its real run creates the missing accounts.

## 16 Dec 2026: Customers, suppliers and items both ways

- **New:** renaming a customer, supplier or item in ERPNext (name field or **Rename**) renames it in QuickBooks.
- **New:** shipping address, primary contact, payment terms (QuickBooks Term) and item prices are sent to QuickBooks; changes to an Address, Contact or Item Price are sent in the background.
- **New:** customer, vendor and item edits made in QuickBooks are pulled (also by the 5-minute pull): names, addresses, contact, terms, Active, item description and sales price.
- **New:** setting **Rename ERPNext documents from QuickBooks** (off by default).
- **New:** only changed fields are synced; a change made in both systems is a **Conflict**: the system that created the record wins, and a Sync Issue keeps both versions.
- Checked on the sandbox: every case of the master manual test guide.

## 16 Dec 2026: Default Account split

- **Changed:** the **Default Account** setting is now **Default income account for imported items** (the update copies the old value). Its payment use was removed: see "Accounts of pulled payments" above.

## 15 Dec 2026: Payment and journal fixes after the gap audit

- **Fixed:** a payment or bill payment pulled from QuickBooks uses the QuickBooks deposit, bank or card account (through **Account Links**), not always the **Default Account**. Existing pulled Payment Entries were moved to the right account (cancel and amend in ERPNext only).
- **Fixed:** the automatic push and the **Push to QuickBooks** button at the same time made two QuickBooks records. Now one waits for the other. A change made while a push runs is no longer dropped.
- **Fixed:** two pulls of the same QuickBooks record at the same time made two ERPNext documents.
- **Fixed:** an ignored Sync Issue came back as a new issue at each pull, and held the pull back.
- **Fixed:** when a QuickBooks payment that applied a credit is deleted or voided, the credit journal entry in ERPNext is cancelled too.
- **Fixed:** cancelling a Journal Entry that came from QuickBooks no longer tries to delete it in QuickBooks.
- Checked on the sandbox: the push race, the pull race, the account move, credit cancel, the balance check (only invoice 42 differs) and the account balances (bank and cash differ only by the QuickBooks records that are not pulled yet).

## 15 Dec 2026: Reconciliation both ways and Journal Entries (sprint day 2)

- **New:** [Journal Entry](journal-entry.md) push: accounts created on demand, customer / vendor on receivable and payable lines, one currency, invoice references linked by a $0 payment, cancel deletes links then the journal, amend updates the same journal. **Auto Push Journal Entry on Submit** setting and a **Push to QuickBooks** button.
- **New:** Journal Entry pull: new journals created, financial edits cancel and amend, deletes cancel; the connector's own journals are skipped.
- **New:** [Reconciliation](reconciliation.md): Payment Reconciliation (also credit / debit note allocation) and Unreconcile Payment are sent to QuickBooks; link changes made in QuickBooks re-link the same Payment Entry (no cancel and amend).
- **New:** a Payment Entry can pay a Journal Entry.
- **New:** the [balance check](balance-check.md) compares each party's **net** balance per currency first.
- **Changed:** Sales Invoice and Purchase Invoice lists keep ERPNext's own status indicator; the QuickBooks status is a column and a filter.
- **Fixed:** a QuickBooks payment that applies a Payment Entry's own deduction journal is allocated correctly on pull.
- Checked on the sandbox: journal push and pull, reconciliation, advances, push regression, balance check.

## 14 Dec 2026: Payment Entry push (sprint day 1)

- **New:** Payment Entries are sent to QuickBooks: Receive → Payment, Pay → Bill Payment (check or credit card), advances, deductions, credit notes, EUR, cancel and amend. See [Payment Entry](payment-entry.md).
- **New:** **Auto Push Payment Entry on Submit** (background job), **Push to QuickBooks** button and bulk action, **Account Links** table.
- **New:** reference numbers shortened to QuickBooks' 21-character limit for invoices, bills, credits and payments.
- **Fixed:** cancelling a Bill Payment pulled from QuickBooks deletes it (QuickBooks can't void it).
- **Fixed:** the pull imports QuickBooks documents whose number was reused by a newer ERPNext document.
- **Fixed:** a credit applied to several invoices goes to each invoice up to its own amount; a missing invoice opens a Sync Issue.
- **Fixed:** items with fractional quantities move to **QuickBooks Unit** together with their Item Prices.
- Checked on the sandbox: 12 payment scenarios, push regression, balance check at 0 differences.

## 2 Dec 2026: Sandbox-complete

- **New:** expenses, checks and card refunds from QuickBooks; credit links; item lines on bills; missing accounts created on pull.
- **New:** multi-currency both ways.
- **New:** edits and voids of paid documents move their payments.
- **New:** **Import from QuickBooks** since the **Sync Start Date**; payments pulled with their documents.
- **New:** read-only [balance check](balance-check.md).
- **New:** supplier and item edits and Disabled pushed to QuickBooks.
- **Fixed:** every QuickBooks call through one path with retries; tokens only in Password fields; one token refresh at a time.

## 1 Dec 2026: Sync tracking and two-way documents

- **New:** [Sync Dashboard](sync-dashboard-and-sync-issues.md), Sync Issues with automatic retries, QuickBooks Entity Map, QuickBooks Integration workspace.
- **New:** pull of invoices, credit memos, bills and vendor credits (button and every 5 minutes); edits amend, voids and deletes cancel.
- **Fixed:** amendments sync automatically on submit; bills, credit memos and vendor credits are deleted on cancel (with a record first); copied QuickBooks fields cleared on Duplicate and Amend.

## 30 Nov 2026: Two-way master data

- **New:** customers, suppliers and items linked by name or created in QuickBooks when a document needs them; **Two-way Master Sync**.

## 25 Nov 2026: US sales tax

- **New:** **QuickBooks Region** (UK / US), TAX/NON line codes, Automated Sales Tax override, **Synced with Warning** on tax mismatch, US state codes in addresses.

## Before Nov 2026

- Sales Invoice and Purchase Invoice push, credit memo and vendor credit buttons, amend and cancel, customer address sync, UK VAT.

## Related topics

- [Overview](overview.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
- [Developer reference](developer-reference.md)
