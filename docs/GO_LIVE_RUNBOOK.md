<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Go-live runbook: QuickBooks Online ↔ ERPNext

How to take the QuickBooks connector from the sandbox to the client's real QuickBooks company: what to prepare, how to map the chart of accounts, which value each setting gets, how to run and check the first import, the cut-over day, and the daily checks after go-live.

Written for the implementation team (consultant and developer) and the client's accountant. Connector version 0.6.0 or later.

**Roles used below**

| Role | Who | Does |
|---|---|---|
| **Consultant** | 8848 Digital | Settings, mapping, import, reconcile, sign-off sheet |
| **Developer** | 8848 Digital | Site, backups, deploy, bench commands, rollback |
| **Accountant** | Client | QuickBooks access and settings, account decisions, checks the numbers, signs off |

---

## 1. Prerequisites

Tick each line before you plan the cut-over day.

### 1.1 Intuit production app and keys

| # | Item | Who | Done |
|---|---|---|---|
| 1 | Intuit Developer account owned by the client (not a personal account of a team member). | Accountant | ☐ |
| 2 | App for **QuickBooks Online Accounting**, **Production** keys issued. Intuit asks for the app's privacy policy URL, terms URL, host domain and a short questionnaire before it issues production keys: allow a few days. | Accountant + Developer | ☐ |
| 3 | **Redirect URI** in the Intuit app: `https://<production site>/api/method/quickbooks_connector.api.oauth_callback` (https, no trailing slash). | Developer | ☐ |
| 4 | Client ID and Client Secret handed over in the client's password manager. Never in email, chat or this repository. | Accountant | ☐ |

### 1.2 Client QuickBooks access

