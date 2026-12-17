<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: classes and locations (0.5.0)

Site `site1.local`, company **US Test Co** (USD), QuickBooks US sandbox connected. Run these tests only after 0.5.0 is deployed (**Help > About**).

Before the tests, the sandbox has **class tracking off** and **location tracking off**, and no classes or locations. Test 10 puts it back like that.

Values used:

| Record | Where | Made by |
|---|---|---|
| Cost Center `West - UTC` (leaf, under *US Test Co - UTC*) | ERPNext | you, before test 1 |
| Class **East** | QuickBooks | you, in test 5 |
| QuickBooks Location `Boston` | ERPNext | you, in test 4 |
| Location **Seattle** | QuickBooks | you, in test 5 |

## 1. Setting off: nothing changes

1. Check **Quickbooks Setting > Classes and Locations**: both boxes are off.
2. Create cost center `West` under *US Test Co - UTC* (not a group).
3. New **Sales Invoice**: customer `Test cus 1`, item `Design`, qty 1, rate **100**, row **Cost Center** `West - UTC`. **Save**, **Submit**, **QuickBooks > Push to QuickBooks** (if auto push is off).
   **Expected:** Synced. In QuickBooks the invoice has **no class** (the column is not even shown). No class **West** exists in QuickBooks.

## 2. Can't turn it on while QuickBooks doesn't track

1. Tick **Sync Classes (Cost Centers)**. **Save**.
   **Expected:** message "Class tracking is off in QuickBooks. Turn it on first: QuickBooks > Settings > Account and settings > Advanced > Categories > Track classes. Then save again." The box is not saved.
2. Untick it. Tick **Sync Locations**. **Save**.
   **Expected:** "Location tracking is off in QuickBooks. …". Untick it.

## 3. Turn it on

1. In QuickBooks: **Settings > Account and settings > Advanced > Categories**: **Track classes** on, **Assign classes: One to each row in transaction**. **Track locations** on. **Save**, **Done**.
2. In ERPNext: tick **Sync Classes (Cost Centers)** and **Sync Locations**. **Save**.
   **Expected:** saved. **Accounting Dimension** list has **QuickBooks Location**. After about a minute (background job), a new Sales Invoice form shows a **QuickBooks Location** field (section *Accounting Dimensions*) and a column in the items.

## 4. ERPNext → QuickBooks: class and location are created there

1. Create **QuickBooks Location** `Boston`.
2. New **Sales Invoice**: customer `Test cus 1`, **QuickBooks Location** `Boston`, item `Design`, qty 1, rate **120**, row **Cost Center** `West - UTC`. Submit and push.
   **Expected:**

   | Where | Expected |
   |---|---|
   | QuickBooks | New class **West** and new location **Boston**. The invoice: location **Boston**, line class **West**, $120. |
   | ERPNext | `Boston` has a **QuickBooks ID**. **QuickBooks Entity Map**: one row *Class* → `West - UTC`, one row *Department* → `Boston`, both *Created In* ERPNext. |

3. New **Purchase Invoice**: supplier `Test Supp 1`, **QuickBooks Location** `Boston`, item `Design`, qty 1, rate **40**, row **Cost Center** `West - UTC`. Submit and push.
   **Expected:** QuickBooks bill: location **Boston**, line class **West**. No second class **West**.
4. New **Journal Entry**: `Advertising - UTC` debit **25**, cost center `West - UTC`, QuickBooks Location `Boston`; `Checking - UTC` credit **25**. Submit and push.
   **Expected:** QuickBooks journal: Advertising line with class **West** and location **Boston**; Checking line without a class.

## 5. QuickBooks → ERPNext: cost center and location are created here

1. In QuickBooks: create class **East** and location **Seattle**. New invoice: customer `Test cus 1`, location **Seattle**, item `Design` $50, class **East**. **Save**.
2. In ERPNext: **Pull from QuickBooks**.
   **Expected:** a new Sales Invoice, $50. Row cost center **`East - UTC`** (new, under *US Test Co - UTC*). **QuickBooks Location** `Seattle` (new, with its QuickBooks ID). Entity Map rows *Class* → `East - UTC` and *Department* → `Seattle`, *Created In* QuickBooks.
3. **General Ledger** for this invoice: the income row is on cost center `East - UTC` and has QuickBooks Location `Seattle`.

## 6. The company's default cost center has no class

1. New **Sales Invoice** like test 4 step 2, but row cost center `Main - UTC` and no QuickBooks Location. Submit and push.
   **Expected:** QuickBooks invoice line has **no class**. No class **Main** is created.

## 7. Class changed in QuickBooks

1. In QuickBooks, open the invoice of test 5. Change the line class from **East** to **West**. **Save**.
2. In ERPNext: **Pull from QuickBooks**.
   **Expected:** the Sales Invoice of test 5 is **cancelled** and an amendment (`…-1`) is submitted with row cost center `West - UTC`. Its comment: "Amended from … edited in QuickBooks (class)".

## 8. One class per transaction

1. In QuickBooks: **Assign classes: One to entire transaction**. **Save**.
2. Wait 10 minutes (the connector reads the QuickBooks preferences again after 10 minutes), or restart the bench.
3. New **Sales Invoice** like test 4 step 2 (cost center `West - UTC`). Submit and push.
   **Expected:** the QuickBooks invoice has class **West** at the top of the form, not on the line.

## 9. Tracking turned off later

1. In QuickBooks: **Track classes** off, **Track locations** off. **Save**. Wait 10 minutes.
2. New **Sales Invoice** like test 4 step 2. Submit and push.
   **Expected:** Synced, no error. The QuickBooks invoice has no class and no location.

## 10. Put everything back

1. In ERPNext: untick **Sync Classes (Cost Centers)** and **Sync Locations**. **Save**.
2. In QuickBooks: make sure **Track classes** and **Track locations** are off (test 9).
3. Leave the test documents, cost centers and locations: cancelling them would change the balance check. Reconcile: `bench --site site1.local execute quickbooks_connector.reconcile.run`.
   **Expected:** only the known Travis Waldron difference.

The **QuickBooks Location** accounting dimension stays. You can disable it in **Accounting Dimension** if you don't use locations.

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
| 5 | | |
| 6 | | |
| 7 | | |
| 8 | | |
| 9 | | |
| 10 | | |
