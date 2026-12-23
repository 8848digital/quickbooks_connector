# Bills, vendor credits, expenses and card refunds

Bills, vendor credits and expenses entered in QuickBooks arrive in ERPNext as Purchase Invoices, debit notes or Journal Entries.

## 1. What each QuickBooks record becomes

| QuickBooks | ERPNext |
|---|---|
| **Bill** | Submitted **Purchase Invoice** |
| **Vendor Credit** | Submitted **debit note** (Purchase Invoice return) |
| **Expense** or **Check** with a **vendor** as payee | **Paid** Purchase Invoice, paid from the QuickBooks bank or card account |
| **Expense** or **Check** with another payee, or none | **Journal Entry**: expense accounts debited, the bank or card account credited. An employee payee is the **Pay To / Recd From** ([Employees](employees.md)) |
| **Credit card credit** (card refund) with a vendor as payee | **Paid** Purchase Invoice **return**: money back into the card account |
| **Credit card credit** with another payee, or none | Journal Entry with the sides swapped |

The mode of payment follows QuickBooks: Cash → *Cash*, Check → *Cheque*, Credit Card → *Credit Card*.

## 2. Bills

### Example

1. In QuickBooks, click **+ New > Bill**: vendor **Greenleaf Nursery**, category *Supplies*, $200.
2. Click **Save and close**.
3. In ERPNext, click **Pull from QuickBooks**.

**Expected result:** a submitted Purchase Invoice of $200 for Greenleaf Nursery (result *Created*). Expense accounts used on the bill lines are created under **Parent Group for Pulled Expense Accounts** (else *Indirect Expenses*) if ERPNext doesn't have them.

When QuickBooks applies a Vendor Credit to a bill, ERPNext gets a **Debit Note** journal entry linking the debit note and the Purchase Invoice.

## 3. Expenses

### Example: card expense to a vendor

1. In QuickBooks, click **+ New > Expense**: payee **Greenleaf Nursery**, payment account **Visa**, category *Supplies*, $70.
2. Click **Save and close**.
3. Pull.

**Expected result:** a **paid** Purchase Invoice of $70, **Mode of Payment** *Credit Card*, paid from the ERPNext account linked to Visa.

### Example: check without a payee

1. In QuickBooks, click **+ New > Check**: no payee, bank account **Checking**, category *Supplies*, $33.25.
2. Save and pull.

**Expected result:** a **Journal Entry**: Supplies debited $33.25, Checking credited $33.25.

### Example: card refund

1. In QuickBooks, click **+ New > Credit card credit**: payee **Greenleaf Nursery**, account **Visa**, category *Supplies*, $25.
2. Save and pull.

**Expected result:** a paid **Purchase Invoice return** of −$25, with the card account credited back.

:::note
An expense **edited** in QuickBooks is cancelled and amended in ERPNext. An expense **deleted** in QuickBooks is cancelled in ERPNext. See [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md).
:::

## Related topics

- [How pulling works](how-pulling-works.md)
- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Purchase Invoice and debit notes](purchase-invoice-and-debit-notes.md) (to QuickBooks)
- [Multi-currency](multi-currency.md)
