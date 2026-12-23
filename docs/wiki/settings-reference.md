# Settings reference

Every field of **Quickbooks Setting**, section by section, with what it does and its default.

**Go to:** QuickBooks Integration > Quickbooks Setting

:::note
Read-only fields are filled by the connector. Don't type in them.
:::

## 1. Connection (top of the form)

| Field | Description | Default |
|---|---|---|
| Client ID | The Intuit app's Client ID. | – |
| Client Secret | The Intuit app's Client Secret (stored encrypted). | – |
| Redirect URI | Must match the Redirect URI in the Intuit app: `https://<your site>/api/method/quickbooks_connector.api.oauth_callback`. | – |
| Environment | **Sandbox** (test company) or **Production** (real company). | Production |
| Authorization Endpoint / Token Endpoint | Intuit's OAuth addresses. Leave as they are. | Intuit's addresses |
| API Endpoint (Sandbox) / API Endpoint (Production) | QuickBooks API address for the selected environment. Read-only. | Intuit's addresses |
| Access Token / Refresh Token / Token Expiry | Filled on Connect and on every refresh. Read-only. | – |
| Realm ID (Company ID) | The connected QuickBooks company. Read-only. | – |
| QuickBooks Company Name | Read from QuickBooks. Read-only. | – |
| Is Connected | Ticked while connected. Read-only. | Off |
| Last Sync | When **Sync All** last ran. Read-only. | – |
| Connection Status Log | Messages from connecting and testing. Read-only. | – |
| Company | The ERPNext company that is synced with QuickBooks. | – |
| Default income account for imported items | Income account set on items imported by **Sync Items**. | – |
| Default Country | Country used for an address that has none. | – |
| Default Warehouse | Not used by the current version. | – |
| Default QB Tax Code ID | UK only: the QuickBooks tax code used when no VAT rate is mapped (12 = No VAT). | 12 |

## 2. Region & Sales Tax

| Field | Description | Default |
|---|---|---|
| QuickBooks Region | **US**: lines are marked TAX or NON and the tax is set for the whole transaction. **UK**: each line gets a VAT code. | UK |
| US Sales Tax Code ID | US only. The QuickBooks tax code sent on taxed invoices when Automated Sales Tax is off. Click **Fetch US Tax Codes** to pick one. | – |
| Uses Automated Sales Tax (AST) | US only. Read from QuickBooks on **Test Connection**. Read-only. | Off |

See [US sales tax](us-sales-tax.md).

## 3. Two-way Master Data

