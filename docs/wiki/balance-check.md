# Balance check (reconcile)

The balance check compares every customer's and vendor's balance in QuickBooks with ERPNext, per currency, so you can prove that both systems agree. It only reads: nothing is changed in either system.

It runs three checks:
- **Net balance** per party: open invoices or bills minus unapplied payments, advances and credits. This is the customer's or vendor's **Balance** in QuickBooks.
- **Open documents** per party: open invoices or bills only, with the documents that explain a difference.
- **Accounts**: the balance of every QuickBooks bank, credit card and Undeposited Funds account against the ERPNext account linked to it (general ledger).

## 1. Run it

1. Open a terminal on the bench.
2. Run:

```bash
bench --site <your site> execute quickbooks_connector.reconcile.run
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

## Related topics

- [Initial setup and first import](initial-setup-and-first-import.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Troubleshooting](troubleshooting.md)
