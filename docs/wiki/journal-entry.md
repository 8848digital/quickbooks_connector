# Journal Entry

Journal Entries are synced both ways. A submitted ERPNext Journal Entry becomes a QuickBooks **Journal Entry**. A Journal Entry made in QuickBooks comes into ERPNext with the pull.

## 1. ERPNext → QuickBooks

### What is sent

| ERPNext | QuickBooks |
|---|---|
| Each row of the Journal Entry | A journal line on the same account. A missing QuickBooks account is created and saved in the Entity Map. |
| A row on a receivable or payable account | The line carries the customer or vendor (**Name** column in QuickBooks). |
| A row with a **Reference** to a Sales Invoice or Purchase Invoice | The journal, plus a **$0 Payment** (customer) or **$0 Bill Payment** (supplier) that links the journal to the invoice or bill. The invoice balance drops in QuickBooks, as in ERPNext. |
| Journal Entry in a foreign currency (all rows in EUR, one exchange rate) | The journal in EUR with that exchange rate. |
| Journal Entry with rows in USD (company currency) and in **one** foreign currency, for example EUR | The journal in EUR with the EUR rows' exchange rate. Each USD row is converted into EUR (USD amount ÷ rate). QuickBooks still books it on the USD account at the USD amount. A rounding cent goes on the largest converted row, so the journal balances. |

:::note
**Possible $0.01 difference.** QuickBooks stores a USD row of a EUR journal as a EUR amount (USD amount ÷ rate, rounded to the cent), and shows it in USD as that EUR amount × rate. With an uneven rate, for example 1.0837, the USD amount in QuickBooks can differ from ERPNext by $0.01 on that row. The account balance in the [Balance check](balance-check.md) can then differ by $0.01 too. Correct it with a small Journal Entry in USD if it matters.
:::

**Voucher types sent:** Journal Entry, Bank Entry, Cash Entry, Credit Card Entry, Contra Entry, Write Off Entry, Credit Note, Debit Note, Opening Entry, Depreciation Entry.

**Not sent (status Skipped):**
- **Exchange Rate Revaluation** and **Exchange Gain Or Loss**. QuickBooks books its own exchange differences, so sending ERPNext's would count them twice.
- Journal Entries that the pull made from QuickBooks.

### Three ways to push

| Way | How |
|---|---|
| Automatically | Tick **Auto Push Journal Entry on Submit** in Quickbooks Setting. The push runs a few seconds after you submit, in the background. |
| One journal | On a submitted Journal Entry, click **QuickBooks > Push to QuickBooks** (or **Update in QuickBooks**). |
| Allocations | A Credit Note / Debit Note allocation made by **Payment Reconciliation** is always sent when the invoice and the note are already in QuickBooks. See [Reconciliation](reconciliation.md). |

The form header shows **QuickBooks: Synced**, **Pending**, **Error**, **Skipped** or **Deleted**. The fields are in the **QuickBooks** section at the bottom.

### Cancel and amend

| Action | QuickBooks |
|---|---|
| **Cancel** | The $0 links are deleted first, then the journal. Each deletion is recorded in a comment and the Sync Log. If a link can't be deleted, the journal is kept and a Sync Issue opens. |
| **Amend** and submit | The **same** QuickBooks journal is updated. |

### Example: write off part of an invoice

1. Sales Invoice for Sunrise Landscaping, $100, synced.
2. New **Journal Entry**, type **Write Off Entry**:
   - debit **Write Off** $30;
   - credit **Debtors**, party Sunrise Landscaping, **Reference** = the invoice.
3. Submit, then **QuickBooks > Push to QuickBooks**.

**Expected result:**
- QuickBooks has a journal (debit Write Off $30, credit Accounts Receivable $30, name Sunrise Landscaping).
- A $0 Payment links the invoice ($30) and the journal ($30).
- The invoice balance is **$70** in both systems.

### Not supported

The push stops with status **Error** and a Sync Issue "Not supported yet: …":

- rows in **two different foreign currencies** (for example EUR and GBP) in one Journal Entry. QuickBooks allows the company currency and one foreign currency. Make one Journal Entry per currency;
- two exchange rates for the foreign currency in one Journal Entry;
- in a foreign-currency journal, a customer or supplier row on a USD receivable or payable account (QuickBooks needs the customer or vendor line in the journal currency);
- party types other than Customer, Supplier and Employee (Shareholder…) on a row;
- an employee row on an account linked to QuickBooks Accounts Receivable or Accounts Payable (QuickBooks allows only customers and vendors there). See [Employees](employees.md#4-employees-on-transactions).

## 2. A Payment Entry that pays a Journal Entry

A Payment Entry can refer to a Journal Entry (for example, a customer debit journal). The Payment Entry push first sends the journal if it is not in QuickBooks yet. The QuickBooks Payment then applies that journal as a line.

## 3. QuickBooks → ERPNext

| In QuickBooks | In ERPNext |
|---|---|
| New journal entry | A submitted **Journal Entry** on the matching accounts. Lines on Accounts Receivable or Accounts Payable take the customer or vendor as the party. |
| Edited: amount, account, name or date changed | The Journal Entry is **cancelled and amended** (new "-1" entry). |
| Edited: memo only | Nothing changes except the stored sync token. |
| Deleted | The Journal Entry is **cancelled**, with a comment. |

**Cancelling a pulled Journal Entry in ERPNext** cancels it in ERPNext only. QuickBooks keeps its journal entry, and a comment on the Journal Entry says so. Delete or void it in QuickBooks if it is wrong there too. The same applies to the journal entries the pull makes for expenses and credit applications.

**A journal made in ERPNext and edited in QuickBooks.** The pull compares the QuickBooks journal with what the push sent (QuickBooks account, customer or vendor, debit or credit, amount, date):

| In QuickBooks | In ERPNext |
|---|---|
| Not changed since the push | Skipped (our own push). |
| Edited, but no amount, account, name or date changed (for example the memo) | Only the stored sync token changes. |
| Edited: amount, account, name or date changed | The Journal Entry is **cancelled and amended** ("-1"). The amendment keeps the ERPNext remark, voucher type and reference, and on each row QuickBooks did not move to another account, the ERPNext account, cost center and row remark. Cancelling it later in ERPNext still removes the journal from QuickBooks. |
| Edited, and a row of the Journal Entry references an invoice, bill or other document | Not changed automatically. A comment and a Sync Issue *Has Payments* tell you to amend it by hand. |
| Deleted or voided | As the setting **When a document made in ERPNext is deleted or voided in QuickBooks** says: kept and flagged (default) or cancelled. See [Edits, voids and deletes](edits-voids-and-deletes.md#5-a-document-made-in-erpnext-is-deleted-or-voided-in-quickbooks). |

Example: Journal Entry ACC-JV-2026-00123 (Office Expenses debit 45, Checking credit 45) is pushed as QuickBooks journal 1246. In QuickBooks both lines are changed to 60. The next pull cancels ACC-JV-2026-00123 and submits ACC-JV-2026-00123-1 with 60 / 60, comment "Replaces ACC-JV-2026-00123: the journal entry was edited in QuickBooks."

The deduction and supplier-advance journals of a Payment Entry are **skipped**: they belong to the Payment Entry.

A QuickBooks line on Accounts Receivable or Accounts Payable without a customer or vendor fails with a Sync Issue: ERPNext needs a party on those accounts.

## Related topics

- [Reconciliation](reconciliation.md)
- [Payment Entry](payment-entry.md)
- [Edits, voids and deletes](edits-voids-and-deletes.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
