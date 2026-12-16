# Manual tests: customer, supplier and item sync both ways

Run these on `site1.local` with the QuickBooks sandbox connected. Each step takes 2–5 minutes.

**Before you start**
- In Quickbooks Setting, leave **Rename ERPNext documents from QuickBooks** unticked. Step 2 ticks it for one check.
- "Pull" below means **Pull from QuickBooks**. The pull now also reads customers, vendors and items changed in QuickBooks.
- Changes to an **Address**, **Contact** or **Item Price** are sent in the background: wait 10 seconds before you look in QBO.
- Pick a suffix `{X}` (for example the time, `1530`). "QBO" means the QuickBooks sandbox. Open each record from its ID in the QuickBooks section of the ERPNext form.
- Create these first:
  - Payment Terms Template `Net 15 {X}`: one row, 100 %, "Day(s) after invoice date", 15 days.
  - Customer `Master Customer {X}`, type Company, with a **Billing** address (`1 Bill St`, Austin), a **Shipping** address (`9 Ship Rd`, Austin, tick **Preferred Shipping Address**) and a primary Contact (Ann Lee, an email, a mobile number).
  - Submit one Sales Invoice for the customer, so it goes to QBO.

| # | Do | Expected in ERPNext | Expected in QBO |
|---|---|---|---|
| 1 | Open the customer. Change **Customer Name** to `Master Customer {X} Ltd`, Save. Then **⋯ > Rename** the document to `Master Customer {X} Renamed`. | The document is renamed. No error. | Display name `Master Customer {X} Ltd`, then `Master Customer {X} Renamed`. The same QBO customer (same ID). |
| 2 | In **QBO**, change the customer's display name to `Master Customer {X} QBO`, Save. Pull. Then tick **Rename ERPNext documents from QuickBooks**, change the QBO display name to `Master Customer {X} Doc`, Save, Pull, and untick the setting. | First pull: **Customer Name** = `… QBO`, the document name is unchanged. Second pull: the document is renamed to `Master Customer {X} Doc`. | – |
| 3 | In ERPNext, edit the shipping address line to `10 New Ship Rd`, Save. Edit the contact: new email, new mobile number, Save. | No error. | After about 10 seconds: Shipping address `10 New Ship Rd`, the new email and phone. |
| 4 | In **QBO**, edit the customer: billing address `5 QBO Bill`, Dallas TX; shipping address `77 QBO Way`, Dallas TX; first name `Bea`; a new email and phone. Save. Pull. | The billing address is `5 QBO Bill`, the shipping address `77 QBO Way`. The primary contact is Bea, with the new email and phone. Pull again: nothing changes (skipped). | – |
| 5 | Create supplier `Master Supplier {X}` with a billing address. Submit a Purchase Invoice for it (so it goes to QBO). Rename it in ERPNext (name field, then **Rename**). Then rename it in QBO and Pull. Cancel the Purchase Invoice, tick **Disabled**, Save. In QBO make the vendor active again, Pull. | After the ERPNext renames: QBO vendor renamed. After the QBO rename: **Supplier Name** changed. After the last pull: **Disabled** unticked. | After Disabled: the vendor is **inactive**. |
| 5b | Submit a new Purchase Invoice for the supplier (leave it unpaid), then tick **Disabled**, Save. | An orange message and a **Partial** Sync Issue: QuickBooks can't make the vendor inactive while it has an open balance. | The vendor stays active; its other changes are saved. |
| 6 | Create item `MASTER-{X}` (non-stock), description "Hedge trimming", and an **Item Price** in the selling price list in USD (`Standard Selling USD` here) of 40. Use it on a Sales Invoice and submit (so it goes to QBO). Then **Rename** the item code to `MASTER-{X}-R`. In **QBO**, set the item's sales price to 55 and its description to "Hedge trimming (QBO)", Save. Pull. | After the pull: the item description is "Hedge trimming (QBO)" and its USD selling Item Price is 55. | After the rename: item name `MASTER-{X}-R`, sales price 40. |
| 6b | In ERPNext, change that Item Price to 60, Save. | – | After about 10 seconds: sales price **60**. |
| 7 | Set **Payment Terms Template** `Net 15 {X}` on the customer, Save. Then in **QBO** set the customer's terms to **Net 30**, Save. Pull. | After the pull: **Payment Terms Template** = `Net 30` (created if it did not exist). | After the save: terms `Net 15 {X}` (a new QBO term). |
| 8 | In **QBO**, change the customer's phone, Save. **Without pulling**, change the contact's mobile number in ERPNext, Save. | A **Conflict** Sync Issue on the customer (it was created in ERPNext, so ERPNext wins). Its details show both versions. It stays **Open** until you mark it resolved. | The phone is the ERPNext number. |
| 8b | In **QBO**, create customer `QBO Customer {X}`, Pull. Change its phone in QBO, Save. Without pulling, change its **Customer Name** in ERPNext, Save. | A **Conflict** Sync Issue (created in QuickBooks, so QuickBooks wins). Within a few seconds the **Customer Name** goes back to the QBO name. | Unchanged. |
| 9 | Change the customer's **Customer Name** to the display name of an existing QBO **vendor** (for example `ABC`), Save. Then change it to `Master Customer {X} Fixed`, Save. | First save: a Sync Issue "Could not rename … the name is already used by another QuickBooks customer, vendor or employee …". Second save: the issue is resolved. | Unchanged after the first save; `Master Customer {X} Fixed` after the second. |
| 10 | Run `bench --site site1.local execute quickbooks_connector.reconcile.run`. | Summary: only the known item (Travis Waldron, invoice 42). | – |

**Pass:** each row behaves as written. Write the IDs you saw next to each step. If a step fails, note the Sync Issue text shown in the QuickBooks section of the form.

**Not in this release** (a Sync Issue says so where it applies): merging records, sub-customers / jobs, accounts and classes, changing a customer's currency after it is in QuickBooks, payment terms with more than one installment or due on a day of the month.
