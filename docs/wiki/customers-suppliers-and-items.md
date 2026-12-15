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

- **Customers and vendors share one list of names.** A customer and a vendor can't both be called `Greenleaf Nursery`. The push fails with "Duplicate Name Exists" and opens a Sync Issue.
- A `:` is replaced with `-` (QuickBooks reads `a:b` as "item b under item a").
- Names are cut to **100 characters**.

## 3. Edits sent to QuickBooks

When you save a linked record in ERPNext, these changes are sent:

| Record | Sent to QuickBooks |
|---|---|
| Customer | Customer Name, email, mobile number, primary billing address, Disabled (inactive in QuickBooks) |
| Supplier | Supplier Name, email, mobile number, primary address, Disabled |
| Item | Item Name / description, Disabled |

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

## 4. From QuickBooks

- Pulled documents create the customer, vendor or item they need, or link a same-named one.
- **Sync Customers**, **Sync Suppliers** and **Sync Items** (menu **Sync**) import all QuickBooks records of that type.
- QuickBooks *Category* items are skipped.

:::note
**Coming next:** renaming the ERPNext document itself (**Rename**), shipping addresses, contacts, payment terms and item prices both ways, and pulling master edits made in QuickBooks automatically. See [Limitations and roadmap](limitations-and-roadmap.md).
:::

## Related topics

- [Sales Invoice and credit notes](sales-invoice-and-credit-notes.md)
- [Purchase Invoice and debit notes](purchase-invoice-and-debit-notes.md)
- [Troubleshooting](troubleshooting.md)
- [Settings reference](settings-reference.md)
