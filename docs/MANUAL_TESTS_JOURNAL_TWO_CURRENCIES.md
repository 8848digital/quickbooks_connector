<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# Manual tests: Journal Entry in the company currency and one foreign currency (0.4.8)

Site `site1.local`, company **US Test Co** (USD), QuickBooks sandbox connected with Multicurrency on, **Auto Push Journal Entry on Submit** ticked. Run these tests only after 0.4.8 is deployed (**Help > About**).

The first test also checks the QuickBooks rule in the sandbox: a journal entry may use accounts in the company currency and in one foreign currency.

## 1. Main example: EUR petty cash topped up from USD checking

1. New **Journal Entry**, type **Journal Entry**, tick **Multi Currency**.
2. Rows:

   | Account | Currency | Exchange Rate | Debit (account currency) | Credit (account currency) |
   |---|---|---|---|---|
   | `EUR Petty Cash - UTC` | EUR | 1.10 | 100.00 | |
   | `Checking - UTC` | USD | 1 | | 110.00 |

3. **Save**, **Submit**. Wait 1 minute and reload.

| Where | Expected |
|---|---|
| Journal Entry | **QuickBooks Sync Status** *Synced*, **QuickBooks ID** (for example 1170) |
| QBO journal entry 1170 | currency **EUR**, exchange rate **1.10**: EUR Petty Cash debit €100.00; Checking credit €100.00 |
| QBO Checking register | the journal on Checking: **−$110.00** |
| QBO EUR Petty Cash register | **+€100.00** |

4. **Pull** (or wait 5 minutes).
   **Expected:** the Journal Entry is unchanged.
5. Run the balance check: `bench --site site1.local execute quickbooks_connector.reconcile.run`.
   **Expected:** Checking and EUR Petty Cash match (✓).
6. **Cancel** the Journal Entry.
   **Expected:** journal entry 1170 is deleted in QBO.

## 2. Rounding

1. As test 1, with rate **1.0837**, EUR Petty Cash debit **€33.33**, and two USD credit rows: `Checking - UTC` **$18.06** and `Savings - UTC` **$18.06** (total $36.12).
   **Expected:** a EUR journal that balances: €33.33 debit; credits €16.67 and €16.66 (the cent is moved to one row). In QBO the USD accounts show about −$18.06 each. One of them can differ by $0.01 from ERPNext.

Cancel it after the test.

## 3. Still refused: two foreign currencies

1. Journal Entry with a EUR row and a GBP row. The site has no GBP bank account, so the unit tests cover this case.
   **Expected:** *Error*; Sync Issue "Not supported yet: Journal Entries with accounts in two foreign currencies (EUR, GBP). QuickBooks allows USD and one foreign currency in a journal entry: make one Journal Entry per currency."

## 4. Refused: USD customer row in a EUR journal

1. Journal Entry: `EUR Petty Cash - UTC` debit €10 (rate 1.1), `Debtors - UTC` credit $11 with party `Test cus 1` (a USD customer).
   **Expected:** *Error*; Sync Issue "Not supported yet: a EUR Journal Entry with a Customer row in USD (Test cus 1). QuickBooks needs the customer or supplier line in the journal currency." Nothing in QBO.

Cancel it after the test, and close the Sync Issue with **Ignore**.

## Result sheet

| # | Pass / Fail | Note |
|---|---|---|
| 1 | | |
| 2 | | |
| 3 | | |
| 4 | | |
