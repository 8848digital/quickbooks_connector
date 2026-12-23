# Customers, suppliers and items

Customers, suppliers and items are created in QuickBooks the first time a document needs them, and later edits made in ERPNext are sent there too.

## 1. Created on demand

You don't have to push masters first. When an invoice, bill, credit note, debit note or payment is pushed, the connector checks its customer or supplier and its items:

1. If the record already has a **QuickBooks ID**, it is used.
2. Otherwise the connector looks for an active QuickBooks record with **exactly the same name** and links it.
3. Otherwise it creates the record in QuickBooks.
4. The **QuickBooks ID** is saved on the ERPNext record.

This needs **Create Missing Masters in QuickBooks on Push** to be on (the default).

### Example

1. Create Customer **Sunrise Landscaping** (Customer Name `Sunrise Landscaping`).
2. Create Item **HOSE-01**, Item Name `Garden Hose 50 ft`, untick **Maintain Stock**.
3. Create and submit a Sales Invoice for Sunrise Landscaping with HOSE-01.

**Expected result**
- **ERPNext:** the customer and the item now have a **QuickBooks ID**.
- **QuickBooks:** **Sales > Customers** lists `Sunrise Landscaping`; **Products and services** lists `HOSE-01` with the description *Garden Hose 50 ft*.

## 2. How names are matched

| ERPNext | QuickBooks |
|---|---|
| Customer > Customer Name | Customer > Display Name |
| Supplier > Supplier Name | Vendor > Display Name |
| Item > Item Code | Item > Name |

Name rules QuickBooks imposes:

- **Customers and vendors share one list of names.** A customer and a vendor can't both be called `Greenleaf Nursery`. The push fails with "Cannot create Customer '…' in QuickBooks: the name is already used by another QuickBooks customer, vendor or employee" and opens a Sync Issue of type *Validation*.
- A `:` is replaced with `-` (QuickBooks reads `a:b` as "item b under item a").
- Names are cut to **100 characters**.

## 3. Edits sent to QuickBooks

Edits of a linked record are sent when you save it, after a **Rename**, and (in the background, a few seconds later) when you change one of its addresses, contacts or prices. Only the fields that changed since the last sync are sent.

