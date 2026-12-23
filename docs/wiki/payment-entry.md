# Payment Entry

A submitted Payment Entry is sent to QuickBooks: money received from a customer becomes a QuickBooks **Payment**, money paid to a supplier a **Bill Payment**. Advances, deductions, credit notes, foreign currency, cancel and amend are all followed.

## 1. What each Payment Entry becomes

| ERPNext Payment Entry | QuickBooks |
|---|---|
| **Receive** from a Customer, against invoices | **Payment** applied to those invoices |
| **Receive** from a Customer, not allocated (advance) | **Payment** left **unapplied** |
| **Pay** to a Supplier from a bank account | **Bill Payment**, type **Check** |
| **Pay** to a Supplier from a credit card account | **Bill Payment**, type **Credit Card** |
| **Pay** to a Supplier, not allocated (advance) | **Journal Entry**: debit Accounts Payable (the vendor), credit the bank |
| Any of the above with **Deductions** | A **Journal Entry** for the deductions, applied inside the payment |
| **Internal Transfer** | **Transfer** (see [Bank, cash and card movements](bank-cash-and-card-movements.md)) |
| **Pay** to a Customer (refund) | **Check** with an Accounts Receivable line, linked to the credit notes it pays |
| **Receive** from a Supplier (refund) | **Deposit** with an Accounts Payable line, linked to the debit notes it settles |

The bank or card account is chosen through **Account Links** in Quickbooks Setting (same name by default). A cash account without a link goes to **Undeposited Funds**.

## 2. Where to see the sync

The **QuickBooks** section is at the bottom of the Payment Entry. The form header also shows an indicator such as **QuickBooks: Synced**.

| Field | Description |
|---|---|
| QuickBooks Sync Status | **Pending** (queued), **Synced**, **Error**, **Voided** (customer payment cancelled) **Deleted** (bill payment cancelled, or its QuickBooks record was deleted in QuickBooks) or **Voided in QuickBooks** (its QuickBooks record was voided in QuickBooks): see [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks)). |
| QuickBooks Entity | Payment, BillPayment or JournalEntry. |
| QuickBooks Payment ID | The QuickBooks Payment (Receive). |
| QuickBooks Bill Payment ID | The QuickBooks Bill Payment (Pay). |
| QuickBooks Journal Entry ID (supplier advance) | The journal of a supplier advance, or of the deductions. |
| QuickBooks Reference No | The reference number sent to QuickBooks. |
| QuickBooks Sync Timestamp | When it was last sent. |
| QuickBooks Sync Error | The reason when it failed. |

## 3. Three ways to push

| Way | How | When it runs |
|---|---|---|
| Automatically | Tick **Auto Push Payment Entry on Submit** in Quickbooks Setting (section *Payments and Journal Entries → QuickBooks*). | A few seconds after you submit, in the background. |
| One payment | On a submitted Payment Entry, click **QuickBooks > Push to QuickBooks** (or **Update in QuickBooks** when it is already there). | At once; a message shows the result. |
| Several payments | In the Payment Entry list, select submitted entries, then **Actions > Push to QuickBooks**. | At once for up to 20; more run in the background. The message shows "Sent / skipped / failed". |

:::note
- The automatic push runs **after** the Payment Entry is saved, so a slow QuickBooks never slows down your submit. Reload the form after a few seconds to see **Synced**.
- The automatic push skips Payment Entries dated before the **Sync Start Date**. The button still sends them.
- The automatic push and the button can run at the same time: the second one waits for the first and then only updates the same QuickBooks record. A change made while a push runs is sent by a new push afterwards; it is never dropped. The same holds for Journal Entries.
- An **amendment** of a Payment Entry that is in QuickBooks is always sent, even with auto push off.
:::

Invoices, bills and notes the payment refers to are pushed first if they are not in QuickBooks yet, and so is the customer or supplier.

### Payments QuickBooks refuses

QuickBooks refuses some payments that ERPNext accepts. ERPNext does not stop them: you can save and submit them. When QuickBooks is connected:

- **Save** of a draft shows an orange message: the QuickBooks rule, what to change, and that the push will fail.
- After **Submit**, the push does not send the payment to QuickBooks. **QuickBooks Sync Status** becomes *Error*, and a Sync Issue opens with the rule and how to fix it. This issue is **not retried automatically**: a retry can't help until the payment changes.