| # | Item | Who | Done |
|---|---|---|---|
| 1 | A QuickBooks user with the **Company admin** role for the person who clicks **Connect to QuickBooks** (Intuit only lets an admin authorise an app). | Accountant | ☐ |
| 2 | Read access to QuickBooks for the consultant, to compare reports. | Accountant | ☐ |
| 3 | QuickBooks settings checked (Settings > Account and settings > Advanced): **Automatically apply credits** off, **Automatically apply bill payments** off, **Custom transaction numbers** on. **Multicurrency** only if the client needs it (it can't be turned off). | Accountant | ☐ |
| 4 | Class and location tracking decided (see 2.5). | Accountant | ☐ |
| 5 | Closing date in QuickBooks noted (Advanced > Accounting > Close the books). Documents before it can't be changed by the connector. | Accountant | ☐ |

### 1.3 ERPNext company setup

| # | Item | Who | Done |
|---|---|---|---|
| 1 | Production site on the release that passed the sandbox tests (**Help > About**: quickbooks_connector version). | Developer | ☐ |
| 2 | Company created: name, abbreviation, **default currency = QuickBooks home currency**, country, fiscal year that matches QuickBooks' first month of the fiscal year. | Consultant | ☐ |
| 3 | Chart of accounts: the standard chart, or the client's chart imported. Group accounts exist for each QuickBooks account type (see 2.2). | Consultant | ☐ |
| 4 | Company defaults: receivable, payable, default income, default expense, round off, default cost center, exchange gain / loss account (multicurrency). | Consultant | ☐ |
| 5 | Currencies the client uses enabled; the pull adds the QuickBooks company's currencies too. | Consultant | ☐ |
| 6 | Scheduler on (`bench --site <site> scheduler status`) and workers running (`supervisorctl status`). | Developer | ☐ |
| 7 | Separate tax accounts: sales tax payable (liability) only in sales templates, purchase tax (expense) only in purchase templates; never one account for both (see 2.4). | Consultant | ☐ |
| 8 | Daily backups on; off-site copy checked. | Developer | ☐ |

---

## 2. Chart-of-accounts mapping

The accountant decides each line; the consultant enters it. Keep the filled tables with the sign-off sheet.

### 2.1 Import the QuickBooks accounts

**Quickbooks Setting > Sync > Sync Accounts** creates the QuickBooks accounts in the ERPNext chart, under the groups of 2.2. Run it after 2.2 is filled. Accounts with the same name are linked, not duplicated.

### 2.2 Parent group per QuickBooks account type

**Quickbooks Setting > Accounts Created by the Pull > Parent Group per QuickBooks Account Type**

One row per QuickBooks account type the client uses. Accounts the pull meets later are created under these groups too.

| QuickBooks Account Type | ERPNext Parent Group (example) |
|---|---|
| Bank | Bank Accounts - ABBR |
| Credit Card | Current Liabilities - ABBR (credit cards are liabilities) |
| Accounts Receivable | Accounts Receivable - ABBR |
| Accounts Payable | Accounts Payable - ABBR |
| Other Current Asset | Current Assets - ABBR |
| Fixed Asset | Fixed Assets - ABBR |
| Other Asset | Fixed Assets - ABBR |
| Other Current Liability | Current Liabilities - ABBR |
| Long Term Liability | Loans (Liabilities) - ABBR |
| Equity | Capital Stock - ABBR |
| Income | Direct Income - ABBR |
| Other Income | Indirect Income - ABBR |
| Cost of Goods Sold | Stock Expenses - ABBR |
| Expense | Indirect Expenses - ABBR |
| Other Expense | Indirect Expenses - ABBR |

Also set in *QuickBooks → ERPNext Pull*: **Parent Group for Pulled Tax Accounts** (for example *Duties and Taxes - ABBR*) and **Parent Group for Pulled Expense Accounts** (for example *Indirect Expenses - ABBR*).

### 2.3 Account Links: money accounts

**Quickbooks Setting > Payments and Journal Entries → QuickBooks > Account Links**

Payments and journals from ERPNext post to the QuickBooks account linked here. An ERPNext account with the same name as a QuickBooks account is linked automatically the first time it is used; add a row for every money account whose names differ, so nothing depends on a name match.

| ERPNext account | QuickBooks account | QuickBooks type | Rule |
|---|---|---|---|
| Each bank account (`Checking - ABBR`) | Its bank account | Bank | One to one. |
| Each credit card (`Visa - ABBR`) | Its credit card account | Credit Card | One to one. Customer payments into a card account are refused by QuickBooks. |
| **Petty Cash** (`Petty Cash - ABBR`, `Cash - ABBR` if it is real cash in a box) | A QuickBooks **Bank**-type account, detail type *Cash on hand* (create it in QuickBooks if missing) | Bank | Never Undeposited Funds: QuickBooks can't pay bills or expenses from Undeposited Funds. |
| The account ERPNext receives customer money into before banking | **Undeposited Funds** | Other Current Asset | **Receipts only**: customer payments and sales receipts. Bank the money with a deposit (pulled as a Journal Entry). |
| Each foreign-currency bank (`EUR Petty Cash - ABBR`) | The QuickBooks account in the same currency | Bank | Currency must match. A payment may mix only the home currency and the party's currency. |

Check: `bench --site <site> execute quickbooks_connector.reports.reconcile.run` lists each linked money account in its *Accounts* block. Every money account the client uses must appear there.

### 2.4 Income, expense and tax accounts

| Setting | Value |
|---|---|
| Income Account for Pulled Invoices | The client's main sales account (for example *Sales - ABBR*). Blank: the company's default income account. This field and **Default income account for imported items** at the top of the form are one value. |
| Income Account ID for New Items / Expense Account ID for New Items | QuickBooks account IDs for items created from ERPNext. Blank: *Sales of Product Income* / the account bills use. |
| Tax accounts | **Sync > Sync Tax Masters** (US) creates one tax account per QuickBooks tax rate and a `QBO - <tax code>` template per tax code, reusing accounts that already exist. Run it once before the import. |

**Expense accounts on purchases.** Set these in ERPNext before go-live, so every Purchase Invoice and Purchase Order row gets the right **Expense Account**:

- **Company > Default Expense Account**: ERPNext sets it to *Cost of Goods Sold* on a new company. Change it to the client's usual purchase expense account.
- **Item > Item Defaults** (or **Item Group > Item Defaults**): a row for this company with the item's **Default Expense Account** (and **Default Income Account**), for every item bought or sold.
- In QuickBooks, give each item the same expense account. A bill line on another account than the item's is sent as an account line (#75). An invoice line always uses the item's income account: the connector keeps it equal to the ERPNext one, set by the side that made the item (#91). An item made in ERPNext needs an income account linked to QuickBooks (2.3/2.4); an item made in QuickBooks gets its QuickBooks income account in ERPNext (created when missing).

**Sales tax and purchase tax: two separate accounts.** Never use one ERPNext account for both (for example one *ST 6% - ABBR* on sales and purchase templates). One ERPNext account has one QuickBooks account, but QuickBooks books the two sides to different accounts, so the Trial Balance Check shows a difference that no Account Link can fix.

| | Sales tax payable | Purchase tax |
|---|---|---|
| What it is | Tax collected from customers, owed to the tax agency | Tax paid to suppliers. In the US it is normally a **cost**, not a liability: a business does not reclaim it from the state (unlike UK VAT). |
| ERPNext account | A liability, account type *Tax*, under *Duties and Taxes* (for example *CA Sales Tax Payable - ABBR*). Used only in **Sales** Taxes and Charges templates. | An **expense** account (for example *Purchase Tax - ABBR* under *Indirect Expenses*), used only in **Purchase** Taxes and Charges templates. Or include the tax in the item cost (tax row category *Valuation and Total*); test one bill on the staging copy first. |
| QuickBooks account | The tax agency's liability account (for example *Board of Equalization Payable*). Add the Account Link in Quickbooks Setting > Account Links. Several ERPNext tax accounts can link to the same agency account. | The QuickBooks account linked to the ERPNext account (Account Links, else the same name, else a new account). Each tax row of a bill is a "Sales tax" line on that account (#87). |

Check: in the Trial Balance Check, each sales tax account and each purchase tax account matches on its own.

### 2.5 Classes and locations: decide before the import

| Decision | Then |
|---|---|
| Client doesn't use QuickBooks classes or locations | Leave **Sync Classes** and **Sync Locations** off. Every document uses the company's default cost center. |
| Client uses classes (and / or locations) | Turn tracking on in QuickBooks, then tick the setting(s) **before** the first import, so imported documents get their cost centers and locations. Turned on later, only new documents get them. |

### 2.6 Stock and inventory: decided

**Decision (18 Dec 2026): ERPNext owns stock.**

| What | How it works |
|---|---|
| Items made in ERPNext | Go to QuickBooks as **Non-Inventory** (stock items) or **Service** items. QuickBooks keeps no quantities for them. |
| Stock movements | Delivery Notes, Purchase Receipts, Stock Entries and Stock Reconciliations stay in ERPNext. They are not sent. |
| Cost of goods sold and inventory value | **Not synced.** ERPNext books them; QuickBooks shows the sale and the purchase only. The weekly Trial Balance check (6.1) shows this as a known difference on the stock and cost-of-goods-sold accounts. |
| Pulled invoices and bills | Never move stock in ERPNext (*Update Stock* is off). |

**At go-live, check the client's QuickBooks for Inventory items** (*Sales > Products and services*, type *Inventory*). For each, the accountant decides with the consultant:

| Choice | Then |
|---|---|
| Keep it as a QuickBooks Inventory item | QuickBooks keeps its own quantity and cost of goods sold for it; ERPNext doesn't. Note it as a known difference. |
| Change it to Non-Inventory in QuickBooks | Recommended when ERPNext is the stock system. QuickBooks asks how to handle the current quantity: the accountant books it. |
| Stop using it | Make it inactive in QuickBooks; use the ERPNext item. |

Record the decision on the sign-off sheet.

---

## 3. Settings checklist

Every field of **Quickbooks Setting** with its go-live value. "Keep" means: leave the default. Fill the **Value set** column on the day.

### 3.1 Connection

| Field | Go-live value | Value set |
|---|---|---|
| Client ID / Client Secret | Production keys from 1.1 | ☐ |
| Redirect URI | Same as in the Intuit app | ☐ |
| Environment | **Production** | ☐ |
| Authorization Endpoint / Token Endpoint | Keep (Intuit's addresses) | ☐ |
| API Endpoint (Sandbox) / (Production) | Keep (read-only) | – |
| Access Token / Refresh Token / Token Expiry / Realm ID / Is Connected / QuickBooks Company Name / Last Sync / Connection Status Log | Filled by **Connect to QuickBooks** (read-only). Check that QuickBooks Company Name is the client's company. | ☐ |
| Company | The ERPNext company from 1.3 | ☐ |
| Default income account for imported items | See 2.4 (same value as Income Account for Pulled Invoices) | ☐ |
| Default Country | The company's country | ☐ |
| Default Warehouse | Not used; leave blank | – |
| Default QB Tax Code ID | UK only: the "No VAT" code (12 on most UK companies). US: keep | ☐ |

### 3.2 Region & Sales Tax

| Field | Go-live value | Value set |
|---|---|---|
| QuickBooks Region | **US** or **UK**, as the QuickBooks company. **Test Connection** warns when it doesn't match. | ☐ |
| Uses Automated Sales Tax (AST) | Read-only; filled by **Test Connection** | ☐ |
| US Sales Tax Code ID | US with AST off: pick with **Fetch US Tax Codes**. AST on: blank | ☐ |

### 3.3 Two-way Master Data

| Field | Go-live value | Value set |
|---|---|---|
| Create Missing Masters in QuickBooks on Push | **On** (keep) | ☐ |
| Push New Masters in Sync All | **Off** (keep): masters are pushed one by one with their first document | ☐ |
| Rename ERPNext documents from QuickBooks | **Off** (keep), unless the client wants item codes renamed with QuickBooks | ☐ |
| Income Account ID for New Items / Expense Account ID for New Items | See 2.4 | ☐ |

### 3.4 Classes and Locations

| Field | Go-live value | Value set |
|---|---|---|
| Sync Classes (Cost Centers) | Decision of 2.5 (off by default) | ☐ |
| Sync Locations | Decision of 2.5 (off by default) | ☐ |

### 3.5 QuickBooks → ERPNext Pull

| Field | Go-live value | Value set |
|---|---|---|
| Enable Auto Pull (every 5 minutes) | **Off** until the import is reconciled (4.4), then **On** | ☐ |
| Last Pull At | Read-only. Empty before the import | – |
| Sync Start Date | First day of the history to bring in (4.1) | ☐ |
| Retry Failed Syncs Automatically | **On** (keep) | ☐ |
| When a document made in ERPNext is deleted or voided in QuickBooks | **Keep and flag** (keep) | ☐ |
| Income Account for Pulled Invoices | See 2.4 | ☐ |
| Parent Group for Pulled Tax Accounts / Expense Accounts | See 2.2 | ☐ |

### 3.6 Accounts Created by the Pull

| Field | Go-live value | Value set |
|---|---|---|
| Parent Group per QuickBooks Account Type | Table of 2.2 | ☐ |

### 3.7 Sync Options

| Field | Go-live value | Value set |
|---|---|---|
| Sync Accounts in Sync All | On (keep) | ☐ |
| Sync Customers / Items / Suppliers in Sync All | Off (keep); the pull brings changes every 5 minutes | ☐ |
| Sync Payments in Sync All / Sync Bill Payments in Sync All | On (keep) | ☐ |
| Enable Daily Auto Sync | **Off**: the 5-minute pull replaces it | ☐ |
| Auto Push Sales Invoice on Submit | **Off** during cut-over; **On** at go-live (5.2 step 9) | ☐ |
| Auto Push Purchase Invoice on Submit | Same as above | ☐ |

### 3.8 Payments and Journal Entries → QuickBooks

| Field | Go-live value | Value set |
|---|---|---|
| Auto Push Payment Entry on Submit | **Off** during cut-over; **On** at go-live | ☐ |
| Auto Push Journal Entry on Submit | **Off** during cut-over; **On** at go-live if the client posts journals in ERPNext | ☐ |
| Account Links | Table of 2.3 | ☐ |

---

## 4. First import

### 4.1 Choose the Sync Start Date

- Usually the first day of the current fiscal year, or of the month after the last closed period.
- Open documents older than this date (an invoice from last year still unpaid) are **not** imported. Bring them in separately (4.3 step 6) or post an opening balance per party in ERPNext. Decide which with the accountant.
- QuickBooks reports deleted records for 30 days only: a document deleted earlier simply isn't there.

### 4.2 Dry run on a staging copy

Never run the first import on production first.

1. **Developer:** make a staging site from the production backup (empty company, settings filled as in section 3, **every Auto Push off**, **Enable Auto Pull off**).
2. **Consultant:** on staging, **Connect to QuickBooks** with the production keys. Only pull buttons are used on staging. On a site that never pushed, the import only reads QuickBooks: the pull writes to QuickBooks only to undo records an ERPNext push made earlier.
3. List what the import would bring, per entity, without changing anything:

   ```bash
   bench --site <staging> execute quickbooks_connector.pull.first_import.import_entities \
     --kwargs "{'entities': ['Invoice', 'CreditMemo', 'Bill', 'VendorCredit', 'Purchase', 'SalesReceipt', 'RefundReceipt', 'JournalEntry', 'Payment', 'BillPayment', 'Deposit', 'Transfer', 'CreditCardPayment'], 'since': '<Sync Start Date>'}"
   ```

   Compare the counts with QuickBooks reports (Transaction List by Date) for the same period.
4. Run the import on staging as in 4.3, then reconcile as in 4.4.
5. Fix the causes of every Sync Issue and every ✗ line (mapping, missing accounts, settings), write them down, and repeat on a fresh staging copy until the import is clean.
6. **Disconnect** staging (**QuickBooks > Disconnect QuickBooks**) before production is connected, so two sites never pull and push the same company.

### 4.3 Import

On production, in this order:

1. **Sync > Sync Accounts**.
2. **Sync > Sync Tax Masters** (US).
3. **Sync > Sync Customers**, **Sync Suppliers**, **Sync Items** (pull only). Don't use **Two-way Master Sync** here: it also pushes ERPNext masters to QuickBooks.
4. Set **Sync Start Date**, **Save**.
5. **Sync > Import from QuickBooks**, **Yes**. It runs in the background (long queue). Follow it in **Sync Log** ("QuickBooks Import" with the counts) and in the **Sync Dashboard**.
6. Open documents older than the Sync Start Date (if decided in 4.1): `import_entities` with `'dry_run': 0` for `['Invoice', 'Bill']` and an earlier `since`, then for the payments on them.

### 4.4 Reconcile

```bash
bench --site <site> execute quickbooks_connector.reports.reconcile.run
```

It only reads. It prints four checks; the summary line must read **0 mismatch** for all six counts, or only differences you can explain from the **cause** lines.

| Check | Compares | Expected |
|---|---|---|
| Net Customers / Net Vendors | Each party's balance (open documents minus unapplied payments and credits), per currency | ✓ on every line |
| Customers / Vendors | Open invoices and bills per party | ✓ on every line |
| Accounts | Each linked bank, card and Undeposited Funds account: QuickBooks balance vs ERPNext GL | ✓ on every line |
| Trial Balance | Every account of the QuickBooks Trial Balance vs the ERPNext GL, with the likely cause and documents of each difference | ✓, or a cause you accept (stock and cost of goods sold, owned by ERPNext) |

Then run the **Profit and Loss** check for the Sync Start Date to today, in the report **QuickBooks Trial Balance Check** (Check = *Profit and Loss*) or:

```bash
bench --site <site> execute quickbooks_connector.reports.trial_balance.run --kwargs "{'kind': 'Profit and Loss', 'from_date': '<sync start date>'}"
```

Also compare the **A/R** and **A/P Aging** totals. See the wiki page *Balance check*, section 4, for every cause.

### 4.5 What to do with each difference

| Line in the output | Cause | Action |
|---|---|---|
| `QuickBooks Invoice 178 … not in ERPNext (not pulled yet)` | Failed or not reached by the import | Open its Sync Issue, fix the cause, **Retry**. Older than the start date: 4.3 step 6. |
| `… is Paid in ERPNext (outstanding 0.00)` | Payment in ERPNext only | Find the Payment Entry; it shouldn't exist before go-live. Cancel it, or push it after go-live. |
| `… paid in QuickBooks (…, balance 0.00)` / voided / deleted | Payment or void not pulled | **Pull from QuickBooks**; check the payment's Sync Issue. |
| `ERPNext 375.00 vs QuickBooks 158.50` | A credit or payment applied differently | Compare the applied payments and credits on both documents. Usually QuickBooks applied a credit automatically (turn that off, 1.2). |
| Trial Balance ✗ with *not linked* | An account without an Account Link | Add the Account Link (2.3, 2.4), run again. |
| Trial Balance ✗ with *records not synced yet* | Documents in one system only | Push or pull them (the lines below the account name them). |
| Trial Balance ✗ with *booked on another account* | The document is in both systems, on different accounts | Compare the document's lines in both; fix the Account Link or the item / tax account. |
| Trial Balance ✗ with *income account comes from the QuickBooks item* | QuickBooks item on another income account | Align the item's income account (2.4). |
| Account ✗ (for example Undeposited Funds) | A bank movement in one system only, or a payment on another account | Pull; compare the QuickBooks register with ERPNext's General Ledger for that account; fix the Account Link (2.3). |
| `[QuickBooks <name> #<id>, not in ERPNext]` | Party not imported | **Sync Customers / Sync Suppliers**, then pull again. |
| A difference QuickBooks can't express (for example an old invoice without item lines) | Data limit | Write it on the sign-off sheet as a known difference with its amount and the accountant's decision. |

Go-live needs **0 mismatch**, or only known differences the accountant has signed.

---

## 5. Cut-over day

### 5.1 Freeze

From the start of the day until step 10, nobody posts in QuickBooks or ERPNext. The accountant tells the users the time window the day before. Documents that can't wait are written down and entered after step 10.

### 5.2 Steps

| # | Step | Who | Check |
|---|---|---|---|
| 1 | Announce the freeze. Pause the scheduler for the cut-over (no 5-minute pull, no automatic retry): `bench --site <site> scheduler pause`. Background jobs on the workers still run. | Accountant, Developer | Users confirmed |
| 2 | Backup ERPNext: `bench --site <site> backup --with-files`. Note the file names. Export QuickBooks reports (Trial Balance, A/R and A/P Aging, Balance Sheet) as of today. | Developer, Accountant | Files saved off the server |
| 3 | Deploy the release that passed staging; `bench --site <site> migrate`; restart. | Developer | Help > About shows the version |
| 4 | Fill **Quickbooks Setting** as in section 3 (every Auto Push off, Auto Pull off). **Connect to QuickBooks**, **Test Connection**. | Consultant, Accountant (admin login) | Company name is the client's |
| 5 | Mapping of section 2. | Consultant | Tables filled |
| 6 | Import, 4.3 steps 1–6. The import runs on the workers while the scheduler stays paused. | Consultant | Sync Log "QuickBooks Import" |
| 7 | Clear the Sync Dashboard: each open issue fixed and retried, or written on the sign-off sheet. | Consultant | No unexplained open issue |
| 8 | Reconcile, 4.4 and 4.5. | Consultant, Accountant | 0 mismatch or signed differences |
| 9 | `bench --site <site> scheduler resume`. Turn on: **Enable Auto Pull**, **Auto Push Sales / Purchase Invoice on Submit**, **Auto Push Payment Entry on Submit**, **Auto Push Journal Entry on Submit** (if used). Save. | Consultant | |
| 10 | Smoke test with the accountant: one Sales Invoice and its payment from ERPNext; one invoice made in QuickBooks, pulled. Then reconcile again. Lift the freeze. | Consultant, Accountant | Both appear in the other system; 0 mismatch |
| 11 | Sign-off sheet signed: settings values, mapping tables, reconcile output, known differences. | Accountant | Signed |

### 5.3 Rollback

Decide before step 9. After step 9 ERPNext writes to QuickBooks, and a restore of ERPNext doesn't undo that.

| When it fails | Rollback |
|---|---|
| Before step 9 (only pulls ran) | QuickBooks was not changed. **Disconnect QuickBooks**, restore the step 2 backup (`bench --site <site> restore <database file> --with-public-files … --with-private-files …`), migrate, restart. Fix the cause on staging and plan a new date. |
| After step 9 | Don't restore. Turn every Auto Push and Auto Pull off, **Disconnect QuickBooks**, list what was pushed (**Quickbooks Sync Log**, actions "… Created" since step 9), and reverse those records in QuickBooks with the accountant, or keep them and correct ERPNext. Then reconnect when fixed. |

Users go back to QuickBooks alone until the new date.

---

## 6. After go-live

### 6.1 Daily checks (10 minutes)

| Check | Where | Expected | If not |
|---|---|---|---|
| Open Sync Issues | **Sync Dashboard** | No open issue older than a day | Read the issue, fix the cause, **Retry** (table 6.3) |
| Last pull | Quickbooks Setting > **Last Pull At** | Within the last 10 minutes | Workers or scheduler stopped (`supervisorctl status`, `bench --site <site> scheduler status`); token expired: **Refresh Tokens**, **Test Connection** |
| Balances | `bench --site <site> execute quickbooks_connector.reports.reconcile.run` | 0 mismatch, or the known differences only | Section 4.5 |
| Pending pushes | Sales / Purchase Invoice and Payment Entry lists, filter QuickBooks Sync Status = *Pending* or *Error* | None older than an hour | **Push to QuickBooks** on the document; Sync Issue for the reason |

| Trial Balance | Last block of `reconcile.run`, or QuickBooks workspace > **Trial Balance Check** | ✓, or the accepted causes only | The cause and document lines under the account |

Weekly: run the **Profit and Loss** check for the week (QuickBooks workspace > **Trial Balance Check**, Check = *Profit and Loss*); keep the reconcile output.

### 6.2 Token

The access token refreshes every hour by itself. Intuit's refresh token expires after about 100 days without use and is renewed on every refresh; if the site was down for a long time, **Connect to QuickBooks** again (admin login).

### 6.3 Common Sync Issues and fixes

| Sync Issue says | Cause | Fix |
|---|---|---|
| "Duplicate Name Exists" | A customer and a vendor share a name in QuickBooks | Rename the ERPNext customer or supplier, **Retry** |
| "QuickBooks rule: … How to fix: cancel …" | A payment QuickBooks refuses (third currency, customer payment into a card account, transfer between two foreign currencies) | Cancel, amend with the account the message names, submit. The issue closes by itself |
| "Not supported yet: …" | A case the connector doesn't send (see Limitations and roadmap) | Enter it in QuickBooks by hand, then **Ignore** |
| Closed period | Date in a period closed in QuickBooks or ERPNext | Open the period or change the date, **Retry** |
| Missing mapping (account, item, setting) | Account Link or master missing | Add the Account Link (2.3) or the master, **Retry** |
| "Edited in QuickBooks, needs manual amend" (Has Payments) | A document with payments other than Payment Entries was edited in QuickBooks | Amend the ERPNext document by hand to match |
| Conflict | A customer, supplier or item changed in both systems | Check **Details**, correct the record, **Mark Resolved** |
| Deleted in QuickBooks | A document made in ERPNext was deleted in QuickBooks | **Retry** sends it again; or cancel it in ERPNext |
| Synced with Warning (sales tax) | QuickBooks calculated another tax than ERPNext | Compare the two invoices; check the customer's address and the tax template |
| "Total check: QuickBooks … total is …, ERPNext total is …" (Total Mismatch) | The QuickBooks record's total differs from the ERPNext total after a push | Compare both documents, correct the one that is wrong, then **Mark Resolved**. Not retried automatically |

More in the wiki: *Sync Dashboard and Sync Issues*, *Troubleshooting*, *Balance check*.

---

## Sign-off sheet

| Item | Value / result | Initials |
|---|---|---|
| Release (Help > About) | | |
| QuickBooks company name / Realm ID | | |
| Sync Start Date | | |
| Classes / locations decision | | |
| QuickBooks Inventory items: decision per item (2.6) | | |
| Backup file names (step 2) | | |
| Import counts (Sync Log) | | |
| Reconcile summary after import | | |
| Sales tax and purchase tax accounts separate, sales tax accounts linked to the agency accounts (2.4) | | |
| Known differences (party / account, amount, decision) | | |
| Auto push and auto pull turned on at | | |
| Accountant sign-off | | |
