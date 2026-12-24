# Initial setup and first import

Bring your existing QuickBooks data into ERPNext once, map the accounts payments use, and check that both systems agree before you start working.

## 1. Before you start

- QuickBooks is connected and **Test Connection** works. See [Installation and connecting](installation-and-connecting.md).
- **Company** and **QuickBooks Region** are set in Quickbooks Setting.
- Decide the date your history starts from, for example the first day of the current financial year.

:::caution
Do the first import on a test site first. The import creates submitted documents in ERPNext, and you cancel them one by one if you need to undo it.
:::

## 2. Import accounts

**Go to:** Quickbooks Setting > Sync > Sync Accounts

1. Click **Sync > Sync Accounts**.

**Expected result:** a "Sync Successful" message with the number of accounts created and updated. QuickBooks accounts now exist in your ERPNext chart of accounts.

Accounts the pull needs later and doesn't find are created automatically, under the groups in **Parent Group per QuickBooks Account Type** and the parent group fields of the *QuickBooks → ERPNext Pull* section. See [Settings reference](settings-reference.md).

## 3. Import customers, vendors and items

**Go to:** Quickbooks Setting > Sync > Two-way Master Sync

1. Click **Sync > Two-way Master Sync**.
2. Read the message: it shows how many ERPNext customers, suppliers and items are not yet in QuickBooks.
3. Click **Yes**.

**Expected result**
- **ERPNext:** QuickBooks customers, vendors (as Suppliers) and items are created. Records with the same name are linked, not duplicated. Each gets a **QuickBooks ID**.
- **QuickBooks:** the ERPNext customers, suppliers and items that were missing are created.

:::note
Records are matched by exact name: Customer Name ↔ customer Display Name, Supplier Name ↔ vendor Display Name, Item Code ↔ item Name. A `:` in a name is replaced with `-`, because QuickBooks reads `:` as "sub-item of".
:::

## 4. Import documents since the Sync Start Date

**Go to:** Quickbooks Setting > QuickBooks → ERPNext Pull

1. Set **Sync Start Date**, for example `01-01-2026`.
2. Click **Save**.
3. Click **Sync > Import from QuickBooks**.
4. Click **Yes**. The import runs in the background.

**Expected result**
- **ERPNext:** customers, vendors, items, invoices, credit memos, bills, vendor credits, expenses and payments changed since that date are created and submitted. Payments are allocated to their invoices and bills.
- **Sync Log:** an entry "QuickBooks Import" with the counts.
- Records that fail open Sync Issues. See [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md).

## 5. Map the accounts payments use

Payments pushed from ERPNext post to a QuickBooks bank, card or cash account.

**Go to:** Quickbooks Setting > Payments and Journal Entries → QuickBooks > Account Links

1. Check the **Account Links** table. Accounts with the same name in both systems are linked automatically the first time a payment uses them.
2. To post an ERPNext account to a QuickBooks account with another name, add a row: **ERPNext Account** (for example `Checking - UTC`), **QuickBooks Account ID** and **QuickBooks Account Name**.
3. Click **Save**.

:::tip
A cash account without a link posts to QuickBooks **Undeposited Funds**, the account QuickBooks uses for money not yet deposited to the bank.
:::

## 6. Choose what happens automatically

In Quickbooks Setting, tick what you want:

| Switch | Section |
|---|---|
| Auto Push Sales Invoice on Submit | Sync Options |
| Auto Push Purchase Invoice on Submit | Sync Options |
| Auto Push Payment Entry on Submit | Payments and Journal Entries → QuickBooks |
| Enable Auto Pull (every 5 minutes) | QuickBooks → ERPNext Pull |
| Retry Failed Syncs Automatically | QuickBooks → ERPNext Pull |

## 7. Check the result

1. Open the terminal and run the balance check:

```bash
bench --site <your site> execute quickbooks_connector.reports.reconcile.run
```

**Expected result:** one ✓ line per customer and vendor per currency, and a summary like `Customers: 52 match, 0 mismatch · Vendors: 32 match, 0 mismatch`. See [Balance check](balance-check.md) for what to do with a mismatch.

2. Open **Sync > Sync Dashboard** and handle any open issues.

:::note
For the client's real QuickBooks company, follow the go-live runbook (`docs/GO_LIVE_RUNBOOK.md` in the repository): prerequisites, account mapping, the value of each setting, a dry run on a staging copy, the cut-over day and its rollback.
:::

## Related topics

- [Settings reference](settings-reference.md)
- [How pulling works](how-pulling-works.md)
- [Balance check](balance-check.md)
- [Customers, suppliers and items](customers-suppliers-and-items.md)