| Payment Entry | Refused because | Message starts with |
|---|---|---|
| Customer or Supplier payment with a bank account that is not in the company currency or the party currency (for example a USD customer paid into `EUR Petty Cash - UTC`) | QuickBooks allows only one foreign currency per transaction (error 6000). | "QuickBooks accepts only one foreign currency per payment" |
| **Receive** from a Customer into a QuickBooks **Credit Card** account (for example `Mastercard - UTC`, `Visa - UTC`) | QuickBooks can't deposit a customer payment into a credit card account (error 6430). | "QuickBooks can't deposit a customer payment into a credit card account" |
| **Internal Transfer** between two different foreign currencies (for example EUR → GBP) | Only one foreign currency per transfer. | "QuickBooks accepts only one foreign currency per transfer" |

To fix such a payment: cancel it, amend it with an account the rule allows, and submit the amendment. The cancel closes the Sync Issue by itself, and the amendment goes to QuickBooks.

The check runs only for the QuickBooks company, on or after the **Sync Start Date**. It reads the account type from **Account Links**, else from the account's parent group (a Bank account under **Current Liabilities** is a credit card). Payment Entries that the pull writes are not checked.

**Example:** customer `Test cus 1` (USD) pays $10. Set **Account Paid To** to `EUR Petty Cash - UTC` and click **Save**.

**Expected result:** an orange message: "QuickBooks accepts only one foreign currency per payment. Customer Test cus 1 uses USD, but EUR Petty Cash - UTC is in EUR. To fix it: use an account in USD." Click **Submit**: the payment is submitted. After the push, **QuickBooks Sync Status** is *Error* and the Sync Issue says "QuickBooks rule: … How to fix: cancel ACC-PAY-…, amend it, use an account in USD, and submit it again." Nothing is sent to QuickBooks.

## 4. Payment from a customer

### Example: part payment of one invoice

Sunrise Landscaping has an invoice for **$108.25** (HOSE-01 $100 + 8.25% tax) and pays $60.

1. Open the Sales Invoice and click **Create > Payment**.
2. Set **Account Paid To** `Checking - UTC`, **Mode of Payment** `Cheque`, **Cheque/Reference No** `SL-1001`.
3. Set **Paid Amount** to 60. The invoice row gets **Allocated** 60.
4. Click **Save**, then **Submit**.

**Expected result**

| | ERPNext | QuickBooks |
|---|---|---|
| Payment | Synced, QuickBooks Payment ID filled | Payment $60, reference `SL-1001`, deposited to Checking, applied to the invoice |
| Invoice | Outstanding $48.25, Partly Paid | Balance $48.25 |

One Payment Entry can pay **several invoices**, with a different amount on each. QuickBooks gets one Payment with one line per invoice.

### Example: customer advance used later

Sunrise Landscaping pays $100 in cash before you invoice.

1. Create a Payment Entry: **Payment Type** Receive, **Party** Sunrise Landscaping, **Account Paid To** `Cash - UTC`, **Mode of Payment** `Cash`, **Paid Amount** 100. Leave the references table empty.
2. Click **Save**, then **Submit**.
3. Create a Sales Invoice for Sunrise Landscaping: HOSE-01, Qty 1, Rate 100, no tax.
4. Click **Get Advances Received** and check that the advance has **Allocated Amount** 100.
5. Click **Save**, then **Submit**.

**Expected result**

| Step | ERPNext | QuickBooks |
|---|---|---|
| After step 2 | Payment Entry Synced, unallocated $100 | Payment $100 into **Undeposited Funds**, **unapplied $100** |
| After step 5 | Invoice Paid; the Payment Entry now refers to the invoice | The **same** Payment now applies the new invoice: unapplied $0, invoice balance $0 |

The update after step 5 runs in the background whenever the Payment Entry is already in QuickBooks (or auto push is on).

### Example: write-off deduction

Sunrise Landscaping pays $95 on a $100 invoice and you write off $5.

1. Create a Payment Entry from the invoice: **Paid Amount** 95, invoice **Allocated** 100.
2. In **Payment Deductions or Loss**, add **Account** `Write Off - UTC`, **Amount** 5.
3. Click **Save**, then **Submit**.

