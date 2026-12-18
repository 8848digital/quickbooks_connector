# Payments and bill payments from QuickBooks

Payments received and bills paid in QuickBooks arrive in ERPNext as Payment Entries, allocated to the same invoices and bills.

## 1. What each payment becomes

| QuickBooks | ERPNext |
|---|---|
| **Receive payment** applied to invoices | Payment Entry (Receive) allocated to those Sales Invoices |
| Part of a payment **not applied** | The unallocated part of the Payment Entry: an advance you can use later |
| **Pay bills** | Payment Entry (Pay) allocated to the Purchase Invoices |
| A $0 payment that only applies a **credit memo** or **vendor credit** | No Payment Entry; a Credit Note / Debit Note journal entry links the credit to the invoice or bill |
| A payment whose invoices change, **same total** | The same Payment Entry is re-linked (reconcile / unreconcile), no cancel and amend. See [Reconciliation](reconciliation.md) |
| A $0 payment that applies an ERPNext Payment Entry's deduction journal | The unallocated amount of that Payment Entry is allocated to the invoice |
| A payment (often $0) that applies a **journal entry credit** to an invoice or bill | The Journal Entry's customer (or supplier) row is reconciled against the invoice or bill, as **Payment Reconciliation** does. The money of the payment, if any, pays the rest |
| A payment that pays a **journal entry charge** (a journal that debits the customer or credits the vendor) | The Payment Entry is allocated to that Journal Entry |

### Example

1. In QuickBooks, click **+ New > Receive payment**: customer **Sunrise Landscaping**, amount $100, tick the invoice pulled earlier.
2. Click **Save and close**.
3. In ERPNext, click **Pull from QuickBooks**.

**Expected result**

| | QuickBooks | ERPNext |
|---|---|---|
| Payment | $100 applied to the invoice | Payment Entry $100 allocated to the Sales Invoice (result *Created*) |
| Invoice | Balance = total − 100 | **Partly Paid**, same outstanding |

### Which bank, cash or card account

The Payment Entry uses the account the money went to in QuickBooks: **Deposit to** on a payment, the bank account or credit card on a bill payment.

1. The connector looks for that QuickBooks account in the **Account Links** table of Quickbooks Setting.
2. If it is not there, it uses the Entity Map, then an ERPNext account with the same name in the company.
3. The account must be a Bank or Cash account (not a group), in the company currency or the payment currency.
4. If no account is found, the connector **creates the ERPNext account**, the same way as for bills and expenses:
   - name and currency from the QuickBooks account;
   - parent group from **Parent Group per QuickBooks Account Type** in Quickbooks Setting, else the standard group;
   - account type: QuickBooks **Bank** → Bank (under Bank Accounts); **Credit Card** → Bank, under Current Liabilities; **Undeposited Funds** → Cash.

   The new account is linked in the Entity Map, so the next payment into the same QuickBooks account finds it.
5. There is no default account. If the account can't be created (for example, no parent group), the payment is **not** pulled: a Sync Issue **Missing Mapping** names the QuickBooks account. Fix the cause (set the parent group, or link the account in **Account Links**); the next pull tries again.

A payment with no **Deposit to** account is in **Undeposited Funds** in QuickBooks. It goes to the ERPNext account linked to Undeposited Funds, or to a new Cash account named **Undeposited Funds**.

**Example:** a payment deposited to **Savings** in QuickBooks, with no ERPNext account linked, creates **Savings - UTC** (Bank, under Bank Accounts) and the Payment Entry is paid to it.

**Example:** a bill paid from **Checking** in QuickBooks is a Payment Entry paid from **Checking - UTC**, when Checking - UTC is linked to Checking in Account Links.

## 2. Payments that come with their documents

When an invoice, credit memo, bill or vendor credit is pulled, the payments QuickBooks links to it are fetched and pulled too, whatever their date. So an invoice imported today arrives with the payment made on it last month.

A payment that pays an invoice not in ERPNext is allocated only to the invoices ERPNext has; the rest stays unallocated. A payment that applies a **credit** to an invoice not in ERPNext fails with a Sync Issue instead of putting the credit elsewhere. Pull or import the missing invoice, then **Retry**.

## 3. Changes made later in QuickBooks

| In QuickBooks | In ERPNext |
|---|---|
| Only the invoices it pays changed (same amount, company currency) | The Payment Entry is re-linked to the new invoices. No amend. |
| Any other change: **Deposit to** / bank / card account, amount, exchange rate, date, reference number, customer or vendor, currency | At the next pull the Payment Entry is cancelled and amended with all the QuickBooks values. A comment on the amendment lists what changed. A missing bank or card account is created first (see above). |
| The payment is voided or deleted | The Payment Entry is cancelled. (A payment made in ERPNext follows the setting *When a document made in ERPNext is deleted or voided in QuickBooks*: see [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks).) If the payment applied a credit memo or vendor credit, the credit journal entry is cancelled too, so the invoice and the credit are open again (also for a $0 payment that only applied a credit). If the payment was pushed from ERPNext with deductions, its deduction journal is deleted in QuickBooks too |
| A $0 payment that applied a journal credit is voided or deleted | A "Not supported yet" Sync Issue asks you to remove the link with **Unreconcile Payment** on the Journal Entry. The issue closes at the next pull after that |
| The invoice it pays is edited or voided | See [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md) |

**Example:** in QuickBooks, payment 757 is moved from **Checking** to **Savings**, its date to 10 Dec and its amount from 60 to 80. At the next pull, ACC-PAY-2026-00114 is cancelled and the amendment is paid to **Savings - UTC**, dated 10 Dec, for 80. The invoice outstanding drops by the extra 20.

## 4. Cancelling a pulled payment in ERPNext

You can cancel a pulled Payment Entry in ERPNext. The connector then frees the invoices in QuickBooks too:

| Pulled from | On cancel in ERPNext |
|---|---|
| QuickBooks **Payment** | Voided, else **set to $0** (QuickBooks often refuses to void through the connection; $0 frees the invoices the same way). A green message says which. |
| QuickBooks **Bill Payment** | **Deleted** (QuickBooks can't void it), after a comment and a Sync Log entry record what it was. |

### Example

1. In QuickBooks, receive $40 from Sunrise Landscaping on an invoice. Pull.
2. In ERPNext, open the new Payment Entry and click **Cancel**.

**Expected result:** a green message "QuickBooks payment … voided" or "… set to 0". The invoice balance goes back up by $40 in both systems.

## Related topics

- [Payment Entry](payment-entry.md) (to QuickBooks)
- [Invoices, credit memos and sales tax](invoices-credit-memos-and-sales-tax.md)
- [Edits, voids and deletes in QuickBooks](edits-voids-and-deletes.md)
- [How pulling works](how-pulling-works.md)