| Record | Sent to QuickBooks |
|---|---|
| Customer | Customer Name (also after **Rename**), primary contact (first and last name, email, mobile number), billing address, shipping address, **Payment Terms Template** (as a QuickBooks Term), Disabled (inactive) |
| Supplier | Supplier Name (also after **Rename**), primary contact, billing address, Payment Terms Template, Disabled, **Is IRS 1099 reporting required for supplier?** (as *Track payments for 1099*) and **Tax ID** (only when it changed: see [1099 contractors](#6-1099-contractors)). A QuickBooks vendor has no shipping address. |
| Item | Item Code (also after **Rename**) as the QuickBooks Name, description, the price in the **selling** price list in the company currency as the sales price, the price in the **buying** price list in the company currency as the cost, Disabled |

- **Shipping address:** the address with **Preferred Shipping Address** ticked, else an address of type *Shipping*.
- **Payment terms:** the QuickBooks Term with the template's name is used, or created. Only templates with one row (100 %, days after the invoice date) can be sent; others open a "Not supported yet" Sync Issue and the other changes are still sent.
- **Currency** can't change in QuickBooks once the customer or vendor exists. Changing it in ERPNext opens a "Not supported yet" Sync Issue.
- **Merging** two records with **Rename > Merge** is not sent. A Sync Issue asks you to merge them in QuickBooks too.

### Example: rename and disable a supplier

1. Open Supplier **Greenleaf Nursery**.
2. Change **Supplier Name** to `Greenleaf Nursery Ltd`.
3. Click **Save**.
4. Tick **Disabled**.
5. Click **Save**.

**Expected result**
- **QuickBooks:** the vendor's Display Name is `Greenleaf Nursery Ltd`. After step 5 the vendor is **inactive** (Vendors list, filter *Inactive*).

:::caution
QuickBooks won't make a customer or vendor inactive while it has an open balance. The other changes are saved, the record stays active, and an orange message and a Sync Issue explain why. Settle or cancel the open documents first (untick **Disabled**, cancel, tick **Disabled** again), then click **Retry** on the Sync Issue.
:::

## 4. Edits pulled from QuickBooks

- Pulled documents create the customer, vendor or item they need, or link a same-named one.
- **Pull from QuickBooks** (and the 5-minute auto pull) also reads customers, vendors and items changed in QuickBooks, and applies what changed:

| QuickBooks | ERPNext |
|---|---|
| Display Name | Customer Name / Supplier Name. The document itself is renamed only when **Rename ERPNext documents from QuickBooks** is on in Quickbooks Setting (and the new name is free). |
| Billing address, shipping address | The billing / shipping **Address** (updated, or created and linked) |
| First / last name, email, phone | The primary **Contact** (updated, or created) |
| Terms | **Payment Terms Template** with the same name (created if missing) |
| Active | Disabled |
| Track payments for 1099, Tax ID (vendors) | Is IRS 1099 reporting required, Tax ID (never a masked tax ID: see [1099 contractors](#6-1099-contractors)) |
| Item Name | Item Name. The **Item Code** is renamed only with the same setting. |
| Item description, sales price | Description; the price in the selling price list in the company currency |

- Fields that exist only in ERPNext stay as they are: customer group, territory, credit limit, item group, UOM, Maintain Stock, valuation.
- **Sync Customers**, **Sync Suppliers** and **Sync Items** (menu **Sync**) import all QuickBooks records of that type. QuickBooks *Category* items are skipped.
- The first time a record is synced this way, only values QuickBooks has are filled in; nothing in ERPNext is cleared.

## 5. Changed in both systems (conflict)

If a record changed in ERPNext **and** in QuickBooks since the last sync, the system where it was **created** wins:

- **Created in ERPNext:** the ERPNext version is sent to QuickBooks and overwrites it.
- **Created in QuickBooks:** nothing is sent, and the QuickBooks version is pulled over the ERPNext one a few seconds later.

A Sync Issue with error type **Conflict** keeps both versions in its details. It stays open until you mark it resolved.

**Example:** customer `Bay Gardens` was created in ERPNext. Someone changes its phone in QuickBooks, and before the next pull someone else changes its contact's mobile number in ERPNext. On save, QuickBooks gets the ERPNext number and a Conflict issue shows both numbers.

## 6. 1099 contractors

In QuickBooks a contractor is a vendor with **Track payments for 1099** ticked and a tax ID. In ERPNext it is a Supplier with **Is IRS 1099 reporting required for supplier?** ticked and a **Tax ID**. The two pairs follow each other both ways, with the rules of sections 3 to 5.

| ERPNext Supplier | QuickBooks Vendor |
|---|---|
| Is IRS 1099 reporting required for supplier? | Track payments for 1099 |
| Tax ID | Business ID No. / Social Security No. (tax ID) |

- **QuickBooks hides the tax ID.** When it is read, QuickBooks shows only the last digits (for example `XXXXXX6789`). The connector never writes such a value into ERPNext. When the tax ID changes in QuickBooks, ERPNext keeps its value and the supplier gets a comment with the digits QuickBooks shows: enter the new tax ID in ERPNext.
- **The full tax ID is sent only when it changed in ERPNext**, and when a new vendor is created. The connector does not store the tax ID: the sync remembers only a fingerprint of it.
- A supplier made from a QuickBooks vendor gets the 1099 tick. It gets the tax ID only if QuickBooks returned it in full.
- The 1099 field comes with ERPNext's United States regional setup (a company in the United States). Without it, only the tax ID is synced.
- **1099 forms are filed in QuickBooks** (Expenses > Contractors > Prepare 1099s). The QuickBooks API has no 1099 forms and no 1099 account mapping. Pay contractors as usual: bills, bill payments and expenses are synced.

### Example

1. Open Supplier **Greenleaf Nursery** (linked to QuickBooks).
2. Tick **Is IRS 1099 reporting required for supplier?** and enter **Tax ID** `12-3456789`.
3. Click **Save**.

**Expected result**
- **QuickBooks:** the vendor has **Track payments for 1099** ticked, and its tax ID ends in `6789`.
- Saving the supplier again without a change sends nothing.

## Related topics

- [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md)
- [Purchase Invoice and debit notes](purchase-invoice-and-debit-notes.md)
- [Troubleshooting](troubleshooting.md)
- [Settings reference](settings-reference.md)