**Expected result**

| | ERPNext | QuickBooks |
|---|---|---|
| Deduction | Write Off debited $5 | Journal Entry: debit Write Off $5, credit Accounts Receivable $5 (Sunrise Landscaping) |
| Payment | Synced; Payment ID and Journal Entry ID filled | Payment $95 applying the invoice ($100) and the journal ($5) |
| Invoice | Paid | Balance $0 |

A deduction on a customer **advance** (no invoice in **Payment References**) works too. QuickBooks doesn't accept a journal inside a payment that pays no invoice, so the journal stays on its own: QuickBooks shows an unapplied Payment of $95 and the $5 journal, a $100 credit for the customer, as in ERPNext. When the advance is later used on an invoice, the journal is applied in the payment together with the invoice.

### Example: payment that uses a credit note

The credit note was made with **Update Outstanding for Self** ticked, so its $20 credit is still open.

1. Create a Payment Entry for Sunrise Landscaping: **Paid Amount** 40.
2. In the references table, allocate **60** to the invoice and **−20** to the credit note.
3. Click **Save**, then **Submit**.

**Expected result:** a QuickBooks Payment of $40 with two lines: the invoice $60 and the Credit Memo $20. Both balances are $0 in both systems.

### Example: EUR customer

Berlin Gartenbau (currency EUR, account `Debtors EUR - UTC`) has an invoice of **€100** at exchange rate 1.10 and pays **€60** at rate **1.12** into the USD bank.

1. Create a Payment Entry from the invoice: **Account Paid To** `Checking - UTC`, **Paid Amount** €60, **Source Exchange Rate** 1.12, **Allocated** 60.
2. Click **Save**, then **Submit**.

**Expected result:** a QuickBooks Payment in **EUR**, exchange rate **1.12**, total €60, deposited to Checking. Invoice balance **€40** in both systems.

:::note
Each system books the exchange difference in its own way. The connector doesn't send ERPNext's exchange gain/loss journal. See [Multi-currency](multi-currency.md).
:::

## 5. Payment to a supplier

### Example: bill payment by check

Greenleaf Nursery's bill is **$50**.

1. Open the Purchase Invoice and click **Create > Payment**.
2. Set **Account Paid From** `Checking - UTC`, **Mode of Payment** `Cheque`, **Cheque/Reference No** `GL-PAY-1`.
3. Click **Save**, then **Submit**.

**Expected result**

| | ERPNext | QuickBooks |
|---|---|---|
| Payment | Synced, QuickBooks Bill Payment ID filled | Bill Payment, type **Check**, number `GL-PAY-1`, from Checking |
| Bill | Paid | Balance $0 |

Paid from a credit card account (for example `Visa - UTC`, Mode of Payment `Credit Card`), the Bill Payment has type **Credit Card**.

