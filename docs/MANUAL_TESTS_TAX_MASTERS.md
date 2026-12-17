<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: tax masters from QuickBooks (0.6.0)

Site `site1.local`, company **US Test Co** (USD), QuickBooks US sandbox connected, Automated Sales Tax (AST) **on**. Run these tests only after 0.6.0 is deployed (**Help > About**).

The pull is one way: QuickBooks → ERPNext. It creates and updates tax accounts and tax templates. It never deletes one.

What the sandbox has before the tests:

| QuickBooks | Records |
|---|---|
| Tax agencies | Alabama, Alabaster · Arizona Dept. of Revenue · California Department of Tax and Fee Administration · No Tax Agency |
| Tax rates | 9 rates with a value (California State 6.25%, Tucson City 2%, …) and 2 zero rates (NO TAX SALES, NO TAX PURCHASE) |
| Tax codes | California · CA-Contra Costa-Alameda-Oakland · CA-Contra Costa-Contra Costa-San Pablo · Tucson · Out of scope · TAX · NON · CustomSalesTax |

ERPNext already has a tax account for each of the 9 rates, made by the invoice pull (for example `California State - UTC`, `AZ - Tucson City - UTC`).

## 1. First sync: accounts are linked, templates are made

1. Open **Quickbooks Setting**. Click **Sync > Sync Tax Masters**, then **Yes**.
   **Expected:** the alert "Tax masters sync started". After a few seconds, a dialog **Tax Masters Sync**:

   | Line | Count |
   |---|---|
   | Tax accounts created | 0 |
   | Tax accounts linked | 9 |
   | Tax accounts updated | 0 |
   | Templates created | 4 |
   | Templates updated | 0 |
   | Skipped | 6 |

2. Open **Sales Taxes and Charges Template** and filter **Title** like `QBO -`.
   **Expected:** 4 templates:

   | Template | Rows (account, rate) |
   |---|---|
   | `QBO - California - UTC` | California - UTC, 8% |
   | `QBO - CA-Contra Costa-Alameda-Oakland - UTC` | California State - UTC 6.25%; California, Contra Costa County - UTC 1%; California, Alameda County District - UTC 3%; California, Oakland City District - UTC 0.5% |
   | `QBO - CA-Contra Costa-Contra Costa-San Pablo - UTC` | California State - UTC 6.25%; California, Contra Costa County - UTC 1%; California, Contra Costa County District - UTC 1.5%; California, San Pablo City District - UTC 0.75% |
   | `QBO - Tucson - UTC` | AZ State tax - UTC 7.1%; AZ - Tucson City - UTC 2% |

   Each row is *On Net Total*. Its description is the rate and its agency, for example "California State (California Department of Tax and Fee Administration)".
3. Open the **Chart of Accounts** under *Duties and Taxes*.
   **Expected:** no new account. In particular there is no second `Tucson City - UTC` next to `AZ - Tucson City - UTC`.
4. Open **QuickBooks Entity Map** and filter **QBO Entity** = `TaxRate`.
   **Expected:** 9 rows, for example QBO Id `2` → `AZ - Tucson City - UTC`, QBO Id `3` → `California - UTC` (not `TX - California - UTC`).
5. Skipped (in **Quickbooks Sync Log**, action "QuickBooks Tax Masters Pull"): NO TAX SALES and NO TAX PURCHASE (zero rates), and the codes TAX, NON, CustomSalesTax and Out of scope (no rate with an account).

## 2. Second sync changes nothing

1. Click **Sync > Sync Tax Masters** again.
   **Expected:** every count is 0 except **Skipped 6**. No template has a new **Last Updated** time.

## 3. A new custom rate in QuickBooks

1. In QuickBooks: **Taxes > Sales tax settings > Custom rates > Add rate**. Single rate, name `QBT Custom Rate`, agency **Arizona Dept. of Revenue**, rate **1.5%**. **Save**.
2. In ERPNext: **Sync > Sync Tax Masters**.
   **Expected:** **Tax accounts created 1**, **Templates created 1**.
   - New account `QBT Custom Rate - UTC` under *Duties and Taxes - UTC*, type *Tax*, rate 1.5.
   - New template `QBO - QBT Custom Rate - UTC`, one row: `QBT Custom Rate - UTC`, 1.5%.

## 4. A pulled invoice uses the same account

1. In QuickBooks, create an invoice for **Test cus 1**, item **Design**, $100. Change the bill-to state to **NV**. In the tax box pick **QBT Custom Rate (1.5%)**. **Save**.
2. In ERPNext: **Sync > Pull from QuickBooks**.
   **Expected:** a new Sales Invoice, total $101.50, one tax row of $1.50 on `QBT Custom Rate - UTC`. No account `NV - QBT Custom Rate - UTC` is created.
3. Delete the invoice in QuickBooks and pull again (the Sales Invoice is cancelled).

## 5. A rate made inactive

1. In QuickBooks, make `QBT Custom Rate` inactive (**Custom rates > Edit > Inactive**).
2. In ERPNext: **Sync > Sync Tax Masters**.
   **Expected:** **Templates updated 1**: `QBO - QBT Custom Rate - UTC` is **Disabled**. The template and the account are not deleted.

   If QuickBooks no longer lists an inactive rate, the template keeps its row and stays enabled. Note which one you see.

## 6. With the scheduled pull

1. Tick **Enable Auto Pull** (if it is off) and wait for the next pull (5 minutes).
   **Expected:** the tax masters are pulled with the first pull, then at most once an hour. A run that changes nothing writes no Sync Log.

## Automated Sales Tax off

The sandbox has AST on, and it can't be turned off. The pull reads the same three lists with AST on or off, and the unit tests run it both ways. On an AST-off company, expect a template for each user-defined tax code, and no TAX / NON / CustomSalesTax rows in the skipped list (QuickBooks lists those codes only with AST).

## Clean up

Leave the linked accounts and the 4 templates: they match QuickBooks. Make `QBT Custom Rate` inactive in QuickBooks if it is not already.

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
| 5 | | |
| 6 | | |
