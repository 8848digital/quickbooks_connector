<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Employees

ERPNext **Employees** and QuickBooks **Employees** follow each other both ways, and an employee can be the party on Journal Entries, Payment Entries, expenses and deposits. Payroll is not part of this: the QuickBooks API has no payroll (see [Limitations and roadmap](limitations-and-roadmap.md)).

## 1. What is synced

| ERPNext Employee | QuickBooks Employee |
|---|---|
| First Name, Middle Name, Last Name | Given name, middle name, family name |
| Full Name | Display name |
| Preferred email (else Company Email, else Personal Email) | Email |
| Mobile | Phone (else mobile) |
| Current Address | Address (one QuickBooks address line per line, at most five) |
| Status **Active** / any other status | Active / inactive |
| Status **Left** with **Relieving Date** | Inactive, with the release date |
| Employee Number (else the employee ID, e.g. `HR-EMP-00007`) | Employee ID |

Hire date, birth date and gender are sent when a QuickBooks employee is created, and read when an ERPNext employee is created. Pay rates, pay schedules and other payroll fields are not synced.

The link between the two records is the **QuickBooks Entity Map** row with entity **Employee**. There is no QuickBooks ID field on the Employee form.

## 2. Created when needed

**ERPNext → QuickBooks.** An employee is sent the first time a Journal Entry or Payment Entry needs it:

1. If it is linked already, the link is used.
2. Otherwise the connector links the active QuickBooks employee with **exactly the same display name**.
3. Otherwise it creates the QuickBooks employee.

Display names are shared by QuickBooks customers, vendors and employees. If a customer or vendor already has the name, the push stops with "Cannot create employee '…' in QuickBooks: the name is already used…". Rename one of them, then **Retry**.

**QuickBooks → ERPNext.** Every pull reads the QuickBooks employees changed since the last pull:

1. A linked employee gets the changed fields.
2. An unlinked one is linked to the **one** ERPNext employee of the company with the same **Full Name** and no link yet.
3. Otherwise it is created in ERPNext, unless it is inactive. An inactive employee is created only when a transaction needs it.

A new ERPNext employee gets the QuickBooks hire date as **Date of Joining** (else today). ERPNext needs a **Gender** and a **Date of Birth**. QuickBooks often doesn't have them, so they can stay empty, and a comment on the employee says what to fill in. ERPNext asks for them the next time someone saves the employee by hand.

## 3. Edits, both ways

An edit is sent when a linked employee is saved, and pulled when the QuickBooks employee changes. Only the fields that changed are written. If an employee changed in both systems since the last sync, a **Conflict** Sync Issue is opened and the system that created the employee wins, as for customers ([Customers, suppliers and items](customers-suppliers-and-items.md)).

Status from QuickBooks: inactive with a release date → **Left** with that **Relieving Date**; inactive without one → **Inactive**; active → **Active**.

## 4. Employees on transactions

| ERPNext | QuickBooks |
|---|---|
| Journal Entry row with party type **Employee** (push and pull) | Journal entry line with the employee as name |
| Payment Entry **Pay**, party type Employee | **Check** (an expense paid from the bank or card account) with the employee as payee, one line on the employee's account (**Paid To**) |
| Payment Entry **Receive**, party type Employee | **Deposit** to the bank account, one line on the employee's account (**Paid From**) with the employee |
| Journal Entry, payee in **Pay To / Recd From** (pull) | **Expense** or **Check** with an employee as payee ([Bills, vendor credits and expenses](bills-vendor-credits-and-expenses.md)) |
| Journal Entry row with the employee (pull) | **Deposit** line with an employee, on a receivable or payable account ([Bank, cash and card movements](bank-cash-and-card-movements.md)) |

Rules:

- **QuickBooks allows only a customer on Accounts Receivable and only a vendor on Accounts Payable.** An employee row on an ERPNext account linked to QuickBooks A/R or A/P stops with "Not supported yet: employee … on account …". Link the account to another QuickBooks account type, for example *Other Current Assets* for employee advances or *Other Current Liabilities* for amounts owed to employees, in **Quickbooks Setting → Account Links**. Then **Retry**.
- A Payment Entry to or from an employee is paid from (or into) a **Bank** or **Credit Card** account, in the company currency: QuickBooks employees have no currency.
- Taxes and deductions on an employee payment are not sent.
- A Payment Entry's allocations (for example to a Journal Entry) are not sent. The amounts meet on the employee's account in both systems.
- Cancelling the Payment Entry deletes the QuickBooks Check or Deposit.

### Example

1. In ERPNext, create Employee **Maria Lopez**: Mobile `555-0142`, **Company Email** `maria@example.com`, Status **Active**.
2. Create account **Employee Advances** (Asset, under *Loans and Advances*), and link it in **Quickbooks Setting → Account Links** to a QuickBooks *Other Current Assets* account of the same name.
3. Create and submit a Payment Entry: **Pay**, party type **Employee**, party **Maria Lopez**, **Paid From** *Checking*, **Paid To** *Employee Advances*, amount **$300**.

**Expected result**
- **QuickBooks:** the **Employees** list (under **Payroll**, or **Workers** without payroll) shows `Maria Lopez` with phone `555-0142`. **Expenses** shows a **Check** for $300 from *Checking*, payee *Maria Lopez*, category *Employee Advances*.
- **ERPNext:** the Payment Entry is **Synced**; its comment says "QuickBooks Check … created". The QuickBooks Entity Map has an **Employee** row for Maria Lopez.
4. In QuickBooks, change Maria's phone to `555-0199`, then click **Pull from QuickBooks** in ERPNext.

**Expected result:** Maria's **Mobile** is `555-0199`.

## 5. Not synced

- **Payroll**: paychecks, payroll liabilities, pay items, time for payroll. The QuickBooks Accounting API has none of it. Run payroll in QuickBooks or ERPNext, and bring the totals over as a Journal Entry.
- Deleting an employee: QuickBooks can't delete employees, only make them inactive. Set the ERPNext status to **Left** or **Inactive** instead.
- Other party types (Shareholder…) on Journal Entries and Payment Entries.