:::caution
A Bill Payment must come from a QuickBooks **Bank** or **Credit Card** account. A supplier payment from `Cash - UTC` (QuickBooks Undeposited Funds) is sent as a journal and a $0 Bill Payment: see [Paying bills from Cash](#paying-bills-from-cash).
:::

### Example: supplier advance used later

1. Create a Payment Entry: **Payment Type** Pay, **Party** Greenleaf Nursery, **Account Paid From** `Checking - UTC`, **Paid Amount** 25, no references. Submit.
2. Create a Purchase Invoice for Greenleaf Nursery of **$40**, click **Get Advances Paid**, keep **Allocated Amount** 25. Submit.

**Expected result**

| Step | ERPNext | QuickBooks |
|---|---|---|
| After step 1 | Synced, **QuickBooks Journal Entry ID** filled | Journal Entry: debit Accounts Payable $25 (Greenleaf Nursery), credit Checking $25 |
| After step 2 | Bill outstanding $15 | A **$0 Bill Payment** links the bill ($25) and the journal ($25); bill balance **$15** |

### Paying bills from Cash

QuickBooks pays bills only from a **Bank** or **Credit Card** account. `Cash - UTC` is linked to QuickBooks **Undeposited Funds** (an Other Current Asset account), so a supplier payment from it is sent differently:

| Supplier payment from `Cash - UTC` | In QuickBooks |
|---|---|
| Advance (no bill) | JournalEntry: Dr Accounts Payable (supplier), Cr Undeposited Funds |
| Against bills, or an advance used on a bill later | The same JournalEntry, and a **$0 Bill Payment** that applies it to the bills (it names a bank account, but no money moves in it) |
| With deductions (write-off, discount) | Not supported yet: a Sync Issue says so |

**Example:** Bill $318 for supplier EDD. Payment Entry: Pay, **Account Paid From** `Cash - UTC`, $318, the bill in **Payment References**. Submit.

**Expected result:** QuickBooks JournalEntry (Dr A/P EDD $318, Cr Undeposited Funds $318) and a $0 Bill Payment that links the bill and the journal. The bill balance is **$0**.

:::tip
To pay suppliers with real bill payments in cash, create a QuickBooks account **Cash on hand** of type **Bank**, an ERPNext account of type Cash, and link the two in **Quickbooks Setting → Account Links**. Keep `Cash - UTC` linked to Undeposited Funds for customer receipts you bank later.
:::

## 6. Cancel and amend

| Action | Customer payment | Supplier payment |
|---|---|---|
| **Cancel** | The QuickBooks Payment is **set to $0** (QuickBooks doesn't allow voiding it through the connection). Status **Voided**. The invoices are open again. | The Bill Payment is **deleted** (QuickBooks can't void it). A comment and a Sync Log entry record what it was first. Status **Deleted**. |
| **Amend** and submit | The **same** QuickBooks Payment is filled again. | A **new** Bill Payment is created. |

A payment with deductions: the payment is set to $0 **first**, then its journal is deleted. A supplier advance: the $0 link is removed first, then the journal.

### Example

1. Open the $60 payment from section 4 and click **Cancel**.
2. A green message says "QuickBooks payment … set to 0". The invoice is back to $108.25 in both systems.
3. Click **Amend**, keep the allocation, **Save** and **Submit**.

**Expected result:** the same QuickBooks Payment (same ID) shows $60 again; the invoice balance is $48.25 in both systems.

## 7. Reference numbers

The **Cheque/Reference No** (else the Payment Entry name) is sent as the QuickBooks reference number. QuickBooks allows **21 characters**: a longer one is shortened (the `ACC-` prefix dropped first, else the end of the name plus a short code) and the result is shown in **QuickBooks Reference No**.

## 8. Not supported yet

These Payment Entries are not sent. The push stops with status **Error** and a Sync Issue "Not supported yet: …":

- Parties other than Customer, Supplier and Employee (Shareholder…). An employee payment is a QuickBooks Check or Deposit: see [Employees](employees.md#4-employees-on-transactions).
- Taxes on a Payment Entry, and advances booked in a separate party account.
- Deductions on a **supplier advance** (a Pay entry with no bill in **Payment References**).
- Taxes or deductions on a **refund**, and a refund allocated to an invoice that is not a return.

Internal Transfers and refunds are sent: see [Bank, cash and card movements](bank-cash-and-card-movements.md).

Sales Order and Purchase Order references are sent as an **unapplied** amount: QuickBooks has no link from a payment to an order. This is unchanged now that Purchase Orders can be sent ([Purchase orders](purchase-orders.md)).

A **Journal Entry** reference is supported: the journal is sent first if needed, then applied in the payment. See [Journal Entry](journal-entry.md).

Changing the allocations later (Payment Reconciliation, Unreconcile Payment) updates the QuickBooks payment, also when a supplier payment loses all its bills or a QuickBooks payment applies credits. See [Reconciliation](reconciliation.md).

See [Limitations and roadmap](limitations-and-roadmap.md).

## 9. No duplicates on pull

A payment pushed from ERPNext comes back in the next pull as "own push from ERPNext (same SyncToken)" and is skipped. No second Payment Entry is created. A pull that runs while the push is still saving also skips it: every push registers its QuickBooks record at once, so it does not depend on the memo, which someone can edit in QuickBooks.

## Related topics

- [Payments and bill payments from QuickBooks](payments-from-quickbooks.md)
- [Reconciliation](reconciliation.md)
- [Journal Entry](journal-entry.md)
- [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md)
- [Purchase Invoice and debit notes](purchase-invoice-and-debit-notes.md)
- [Multi-currency](multi-currency.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
