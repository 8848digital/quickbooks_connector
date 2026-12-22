<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: Purchase Order → QuickBooks purchase order (0.9.0)

Site `site1.local`, company **US Test Co** (USD), QuickBooks sandbox connected. Run these tests only after 0.9.0 is deployed (**Help > About**) and `bench migrate` has run.

Before you start:
- QuickBooks: **Settings > Account and settings > Expenses > Purchase orders** is on (the sandbox is QuickBooks Advanced).
- Quickbooks Setting: **Auto Push Purchase Order on Submit** is **off** for test 1 (the button is tested) and **on** for test 2.
- Supplier `Tim Philip Masonry` and items `Pump` and `Fountain` exist in both systems.

Each test uses a run code, for example `PO1`, in **Terms**, so the records are easy to find.

## 1. Main example: order → part bill → full bill → closed in QuickBooks

1. New **Purchase Order**: supplier `Tim Philip Masonry`, **Required By** a week from today, items `Pump` qty **10** rate **10** and `Fountain` qty **1** rate **125** (total **$225**). **Terms**: `PO1: deliver to the back gate`. **Save**, **Submit**.
2. **QuickBooks > Push to QuickBooks**.

| Where | Expected |
|---|---|
| Purchase Order | Header **QuickBooks: Synced (Open)**. Section QuickBooks: **QuickBooks PO ID** (for example 1300), **QuickBooks PO Status** *Open* |
| QBO > Expenses > Vendors > Tim Philip Masonry | **Purchase Order** 1300, $225, status **Open**, P.O. no. = the Purchase Order name, due date = Required By, memo `PO1: deliver to the back gate`, 2 lines |
| QBO purchase order, private note | `ERPNext PUR-ORD-…` |

3. On the Purchase Order: **Create > Purchase Invoice**. Keep only `Pump`, qty **4** ($40). **Submit**, push it (or wait for the auto push).
4. Wait 1 minute, reload the Purchase Order.

| Where | Expected |
|---|---|
| Purchase Order | **% Billed** 18%, status *To Receive and Bill*, **QuickBooks PO Status** *Open* |
| QBO | A **Bill** of $40 for the vendor. Purchase order 1300 is still **Open**; its private note says `… Billed in ERPNext by ACC-PINV-… (QuickBooks Bill …).` |

5. **Create > Purchase Invoice** again from the Purchase Order: the rest (`Pump` 6, `Fountain` 1, $185). **Submit**, push.
6. Wait 1 minute, reload.

| Where | Expected |
|---|---|
| Purchase Order | **% Billed** 100%, **QuickBooks PO Status** *Closed*, header **QuickBooks: Synced (Closed)** |
| QBO | A second **Bill**, $185. Purchase order 1300 is **Closed**; the note lists both invoices and their bill numbers |

Note: QuickBooks doesn't show the bills under **Linked transactions** of the purchase order (the API doesn't allow that link).

## 2. Auto push, close and re-open

1. Tick **Auto Push Purchase Order on Submit**. New Purchase Order, `Pump` 2 × 10, Terms `PO2`. **Submit**.
   **Expected:** after a few seconds, **QuickBooks: Synced (Open)** and a QBO purchase order of $20.
2. **Status > Close**.
   **Expected:** within a minute, the QBO purchase order is **Closed**; the note ends with `Closed in ERPNext.`
3. **Status > Re-open**.
   **Expected:** the QBO purchase order is **Open** again.

## 3. Cancel and amend

ERPNext cancels a Purchase Order only after the Purchase Invoices made from it are cancelled. So on cancel the QuickBooks purchase order is normally **deleted**, and the amendment gets a **new** one.

| # | Do | Expected |
|---|---|---|
| 3a | Cancel the Purchase Order of test 2 (no bill) | The QBO purchase order is **deleted**; a comment and a Sync Log entry record it. Header **QuickBooks: Deleted** |
| 3b | **Amend** it, change the qty to 3, **Submit** | Sent at once (an amendment always goes): a **new** QBO purchase order of $30 |
| 3c | New Purchase Order `Pump` 5 × 10, Terms `PO3`, push. Make and push a Purchase Invoice of 2 pumps. Cancel the Purchase Invoice (its bill is deleted in QBO), then cancel the Purchase Order | After the invoice cancel, the QBO purchase order is **Open** again and the note shows no bill. After the order cancel it is **deleted** |

## 4. Edits in QuickBooks are overwritten

1. In QBO, open the purchase order of test 3b and change the memo to `edited in QBO`. Save.
2. In ERPNext, **QuickBooks > Update in QuickBooks**.
   **Expected:** the QBO memo is back to the ERPNext terms. Nothing was pulled into ERPNext.

## 5. Refused and skipped

| # | What | Expected |
|---|---|---|
| 5a | A Purchase Order of another company | Header **QuickBooks: Skipped**; nothing in QBO |
| 5b | A supplier not in QBO, with **Create missing masters in QuickBooks** off | *Error*; Sync Issue "Supplier … is not in QuickBooks … (missing mapping)" |
| 5c | (Only on a QuickBooks Essentials company, or with Purchase orders turned off) | *Error*; Sync Issue "… purchase orders need QuickBooks Online Plus or Advanced, with Purchase orders turned on …" |

## 6. Unchanged

1. A Payment Entry (Pay) to `Tim Philip Masonry` with the Purchase Order of test 1 in **Payment References** (an advance).
   **Expected:** as before: a QuickBooks bill payment / journal with an **unapplied** amount. Nothing changes on the purchase order.

Clean up: cancel the Purchase Invoices, then the Purchase Orders of tests 1–6. Close the Sync Issues of test 5 with **Ignore**. Untick **Auto Push Purchase Order on Submit**.

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| 1 | | |
| 2 | | |
| 3a | | |
| 3b | | |
| 3c | | |
| 4 | | |
| 5a | | |
| 5b | | |
| 6 | | |
