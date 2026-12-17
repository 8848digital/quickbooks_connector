# Multi-currency

Customers and suppliers can deal in another currency, for example EUR, while your company currency is USD. Both systems keep the document currency and the exchange rate.

## 1. Before you start

1. In QuickBooks, turn on **Multicurrency** (**Settings > Account and settings > Advanced > Currency**).
2. In QuickBooks, set the customer's or vendor's currency when you create it.

:::caution
QuickBooks can't turn multicurrency off once it is on, and a customer's or vendor's currency can't be changed after it is created. Try it on a sandbox company first.
:::

## 2. What the connector does

| Topic | What happens |
|---|---|
| Party account | ERPNext keeps one receivable or payable account per party and company. A EUR customer gets a **Debtors EUR** account (a EUR supplier **Creditors EUR**), created automatically and set on the party. |
| Currencies | Each pull enables the QuickBooks company's currencies in ERPNext and saves today's QuickBooks exchange rate as a **Currency Exchange** record. |
| Push | Invoices, bills, credit and debit notes, payments and Journal Entries are sent with their currency and exchange rate. A Journal Entry can mix the company currency and one foreign currency (see [Journal Entry](journal-entry.md)). |
| Pull | Documents arrive in their currency with the QuickBooks exchange rate. |
| Bank account currency | QuickBooks allows one foreign currency per transaction. A customer or supplier payment must use a bank account in the company currency or the party currency; a transfer may not be between two different foreign currencies. Other Payment Entries can be submitted, but their push fails with a Sync Issue that says how to fix them (see [Payment Entry](payment-entry.md#payments-quickbooks-refuses)). |
| Exchange gain or loss | Each system books its own. ERPNext books it when the payment is allocated; the connector doesn't send that journal to QuickBooks. |

## 3. Example: EUR invoice and payment from QuickBooks

1. In QuickBooks, create customer **Berlin Gartenbau**, currency **EUR**, address Unter den Linden 1, 10117 Berlin, Germany.
2. Click **+ New > Invoice** for it: Qty 2, Rate 100 (€200), exchange rate **1.10**. Make sure there's no sales tax.
3. Click **+ New > Receive payment**: €120 at exchange rate **1.12**.
4. In ERPNext, click **Pull from QuickBooks**.

**Expected result**

| | QuickBooks | ERPNext |
|---|---|---|
| Invoice | €200 at 1.10 | Sales Invoice **€200 = $220**, on account **Debtors EUR - UTC** (created automatically) |
| Payment | €120 at 1.12 | Payment Entry €120 at 1.12 = **$134.40** |
| Balance | €80 | Outstanding **€80** |
| Exchange gain | Booked by QuickBooks | **$2.40** booked automatically by ERPNext (Journal Entry) |

## 4. Example: EUR payment from ERPNext

Berlin Gartenbau has an ERPNext invoice of €100 at 1.10 and pays €60 at 1.12 into the USD bank. The Payment Entry goes to QuickBooks as a **EUR** Payment, exchange rate **1.12**, total €60, deposited to Checking. The invoice balance is **€40** in both systems.

See [Payment Entry](payment-entry.md#example-eur-customer).

:::note
A foreign-currency payment can go into a home-currency (USD) bank account. A transfer between a USD and a EUR account is sent in EUR and accepted; QuickBooks refuses a transfer between two different foreign currencies. See [Bank, cash and card movements](bank-cash-and-card-movements.md#3-transfers).
:::

## Related topics

- [Payment Entry](payment-entry.md)
- [Invoices, credit memos and sales tax](invoices-credit-memos-and-sales-tax.md)
- [Limitations and roadmap](limitations-and-roadmap.md)
