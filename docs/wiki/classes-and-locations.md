# Classes and locations

QuickBooks **classes** and **locations** can follow your documents both ways: a class becomes an ERPNext **Cost Center**, and a location becomes a value of the accounting dimension **QuickBooks Location**. This is optional. Both settings are off by default, and while they are off nothing changes.

## 1. Before you start

1. In QuickBooks, open **Settings > Account and settings > Advanced > Categories**.
2. Turn on **Track classes** and pick **One to each row in transaction** or **One to entire transaction**. Turn on **Track locations** if you use locations.
3. In ERPNext, open **Quickbooks Setting > Classes and Locations**.
4. Tick **Sync Classes (Cost Centers)** and/or **Sync Locations**. Save.

| Setting | When you save |
|---|---|
| Sync Classes (Cost Centers) | Refused if class tracking is off in QuickBooks: "Class tracking is off in QuickBooks. Turn it on first …". |
| Sync Locations | Refused if location tracking is off in QuickBooks. When accepted, the accounting dimension **QuickBooks Location** is created: every accounting document gets a **QuickBooks Location** field. |

Both need a connection to QuickBooks. If someone turns tracking off in QuickBooks later, the connector stops sending and reading that part, without an error.

## 2. How they match

| QuickBooks | ERPNext | How the pair is found |
|---|---|---|
| Class *East* | Cost Center `East - UTC` | The Entity Map link, else the same name, else it is created on the other side. A sub-class *East:Boston* becomes `East - Boston - UTC`. New cost centers go under the company's root cost center. |
| Location *Boston* | QuickBooks Location `Boston` | Its QuickBooks ID, else the same name, else it is created on the other side. |

The company's **default cost center** (`Main - UTC`) and group cost centers have no class: a document on `Main - UTC` goes to QuickBooks without a class, and a QuickBooks line without a class comes in on `Main - UTC`, as before.

The links are in **QuickBooks Entity Map** (QBO Entity *Class* or *Department*).

## 3. Where they go

| Document | Class | Location |
|---|---|---|
| Sales Invoice, credit note, paid (POS) Sales Invoice ↔ Invoice, CreditMemo, SalesReceipt | **One to each row**: each item row's cost center. **One to entire transaction**: the invoice's cost center (else the first row's). | The document's QuickBooks Location |
| Purchase Invoice, debit note ↔ Bill, VendorCredit; expenses from QuickBooks | Each item row's cost center | The document's QuickBooks Location |
| Journal Entry ↔ JournalEntry | Each row's cost center | Each row's QuickBooks Location |

Not covered: customer payments (QuickBooks has no class or location on them), bill payments, deposits and transfers.

## 4. Edits

- A submitted ERPNext document can't change its cost center: cancel and amend it. The amendment goes to QuickBooks with the new class.
- A class or location changed in QuickBooks on a document that came from QuickBooks is a financial edit (it changes the ledger): the pull cancels and amends the ERPNext document, as for an amount change.

## 5. Example

1. In QuickBooks, create class **East**. In ERPNext, create cost center **West** under *US Test Co*.
2. In ERPNext, create a Sales Invoice for **Test cus 1**, item **Design** $100, row cost center **West - UTC**. Submit.
   **Expected:** the QuickBooks invoice line has class **West** (created in QuickBooks).
3. In QuickBooks, create an invoice for **Test cus 1**, item **Design** $50, class **East**. Pull.
   **Expected:** the ERPNext invoice row has cost center **East - UTC** (created in ERPNext).

## Related topics

- [Settings reference](settings-reference.md)
- [Journal Entry](journal-entry.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
