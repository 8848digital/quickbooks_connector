# Balance check (reconcile)

The balance check compares every customer's and vendor's balance in QuickBooks with ERPNext, per currency, so you can prove that both systems agree. It only reads: nothing is changed in either system.

It runs four checks:
- **Net balance** per party: open invoices or bills minus unapplied payments, advances and credits. This is the customer's or vendor's **Balance** in QuickBooks.
- **Open documents** per party: open invoices or bills only, with the documents that explain a difference.
- **Accounts**: the balance of every QuickBooks bank, credit card and Undeposited Funds account against the ERPNext account linked to it (general ledger).
- **Trial Balance**: every account of the QuickBooks Trial Balance against the ERPNext general ledger, with the likely cause and the documents of each difference ([section 4](#4-trial-balance-and-profit-and-loss)).

## 1. Run it

1. Open a terminal on the bench.
2. Run:

```bash
bench --site <your site> execute quickbooks_connector.reports.reconcile.run
```

It takes about 30 seconds on a small company.

## 2. Read the output

```text
Open balances, QuickBooks vs ERPNext · company US Test Co · read-only

=== Customers (Invoice vs Sales Invoice)
  Party                                        Ccy   QuickBooks     ERPNext      Diff
✓ Berlin Gartenbau                             EUR        80.00       80.00      0.00
✓ Greenleaf Nursery Customer                   USD       100.00      100.00      0.00
✓ Sunrise Landscaping                          USD        88.25       88.25      0.00

=== Vendors (Bill vs Purchase Invoice)
  Party                                        Ccy   QuickBooks     ERPNext      Diff

Summary: Net Customers: 3 match, 0 mismatch · Net Vendors: 0 match, 0 mismatch · Customers: 3 match, 0 mismatch · Vendors: 0 match, 0 mismatch
```

This is the result at the end of the [End-to-end example](end-to-end-example.md). Parties with nothing open on either side are not listed.

| Column | Meaning |
|---|---|
| ✓ / ✗ | The two balances agree (within $0.01) / differ. |
| Party | The ERPNext customer or supplier. A QuickBooks party not in ERPNext shows as `[QuickBooks <name> #<id>, not in ERPNext]`. |
| Ccy | Document currency. A party with two currencies has two lines. |
| QuickBooks | Sum of open Invoice / Bill balances in QuickBooks. |
| ERPNext | Sum of outstanding amounts of submitted Sales / Purchase Invoices (not returns). |
| Diff | ERPNext − QuickBooks. |

**Expected result:** every line ✓ and **0 mismatch** for all five checks in the summary.

### Net balance

The output starts with two blocks, **Net Customers** and **Net Vendors**, in the same columns. A ✗ line is followed by the documents or payments that differ, for example:

```text
✗ Lakeside Gardens                             USD      -100.00     -200.00   -100.00
      ACC-PAY-2026-00048 / Payment 428: ERPNext -200.00, QuickBooks -100.00
```

A negative balance is money the party has paid in advance (or a credit). Journals, deductions and supplier advances show as QuickBooks 0.00 in these detail lines; only their total counts in the net balance.

### Accounts

The last block compares money accounts:

```text
=== Accounts (QuickBooks balance vs ERPNext GL, account currency)
  QuickBooks account                 ERPNext account                Ccy   QuickBooks     ERPNext      Diff
✓ Checking                           Checking - UTC                 USD      1181.20     1181.20      0.00
✓ Savings                            Savings - UTC                  USD       865.00      865.00      0.00
✗ Undeposited Funds                  Cash - UTC                     USD      6942.94     7057.94   -115.00
✓ Visa                               Visa - UTC                     USD      -351.40     -351.40      0.00
```

Amounts are in the account currency; a credit card shows a negative balance (money owed) on both sides. A ✗ line means a bank movement is in one system only: a deposit, transfer, card payment, sales receipt, refund or sales tax payment not pulled yet (see [Bank, cash and card movements](bank-cash-and-card-movements.md)), or a payment on another account. Pull, then compare the account register in QuickBooks with the ERPNext General Ledger for that account.

## 3. What to do with a mismatch

Each ✗ line is followed by the documents that explain it:

| Line under the party | Meaning | What to do |
|---|---|---|
| `QuickBooks Invoice 178 (…) open 100.00: not in ERPNext (not pulled yet)` | QuickBooks has an open document ERPNext doesn't. | Click **Pull from QuickBooks**, or **Import from QuickBooks** for older documents. Check the Sync Dashboard for a failed pull. |
| `QuickBooks Invoice 178 (…) open 100.00: ACC-SINV-… is Paid in ERPNext (outstanding 0.00)` | Paid or cancelled in ERPNext, open in QuickBooks. | Push the ERPNext payment, or cancel the document in QuickBooks too. |
| `ACC-SINV-… open 60.00: paid in QuickBooks (Invoice 512, balance 0.00)` (or *voided* / *deleted in QuickBooks*) | Open in ERPNext, settled in QuickBooks. | Pull, so the payment or void arrives. |
| `ACC-SINV-… open 60.00: never synced to QuickBooks (no QuickBooks id)` | The ERPNext document was never pushed. | Push it (**QuickBooks > Push to QuickBooks**). |
| `ACC-SINV-2026-00029 / QuickBooks 34: ERPNext 375.00 vs QuickBooks 158.50` | Open in both with a different balance. | Compare the payments and credits on both documents. A credit QuickBooks applied automatically is a common cause (see [Troubleshooting](troubleshooting.md)). |

:::tip
Run the balance check after the first import, after each day of heavy work, and before a demo. Keep the output: it is your proof that both systems agree.
:::

## 4. Trial Balance and Profit and Loss

Compares every account, not only parties and bank accounts. It only reads: QuickBooks is queried and ERPNext's general ledger is read; nothing is changed.

### Run it

- **Report:** QuickBooks workspace > **Trial Balance Check** (also under **Setup & Monitoring**).
  The report runs in the background (a *prepared report*): set the filters, click **Generate New Report**, and open the result when it is ready (about half a minute for a year).
- **Command:** it is the last block of `reconcile.run`. On its own:

```bash
bench --site <your site> execute quickbooks_connector.reports.trial_balance.run
bench --site <your site> execute quickbooks_connector.reports.trial_balance.run --kwargs "{'kind': 'Profit and Loss', 'from_date': '2026-12-01', 'to_date': '2026-12-31'}"
```

| Option | Meaning | Default |
|---|---|---|
| **Check** (`kind`) | *Trial Balance* (as of a date) or *Profit and Loss* (a date range) | Trial Balance |
| **As of** (`as_of`) | Trial Balance date | Today |
| **From Date / To Date** | Profit and Loss range. For the Trial Balance, **From Date** is where the document list starts | Start of the QuickBooks fiscal year / today |
| **Company** | ERPNext company | The company linked in Quickbooks Setting |
| **Include Zero Rows** (`show_zero`) | Also list accounts that are zero on both sides | Off |
| **Show Documents of Differences** (`show_documents`) | List the documents behind each difference | On |

### What is compared

| | QuickBooks | ERPNext |
|---|---|---|
| Trial Balance | **Trial Balance** report as of the date, in the home currency. Balance sheet accounts since the start; income and expense accounts for the fiscal year to date. | General ledger, company currency: balance sheet accounts up to the date; income and expense accounts from the start of the **QuickBooks** fiscal year. Earlier years' profit is added to the QuickBooks **Retained Earnings** line. |
| Profit and Loss | **Profit and Loss** report for the range | Income and expense accounts in the range |

Accounts are matched as in the rest of the connector: **Account Links** in Quickbooks Setting, the Entity Map, the account's QuickBooks ID, then the same name. Several ERPNext accounts linked to one QuickBooks account are added together on one line. An ERPNext account linked to no QuickBooks account gets a line of its own.

Foreign-currency accounts are compared in the home currency (the Trial Balance has no other). Their balance in the account currency is in the **Accounts** check.

### Read the output

```text
=== Trial Balance (as of 2026-12-22 (income / expense from 2026-01-01), USD; QuickBooks vs ERPNext GL)
  QuickBooks account                 ERPNext account(s)                 Ccy    QuickBooks      ERPNext       Diff
✓ Checking                           Checking - UTC                     USD        415.13       415.13       0.00
✗ Cost of Goods Sold                 Cost of Goods Sold - UTC           USD       8668.10      8102.40    -565.70
      cause: stock / cost of goods sold: owned by ERPNext, not synced (go-live runbook 2.6)
      cause: 3 ERPNext-only document(s): stock, revaluation, closing, assets
      ERPNext only: Stock Entry MAT-STE-2026-00012 ERPNext 120.00, QuickBooks 0.00; never sent to QuickBooks
✗ Sales of Product Income            Sales - UTC                        USD     -22357.75    -22307.75      50.00
      cause: income account comes from the QuickBooks item (#75): check the income accounts of the items sold

Trial Balance: 58 match, 2 mismatch
```

Both sides are signed the same way, debit positive and credit negative, so income and liabilities are negative (in both checks). QuickBooks shows income, liabilities and equity as positive in its own reports; the check turns them round first. A debit of 100 in one system against a credit of 100 in the other is a difference of 200, never a match. In the report each difference is followed by its documents, with a link to the ERPNext document.

| Likely cause | What it means | What to do |
|---|---|---|
| ERPNext account not linked to QuickBooks / QuickBooks account not linked (unmapped) | The account has no partner on the other side. | Add an **Account Link** in Quickbooks Setting (or give both the same name). |
| Stock / cost of goods sold, owned by ERPNext | Stock entries, receipts and their cost of goods sold stay in ERPNext (go-live runbook 2.6). | Expected. Write the amount on the sign-off sheet. |
| Linked across statements | An ERPNext Profit and Loss account is linked (or matched by name) to a QuickBooks Balance Sheet account, or the reverse. Example: ERPNext *Depreciation - UTC* and the QuickBooks fixed asset sub-account *Truck:Depreciation*. | Link the account to a QuickBooks account of the same kind in **Account Links**. |
| Income account comes from the QuickBooks item (#75) | A QuickBooks invoice line takes its income account from the item, not from the ERPNext row. | Since 0.10.4 the side that made the item sets its income account. For items linked before, run the #91 repair (changelog). Invoices already posted keep their accounts. |
| Opening balances / earlier years' profit | Opening entries or a Period Closing Voucher differ. | Compare the opening balances and the year-end closing. |
| Exchange differences / foreign-currency account | Each system books its own exchange gain or loss and revaluation. | Expected; compare the account in its own currency in the **Accounts** check. |
| N ERPNext document(s) not in QuickBooks | Documents on the account that were never pushed. | Push them, or open their Sync Issues. |
| N QuickBooks transaction(s) not in ERPNext | Transactions on the account that were not pulled. | **Pull from QuickBooks**; check the Sync Dashboard. |
| N ERPNext document(s) booked on another account in QuickBooks / N QuickBooks transaction(s) booked on another account in ERPNext | The document is in both systems, but on a different account in each (for example the tax or income account). | Open the document in both and compare the accounts of its lines; fix the Account Link, the item's accounts or the tax account. |
| N document(s) with a different amount | In both systems, with another amount on this account. | Open both and compare the lines. |

The documents are listed for the **From Date** to the as-of date (by default the fiscal year to date), at most 30 per account, largest first. A difference from an earlier year shows no documents: set an earlier **From Date**.

A parent account (one with sub-accounts) is compared on its own amount, as in the Trial Balance; its sub-accounts have their own lines.

QuickBooks reports stop at 400,000 cells. The document list reads the QuickBooks General Ledger month by month, for all accounts that differ in one request a month, and splits a month in two when it is too large, so a busy company works too; it only takes longer. When the report is still slow, untick **Show Documents of Differences**: the account lines come back in a few seconds.

## Related topics

- [Initial setup and first import](initial-setup-and-first-import.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Troubleshooting](troubleshooting.md)
