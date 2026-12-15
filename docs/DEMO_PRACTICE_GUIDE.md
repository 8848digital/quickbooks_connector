# QuickBooks Connector: demo and manual test guide

A step-by-step script to show, or test by hand, every feature of the two-way
ERPNext ↔ QuickBooks Online sync. Each step says where to click and what you
should see. Every flow here was run on the sandbox on 2 Dec 2026 with fresh
data and gave the results described.

- QuickBooks: sandbox company **"Sandbox Company US 6941"** (https://app.sandbox.qbo.intuit.com)
- ERPNext: site `development.localhost`, company **US Test Co**
- Time: about 30 minutes for the full script; parts A, B and C can be shown on their own.

---

## 0. Before you start (10 minutes, once)

| # | Where | Do | Check |
|---|---|---|---|
| 0.1 | Terminal | Make sure the bench is running (web, workers, scheduler). | The ERPNext site opens. |
| 0.2 | ERPNext → Quickbooks Setting | Press **Test Connection**. | "Connected" message. If not: **Refresh Tokens**, then test again. |
| 0.3 | Quickbooks Setting → section **Sync Options** | Tick **Auto Push Sales Invoice on Submit** and **Auto Push Purchase Invoice on Submit**. Save. | A submitted invoice or bill is sent to QuickBooks at once. |
| 0.4 | Quickbooks Setting → **QuickBooks → ERPNext Pull** | **Enable Auto Pull** = OFF. **Retry Failed Syncs Automatically** = ON. | Nothing arrives from QuickBooks until you press the button, so the audience sees each step. |
| 0.5 | Quickbooks Setting → **Sync → Pull from QuickBooks** | Press it once now. | It pulls every change since the last pull (may take a minute). Afterwards, each press shows only your new changes. **Press it again just before the demo.** |
| 0.6 | Sync → **Sync Dashboard** | Look at open issues. | Known: Invoice 42 ("no lines ERPNext can use"), an Intuit sample invoice. Explain it, or press **Ignore** so the dashboard starts clean. |
| 0.7 | Browser | Two tabs side by side: ERPNext and QuickBooks sandbox, both logged in. | |
| 0.8 | Pick a **run code** | `P1` for the first practice, `P2` for the second, `DEMO` for the demo. Replace `{X}` below with it. | QuickBooks needs unique customer and vendor names, so each run uses new names. |

### Names used in this script

| What | Name | Created in |
|---|---|---|
| Customer (push) | `Sunrise Landscaping {X}` | ERPNext (A1) |
| Item (push) | Item Code `HOSE-{X}`, Item Name `Garden Hose 50 ft` | ERPNext (A1) |
| Supplier (push) | `Greenleaf Nursery {X}` | ERPNext (A5) |
| Customer (pull, US tax) | `Lakeside Gardens {X}`, address 1 Broadway, Oakland, CA 94607 | QuickBooks (B1) |
| Customer (pull, EUR) | `Berlin Gartenbau {X}`, currency EUR, address Unter den Linden 1, 10117 Berlin, Germany | QuickBooks (B5) |
| Customer (pull, credit / payment) | `Hilltop Farms {X}` | QuickBooks (B6) |
| Vendors (pull) | `Shell Station {X}`, `Valley Supplies {X}` | QuickBooks (B8, B10) |

Why fresh customers: QuickBooks automatically applies credits and payments to the customer's **oldest** open invoice. With a new customer, the only open invoice is your demo invoice.

---

## A. ERPNext → QuickBooks (push)

| # | Do (ERPNext) | Expected in ERPNext | Expected in QuickBooks |
|---|---|---|---|
| A1 | New **Customer** `Sunrise Landscaping {X}` (no address). New **Item**: code `HOSE-{X}`, name `Garden Hose 50 ft`, untick *Maintain Stock*. New **Sales Invoice**: that customer, item `HOSE-{X}` qty 1 rate 100, *Sales Taxes and Charges Template* `8.25% - UTC`. Save → **Submit**. | Total **$108.25**. QuickBooks section of the invoice: Sync Status *Synced*, a QuickBooks ID. | **Sales → Customers**: `Sunrise Landscaping {X}` created. **Products**: `HOSE-{X}`, description *Garden Hose 50 ft*. Invoice no. = the ERPNext invoice number, total $108.25, tax $8.25. |
| A2 | **Cancel** that Sales Invoice. | Sync Status *Voided*. | Same invoice now **Voided**, total $0. |
| A3 | **Amend** it: qty 1 → 3. Save → Submit. | Invoice "-1", total **$324.75**, Synced. | The **same** QuickBooks invoice is updated to $324.75 (no new invoice). |
| A4 | New Sales Invoice for the same customer, `HOSE-{X}` qty 1 rate 100, **no tax**, Submit. Then on it: **Create → Return / Credit Note**, **untick "Update Outstanding for Self"**, keep the same amount (no tax), Submit. | Credit note −$100, Synced; the invoice's outstanding drops to $0; comment "Applied to … in QuickBooks too". | A **Credit Memo** of $100, **applied** to that invoice (balance $0). |
| A5 | New **Supplier** `Greenleaf Nursery {X}`. New **Purchase Invoice**: that supplier, item `HOSE-{X}` qty 2 rate 25, Supplier Invoice No `GL-{X}-1`. Submit. | Total $50, Synced. | **Expenses → Vendors**: `Greenleaf Nursery {X}` created. A **Bill** of $50 with the **item line** `HOSE-{X}` (not just an account). |
| A6 | First **Cancel** the Purchase Invoice from A5. Then open supplier `Greenleaf Nursery {X}`: change **Supplier Name** to `Greenleaf Nursery Ltd {X}`, Save. Then tick **Disabled**, Save. | Saved normally. | The bill is **deleted** (QuickBooks can't void bills; ERPNext leaves a comment first). Vendor renamed; after Disabled, the vendor is **inactive** (Vendors list → filter *Inactive*). |

Notes:
- **A4:** if "Update Outstanding for Self" stays ticked (the ERPNext default), ERPNext keeps the credit open on the credit note and asks you to reconcile it later; the connector then leaves the Credit Memo unapplied in QuickBooks too, so both systems still agree.
- **A6:** QuickBooks won't make a vendor inactive while it has an open bill, and ERPNext won't cancel a bill of a disabled supplier. Hence the order: cancel first, then disable. If you disable first, you get an orange message and a Sync Issue, and the vendor stays active. Untick Disabled, cancel the bill, tick Disabled again, and the issue closes by itself.

Optional: edit or disable an Item or a Customer in ERPNext. The change appears in QuickBooks. A customer with open invoices stays active in QuickBooks, the same rule as A6.

---

## B. QuickBooks → ERPNext (pull)

After each QuickBooks step, press **Quickbooks Setting → Sync → Pull from QuickBooks**. The result window lists *Created / Updated / Skipped / Failed*, with links to the ERPNext documents.

| # | Do (QuickBooks) | Expected in ERPNext after Pull |
|---|---|---|
| B1 | **Sales → Customers → New customer** `Lakeside Gardens {X}`, billing address 1 Broadway, Oakland, CA 94607. **+ New → Invoice**: that customer, product `Drip Irrigation Kit 1310`, qty 2, rate 120. Save and close. Note the total. | *Created*: Sales Invoice, **submitted**. Customer `Lakeside Gardens {X}` created with its Oakland address. One tax row per tax rate QuickBooks charged (state, county, district…). **Grand Total = the QuickBooks total.** |
| B2 | **+ New → Receive payment**: customer `Lakeside Gardens {X}`, amount 100, tick that invoice. Save and close. | *Created*: Payment Entry $100 allocated to the invoice. Invoice **Partly Paid**. |
| B3 | Open the same invoice in QuickBooks, change qty 2 → 3. Save and close. | *Updated*: the original invoice is **cancelled**, the amendment "-1" is submitted with the new total, and the payment "-1" now points at "-1". Outstanding = new total − 100. |
| B4 | Open the invoice → **More → Void** → Yes. | Invoice "-1" **cancelled** (Voided). The payment is re-created as an **unallocated advance** of $100. Nothing is sent back to QuickBooks. |
| B5 | **New customer** `Berlin Gartenbau {X}`, **Currency EUR**, address Unter den Linden 1, 10117 Berlin, Germany. **+ New → Invoice** for it: `Drip Irrigation Kit 1310` qty 2 rate 100 (= €200), **exchange rate 1.10**. Check there's no sales tax (if QuickBooks adds tax, untick *Tax* on the line). Save. Then **Receive payment** €120 at **exchange rate 1.12**. | Invoice **€200 = $220** (rate 1.10), on account **Debtors EUR - UTC** (created automatically). Payment Entry €120 at 1.12 = $134.40. Invoice outstanding **€80**. Exchange gain **$2.40** booked automatically (Journal Entry). |
| B6 | **New customer** `Hilltop Farms {X}` (no address). **+ New → Invoice**: qty 2 × 120. Then **+ New → Credit memo** for Hilltop: $50. QuickBooks applies the credit to the invoice automatically. | Sales Invoice, credit note (−$50), and a Credit Note journal entry linking them. The invoice outstanding drops by $50, **the same as the QuickBooks balance**. |
| B7 | **+ New → Receive payment** for Hilltop: $40 on the invoice. Pull. Then in **ERPNext** open that Payment Entry and **Cancel** it (no pull needed). | After pull: Payment Entry $40. After cancel: a green note "QuickBooks payment … voided" (or "… set to 0": QuickBooks won't void some payments entered in its own screen, and $0 frees the invoice the same way). The invoice balance goes back up by $40 in both systems. |
| B8 | **+ New → Expense**: payee **new vendor** `Shell Station {X}`, payment account **Visa**, category **Fuel**, $70. Save. | *Created*: a **paid** Purchase Invoice (mode Credit Card, paid from *Visa - UTC*). |
| B9 | **+ New → Check** (cheque): **no payee**, bank account **Checking**, category **Supplies**, $33.25. Then **+ New → Credit card credit**: payee `Shell Station {X}`, account Visa, category Fuel, $25. | Cheque → a **Journal Entry** (Supplies Dr / Checking Cr). Card refund → a paid **Purchase Invoice return** −$25 (card account credited back). |
| B10 | **+ New → Bill**: new vendor `Valley Supplies {X}`, category any expense, $200. Pull. **+ New → Pay bills**: $80 on it. Pull. Open the bill, change $200 → $260. Pull. | Purchase Invoice $200 → Payment Entry $80 → after the edit: Purchase Invoice "-1" $260, payment moved to it, outstanding $180. |

Optional:
- Edit only the memo / message on an invoice. ERPNext updates the remarks without amending.
- **Delete** an expense in QuickBooks. On the next pull its ERPNext document is cancelled.

---

## C. Reliability

| # | Do | Expected |
|---|---|---|
| C1 | Quickbooks Setting → **Sync → Sync Dashboard**. | Connection and token status, last pull, open issues by type, **Sync now** and **Retry all failed** buttons. |
| C2 | In ERPNext, new **Customer** named exactly like a QuickBooks vendor, e.g. `Shell Station {X}` (from B8). Sales Invoice for it, Submit. | Push fails: QuickBooks doesn't allow a customer and a vendor with the same name. A **Sync Issue** appears on the dashboard: "Duplicate Name Exists". |
| C3 | Change that customer's **Customer Name** to `Shell Station Customer {X}`, Save. Open the Sync Issue → **Retry**. | Issue **Resolved**; the invoice is in QuickBooks. (Without Retry, it's retried automatically after 1, 5, 30 minutes…) |
| C4 | Terminal: `bench --site development.localhost execute quickbooks_connector.reconcile.run` (takes about 30 s; run it just before the demo and keep the output on screen). | One ✓ line per customer and vendor per currency, and the summary **"0 mismatch"**. Nothing is changed by this command. |

---

## If something goes wrong

| Symptom | Do |
|---|---|
| Nothing new after **Pull from QuickBooks** | Wait 10 s and press it again (QuickBooks sometimes saves a second late). Check you saved in QuickBooks. |
| "Another pull is already running" | Wait a minute and press again. |
| Invoice submitted in ERPNext but not in QuickBooks | Check 0.3 (Auto Push on). Or use the invoice's **QuickBooks → Push to QuickBooks** button. Any error is on the Sync Dashboard. |
| A row shows *Failed* in the pull window | Open the **Sync Dashboard**: the issue gives the reason; fix it and press **Retry**. |
| "Duplicate Name Exists" | A customer and a vendor can't share a name in QuickBooks: rename and Retry. |
| "Not connected" / token errors | Quickbooks Setting → **Refresh Tokens**, then **Test Connection**. |
| Orange message "can't make vendor … inactive while it has an open balance" | Untick **Disabled**, Save; cancel or pay its open bills; tick **Disabled**, Save again. The Sync Issue closes by itself. |
| Credit note unapplied in QuickBooks; ERPNext says reconcile later | "Update Outstanding for Self" was left ticked. Make the credit note with it unticked (A4). |
| Quantity like 3.5 refused | Only stock items with stock movements need whole numbers; use a whole quantity. |

## Things to say, and not to show

- **Payments go both ways.** A submitted Payment Entry made in ERPNext is sent to QuickBooks as a Payment (customer) or Bill Payment (supplier), applied to the same invoices or bills. Cancelling it voids the Payment or deletes the Bill Payment there. Payments pulled from QuickBooks are never sent back; cancelling one voids it in QuickBooks (B7). Details: Wiki page "Payment Entry".
- QuickBooks can't void bills, vendor credits or credit memos; cancelling them in ERPNext **deletes** them in QuickBooks after recording a comment.
- Whatever is pulled is never pushed back, so there are no loops or duplicates.
- Every failure becomes a Sync Issue with a plain reason and is retried automatically.

## Suggested 30-minute demo order

1. (2 min) QuickBooks Integration workspace, Quickbooks Setting, Sync Dashboard.
2. (8 min) A1 → A3, A5: a new customer and item appear in QuickBooks; cancel and amend.
3. (12 min) B1 → B5: a QuickBooks invoice with California tax, payment, editing a paid invoice, void, EUR with an exchange gain.
4. (4 min) B6, B8, B9: credit memo, expenses, card refund.
5. (4 min) C2 → C4: a failure, Retry, then the balance check at 0 differences.