| Field | Description | Default |
|---|---|---|
| Create Missing Masters in QuickBooks on Push | Before an invoice, bill, credit memo or vendor credit is pushed, a customer, supplier or item without a QuickBooks ID is linked to the QuickBooks record with the same name, or created there. | On |
| Rename ERPNext documents from QuickBooks | Off: a name changed in QuickBooks changes only the Customer Name, Supplier Name or Item Name. On: the ERPNext document (an item's Item Code) is renamed too, when the new name is free. See [Customers, suppliers and items](customers-suppliers-and-items.md). | Off |
| Push New Masters in Sync All | **Sync All** (and the daily sync) also creates in QuickBooks the ERPNext customers, suppliers and items that are missing there. | Off |
| Income Account ID for New Items | QuickBooks account ID set on items created from ERPNext when the item's ERPNext income account (Item Default, Item Group, Brand, company default) has no QuickBooks account. Blank: *Sales of Product Income*, else *Services*. | – |
| Expense Account ID for New Items | QuickBooks account ID set on purchasable items created from ERPNext. Blank: the account bills use. | – |

## 4. Classes and Locations

Off by default. While both are off nothing changes. See [Classes and locations](classes-and-locations.md).

| Field | Description | Default |
|---|---|---|
| Sync Classes (Cost Centers) | QuickBooks Class ↔ ERPNext Cost Center, both ways, on invoices, credit notes, sales receipts, bills, debit notes, expenses and Journal Entries. The company's default cost center goes without a class. Can't be turned on while class tracking is off in QuickBooks. | Off |
| Sync Locations | QuickBooks Location ↔ the accounting dimension **QuickBooks Location** (created when you turn this on). Can't be turned on while location tracking is off in QuickBooks. | Off |

## 5. QuickBooks → ERPNext Pull

| Field | Description | Default |
|---|---|---|
| Enable Auto Pull (every 5 minutes) | Pulls new, changed and deleted QuickBooks documents, then payments, every 5 minutes. | Off |
| Last Pull At | Records changed in QuickBooks after this time are pulled next. Empty: from the Sync Start Date, else the last 30 days. Read-only. | – |
| Sync Start Date | **Import from QuickBooks** imports everything changed since this date. Also where the first pull starts when Last Pull At is empty. | – |
| Retry Failed Syncs Automatically | Open Sync Issues are retried after 1 min, 5 min, 30 min, 2 h and 6 h; then they wait for a manual **Retry**. | On |
| When a document made in ERPNext is deleted or voided in QuickBooks | **Keep and flag**: the document stays, with status *Deleted* or *Voided in QuickBooks*, a comment and an open Sync Issue; **Push to QuickBooks** sends it again as a new QuickBooks record. **Cancel in ERPNext**: the pull cancels it. Documents made in QuickBooks are always cancelled. Until version 0.8.0 this setting was called *When a document made in ERPNext is deleted in QuickBooks*, and a void always cancelled. See [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks). | Keep and flag |
| Income Account for Pulled Invoices | Income account on pulled invoice lines. Blank: the company's default income account. | – |
| Parent Group for Pulled Tax Accounts | Tax accounts for QuickBooks tax rates are created under this group, by the invoice pull and by **Sync Tax Masters**. Blank: *Duties and Taxes*. | – |
| Parent Group for Pulled Expense Accounts | Expense accounts used on QuickBooks bill lines are created under this group. Blank: *Indirect Expenses*. | – |

## 6. Accounts Created by the Pull

| Field | Description | Default |
|---|---|---|
| Parent Group per QuickBooks Account Type | Table: **QuickBooks Account Type** → **ERPNext Parent Group**. A QuickBooks account the pull needs but ERPNext doesn't have (same name) is created under this group. Types not listed use the standard group (for example Expense → Indirect Expenses, Bank → Bank Accounts, Credit Card → Current Liabilities). | Empty |

## 7. Sync Options

| Field | Description | Default |
|---|---|---|
| Sync Accounts in Sync All | **Sync All** imports QuickBooks accounts. | On |
| Sync Customers in Sync All | **Sync All** imports QuickBooks customers. | Off |
| Sync Items in Sync All | **Sync All** imports QuickBooks items. | Off |
| Sync Suppliers in Sync All | **Sync All** imports QuickBooks vendors. | Off |
| Sync Payments in Sync All | **Sync All** imports QuickBooks customer payments. | On |
| Sync Bill Payments in Sync All | **Sync All** imports QuickBooks bill payments. | On |
| Enable Daily Auto Sync | Runs **Sync All** once a day. | Off |
| Auto Push Sales Invoice on Submit | A submitted Sales Invoice or credit note is sent to QuickBooks at once. | Off |
| Auto Push Purchase Invoice on Submit | A submitted Purchase Invoice or debit note is sent to QuickBooks at once. | Off |
| Auto Push Purchase Order on Submit | A submitted Purchase Order is sent to QuickBooks as a purchase order by a background job. Amendments of an order already in QuickBooks are always sent. Needs QuickBooks Online Plus or Advanced. See [Purchase orders](purchase-orders.md). | Off |

## 8. Payments and Journal Entries → QuickBooks

| Field | Description | Default |
|---|---|---|
| Auto Push Payment Entry on Submit | A submitted Payment Entry is sent to QuickBooks by a background job after it is saved. Amendments of a Payment Entry that is already in QuickBooks are always sent. | Off |
| Auto Push Journal Entry on Submit | A submitted Journal Entry is sent to QuickBooks by a background job. Credit / debit note allocations from Payment Reconciliation and amendments of a journal already in QuickBooks are always sent. | Off |
| Account Links (ERPNext → QuickBooks) | Table: **ERPNext Account**, **QuickBooks Account ID**, **QuickBooks Account Name**, **QuickBooks Account Type**. Which QuickBooks account an ERPNext account posts to. Filled automatically when an account with the same name exists in QuickBooks; cash accounts without a link go to *Undeposited Funds*. Add a row to choose another account. | Empty |

:::tip
An amended document is always sent, whatever the auto push switches say. Its original is already in QuickBooks, so leaving the amendment out would make the two systems differ.
:::

## 9. Buttons

| Menu | Button | What it does |
|---|---|---|
| QuickBooks | Connect to QuickBooks / Disconnect QuickBooks / Test Connection / Refresh Tokens / View Company Info / Fetch US Tax Codes / Validate Settings | See [Installation and connecting](installation-and-connecting.md). |
| Sync | Pull from QuickBooks | Pulls everything changed since **Last Pull At**. See [How pulling works](how-pulling-works.md). |
| Sync | Import from QuickBooks | Background import of everything changed since **Sync Start Date**. |
| Sync | Sync Tax Masters | Background pull of QuickBooks tax rates and tax codes into tax accounts and `QBO - <tax code>` templates. See [US sales tax](us-sales-tax.md#4-tax-masters-from-quickbooks). |
| Sync | Two-way Master Sync | Pulls customers, vendors and items, then creates in QuickBooks the ERPNext ones that are missing. |
| Sync | Sync All, Sync Customers, Sync Suppliers, Sync Items, Sync Accounts, Sync Payments, Sync Bill Payments | Import from QuickBooks: creates or updates the ERPNext records. |
| Sync | Sync Dashboard | Opens the [Sync Dashboard](sync-dashboard-and-sync-issues.md). |
| Sync | Sync Status | Shows the connection and last sync. |
| Logs | View Sync Logs / Clear Logs | Opens or clears the Quickbooks Sync Log. |

The **Sync** menu is shown only when connected.

## Related topics

- [Installation and connecting to QuickBooks](installation-and-connecting.md)
- [Initial setup and first import](initial-setup-and-first-import.md)
- [Payment Entry](payment-entry.md)
- [US sales tax](us-sales-tax.md)
