<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# QuickBooks demo practice guide

A run sheet for rehearsing the ERPNext ↔ QuickBooks demo, and for giving it. The same content, with tick boxes and progress bars, is in [DEMO_PRACTICE_GUIDE.html](DEMO_PRACTICE_GUIDE.html): open it in a browser.

Every cue was run on site1.local and the QuickBooks sandbox on 18 Dec 2026 with run code PREP; the results are in [DEMO_PREP_RESULTS.md](DEMO_PREP_RESULTS.md).

## Run code

Pick a run code: **P1**, **P2**, **P3** for practice, **DEMO** on the day. Every name below contains `{X}`: replace it with the run code (`{x}`: the code in lower case, in email addresses). QuickBooks needs unique customer and vendor names, and the reset script finds a run's records by its code. Put the code in every memo and remark the cues give.

| What | Name | Made in |
|---|---|---|
| Customer (the story's company) | Sunrise Landscaping {X} | ERPNext, cue A2 |
| Its new name, given in QuickBooks | Sunrise Landscaping Inc {X} | QuickBooks, cue A5 |
| Supplier | Greenleaf Nursery {X} | ERPNext, cue A3 |
| Item (Item Name “Garden Hose 50 ft”) | HOSE-{X} | ERPNext, cue A3 |
| Customer made in QuickBooks | Lakeside Gardens {X} | QuickBooks, cue D1 |
| Bank account made in QuickBooks | Bank of Oakland {X} | QuickBooks, cue D2 |
| Vendor made in QuickBooks | Shell Station {X} | QuickBooks, cue D5 |
| Euro customer made in QuickBooks | Berlin Gartenbau {X} | QuickBooks, cue G1 |
| Customer with the vendor's name (I2), renamed to | Shell Station Customer {X} | ERPNext, cue I2 |

**The story.** Sunrise Landscaping {X} is a landscaping company in Oakland, California. It buys garden hoses from Greenleaf Nursery {X} and sells them to its own customers. ERPNext runs the business; the accountant keeps working in QuickBooks. Every cue below is one thing that happens in a normal month, and the audience sees it arrive in the other system.

## Known issues to fix before the demo

| Issue | What you see | What to do |
|---|---|---|
| #70 | A pull after a payment can amend an ERPNext invoice that has a freight (or rounding) line: cue B1's invoice is cancelled and replaced by a copy ending in `-1`, and its payment moves to a `-1` copy too. The bill of C1 (write-off line) gets a false comment “Edited in QuickBooks, needs manual amend” and a Sync Issue *Has Payments*. Balances still match in both systems. | Fix #70 before the demo. Until then: after cue B2, use the `-1` names in B7 and B8, and Ignore the C1 issue. Auto pull is off for the demo (cue 0.3), so it can only happen when you press **Sync now**. |
| #71 | Every Journal Entry pushed to QuickBooks gets **Synced with Warning** and a false Sync Issue *Total Mismatch*, because QuickBooks reports a journal's total as 0. Seen on E1 and on the supplier payments of C4 and C5 (they are sent as journals). The QuickBooks records are correct. | Fix #71 before the demo. Until then: show the QuickBooks journal, then **Mark Resolved** the issue. |

## 0 · Before you start

*Once, about 15 minutes. Do 0.6 again an hour before the demo.*

### 0.1 · Terminal

- [ ] **Do:** Check that the bench runs: web, Redis, the workers and the scheduler. On a supervisor setup: `sudo supervisorctl status`. Then `bench --site <site> scheduler status`.
- **Expect:** Every process **RUNNING**; “Scheduler is enabled for site …”. Without workers, pushes stay *Pending*.
- **Say:** (Preparation; not shown.)

### 0.2 · ERPNext

- [ ] **Do:** Open **Quickbooks Setting**. Click **QuickBooks > Test Connection**.
- **Expect:** Green window **Connection Successful**: “Successfully connected to: **Sandbox Company US 6941**” (the client's company name on the day). An orange window has a warning: read it before you go on.
- **Say:** We connect with Intuit's own sign-in; ERPNext keeps a token, never a QuickBooks password.

### 0.3 · ERPNext

- [ ] **Do:** In **Quickbooks Setting**: tick **Auto Push Sales Invoice on Submit**, **Auto Push Purchase Invoice on Submit**, **Auto Push Payment Entry on Submit** and **Auto Push Journal Entry on Submit**. Untick **Enable Auto Pull (every 5 minutes)**. Tick **Retry Failed Syncs Automatically**. Set **When a document made in ERPNext is deleted or voided in QuickBooks** to **Keep and flag**. Save.
- **Expect:** Saved. Everything you submit in ERPNext goes to QuickBooks; nothing comes back until you press **Sync now**, so the audience sees each pull happen.
- **Say:** In daily use it also pulls every 5 minutes; for the demo I pull by hand so you can watch it.

### 0.4 · ERPNext

- [ ] **Do:** **Quickbooks Setting > Sync > Sync Dashboard**. Read every open Sync Issue.
- **Expect:** Page **QuickBooks Sync Dashboard**. No open issue you can't explain: fix and **Retry** it, or **Actions > Ignore** an old one you have explained. (On 18 Dec 2026 site1 had 10 known open issues: decide with the accountant before the demo.)
- **Say:** (Preparation; not shown.)

### 0.5 · QuickBooks

- [ ] **Do:** Open two browser tabs: ERPNext, and QuickBooks on **Sandbox Company US 6941**. In QuickBooks: **⚙ Settings > Account and settings > Advanced > Automation**.
- **Expect:** **Automatically apply credits** is Off and **Automatically apply bill payments** is Off. Otherwise QuickBooks applies credits to the oldest open invoice on its own.
- **Say:** (Preparation; not shown.)

### 0.6 · Terminal

- [ ] **Do:** Balance check baseline: `bench --site <site> execute quickbooks_connector.reconcile.run`. Keep the output.
- **Expect:** Every line ✓ except the known **Travis Waldron −81** (part J). Summary “Net Customers: … match, 1 mismatch”; Vendors, Customers, Accounts all “0 mismatch”.
- **Say:** (Preparation; you show the same check at the end.)

## A · Setup & masters

*The settings page, then a customer, a supplier and an item.*

### A1 · ERPNext

- [ ] **Do:** Setting tour. In **Quickbooks Setting** scroll through: **Region & Sales Tax** (QuickBooks Region US, **Uses Automated Sales Tax (AST)**), **Two-way Master Data**, **Classes and Locations**, **QuickBooks → ERPNext Pull**, **Sync Options**, **Payments and Journal Entries → QuickBooks**, **Account Links (ERPNext → QuickBooks)**. Show the **QuickBooks** and **Sync** button menus.
- **Expect:** Region US, AST ticked; Account Links map ERPNext bank and card accounts to QuickBooks accounts; **Last Pull At** shows the last pull.
- **Say:** One page decides what goes each way, how often, and what happens when someone deletes something in QuickBooks.

### A2 · ERPNext

- [ ] **Do:** **New Customer**: Customer Name Sunrise Landscaping {X}, Customer Type Company, Customer Group Commercial, Territory All Territories. In the same window: First Name Maria, Last Name Lopez, Email Id `maria.{x}@example.com`, Mobile Number +1 510 555 0101, Address Line 1 “1 Broadway”, City Oakland, State/Province CA, ZIP Code 94607, Country United States. Save.
- **Expect:** **ERPNext:** customer with a primary contact and a billing address. **QuickBooks:** nothing yet. A customer, supplier or item goes to QuickBooks with its first document (A4, C1).
- **Say:** We don't keep two customer lists: the customer goes to QuickBooks with its first invoice, address and contact included.

### A3 · ERPNext

- [ ] **Do:** **New Supplier**: Supplier Name Greenleaf Nursery {X}, Supplier Group Distributor, Country United States. Save. **New Item**: Item Code HOSE-{X}, Item Name “Garden Hose 50 ft”, Item Group Products, untick **Maintain Stock**, Standard Selling Rate 50. Save.
- **Expect:** **ERPNext:** both saved. **QuickBooks:** not yet: the item goes with A4, the supplier with C1.
- **Say:** Stock stays in ERPNext; QuickBooks gets the item as a service item, so inventory isn't counted twice.

### A4 · ERPNext

- [ ] **Do:** **New Sales Invoice**: Customer Sunrise Landscaping {X}; item HOSE-{X}, Qty 2, Rate 50; no tax template. Submit.
- **Expect:** **ERPNext:** Grand Total 100.00; **QuickBooks Sync Status** *Synced* and a **QuickBooks ID**. **QuickBooks:** customer Sunrise Landscaping {X} with address 1 Broadway, Oakland CA 94607, email and phone; product HOSE-{X} (type Service, description “Garden Hose 50 ft”); an invoice with the ERPNext number for $100.00.
- **Say:** Submit in ERPNext, and seconds later QuickBooks has the invoice and the customer and product it needed.

### A5 · QuickBooks

- [ ] **Do:** QuickBooks: open customer Sunrise Landscaping {X} > **Edit**. Display name and Company name Sunrise Landscaping Inc {X}; billing street “2 Broadway”; Phone +1 510 555 0199. Save. Then ERPNext: **Sync Dashboard > Sync now**.
- **Expect:** **Sync now:** message “Pulling invoices, credit memos, bills and vendor credits from QuickBooks...”, then the alert “Created …, updated …, skipped …, failed 0”. **ERPNext:** customer Sunrise Landscaping {X} (the ID stays) now has Customer Name Sunrise Landscaping Inc {X}, address line 1 “2 Broadway”, contact mobile +1 510 555 0199.
- **Say:** The accountant can keep working in QuickBooks: edits there come back into ERPNext.

### A6 · ERPNext + QuickBooks

- [ ] **Do:** Conflict. QuickBooks: customer Sunrise Landscaping Inc {X} > Edit > Email `ap.{x}@example.com`, Save. ERPNext: open the contact Maria Lopez, Email `billing.{x}@example.com`, Save. Then **Sync now**.
- **Expect:** **Sync Dashboard:** a Sync Issue, Error Type *Conflict*: “… created in ERPNext, so the ERPNext version was kept and the other side overwritten. Both versions are in Details.” **QuickBooks:** the email is `billing.{x}@example.com`.
- **Say:** If both sides change the same field, the system that made the record wins, and nothing is lost: both versions are on the issue.

## B · Sales cycle

*Act in ERPNext; check in QuickBooks.*

### B1 · ERPNext

- [ ] **Do:** **New Sales Invoice**: Customer Sunrise Landscaping {X}; HOSE-{X}, Qty 4, Rate 50. Sales Taxes and Charges Template “QBO - CA-Contra Costa-Alameda-Oakland - UTC”. Add a tax row: Type Actual, Account Head “Freight and Forwarding Charges - UTC”, Amount 15. **Apply Additional Discount On** Net Total, **Additional Discount Amount** 20. Submit.
- **Expect:** **ERPNext:** Net Total 180.00; Total Taxes and Charges 34.35 (sales tax 19.35 = 10.75 % of 180, freight 15.00); Grand Total **214.35**; *Synced*. **QuickBooks:** invoice **$214.35**: line HOSE-{X} 4 × 50 = 200.00, line “ERPNext charge - Freight and Forwarding Charges” 15.00, discount 20.00, sales tax 19.35.
- **Say:** Discount, freight and California sales tax arrive exactly: the same total to the cent, checked after every push.

### B2 · ERPNext

- [ ] **Do:** On the B1 invoice: **Create > Payment**. Mode of Payment Cheque, Account Paid To Checking - UTC, Paid Amount 100 (Allocated 100 on the invoice row), Cheque/Reference No SL-{X}-1, Reference Date today. Submit.
- **Expect:** **ERPNext:** payment *Synced*; invoice Partly Paid, Outstanding **114.35**. **QuickBooks:** a payment of $100.00 into Checking, applied to the invoice; invoice balance $114.35. (Known issue #70 may later replace this invoice and payment by `-1` copies.)
- **Say:** Payments go across too, applied to the right invoice, with the same reference number.

### B3 · ERPNext

- [ ] **Do:** **New Payment Entry**: Payment Type Receive, Party Type Customer, Party Sunrise Landscaping {X}, Mode of Payment Cash, Account Paid To Cash - UTC, Paid Amount 50, Reference No ADV-{X}-1. No invoice rows. Submit.
- **Expect:** **ERPNext:** Unallocated Amount 50. **QuickBooks:** a payment of $50.00, unapplied, deposited to Undeposited Funds.
- **Say:** A deposit taken before the invoice is an unapplied payment in QuickBooks, ready to be used.

### B4 · ERPNext

- [ ] **Do:** **New Sales Invoice**: Customer Sunrise Landscaping {X}; HOSE-{X}, Qty 1, Rate 50. In **Advances** click **Get Advances Received**: the B3 row, Allocated 50. Submit.
- **Expect:** **ERPNext:** status Paid, outstanding 0. **QuickBooks:** invoice $50.00, balance 0; the B3 payment now applies to it.
- **Say:** The advance is used on the next invoice, in both books.

### B5 · ERPNext

- [ ] **Do:** Open the A4 invoice: **Create > Return / Credit Note**. Qty −1 (−50.00). Untick **Update Outstanding for Self**. Submit.
- **Expect:** **ERPNext:** comment “Applied to <A4 invoice> in QuickBooks too (CreditMemo … → Invoice …, 50.0).”; A4 invoice outstanding 50. **QuickBooks:** credit memo $50.00 applied to the A4 invoice; its balance $50.00.
- **Say:** A credit note reduces that invoice in both systems in one step.

### B6 · ERPNext

- [ ] **Do:** Again on the A4 invoice: **Create > Return / Credit Note**, Qty −1; leave **Update Outstanding for Self** ticked. Submit. Then **Payment Reconciliation**: Party Type Customer, Party Sunrise Landscaping {X}, Receivable / Payable Account Debtors - UTC, **Get Unreconciled Entries**; allocate the credit note to the A4 invoice; **Reconcile**.
- **Expect:** **After Submit:** ERPNext credit note outstanding −50, invoice still 50; QuickBooks credit memo $50.00 unapplied. **After Reconcile:** ERPNext makes a Journal Entry (Credit Note), *Synced*; invoice and credit note 0 in both systems; QuickBooks links them with a $0 payment.
- **Say:** A credit can wait and be matched later; the matching goes to QuickBooks too.

### B7 · ERPNext

- [ ] **Do:** Open the B2 payment: **Actions > UnReconcile**, tick the B1 invoice row, confirm.
- **Expect:** **ERPNext:** payment Unallocated Amount 100; B1 invoice outstanding **214.35**. **QuickBooks:** the payment is $100.00 unapplied; invoice balance $214.35.
- **Say:** Undo works the same way: unmatching in ERPNext unmatches in QuickBooks.

### B8 · ERPNext

- [ ] **Do:** Cancel the B2 payment. Then **Amend**: **Get Outstanding Invoices**, allocate 100 to the B1 invoice. Submit.
- **Expect:** **After Cancel:** QuickBooks Sync Status *Voided*; QuickBooks: the payment is $0.00, memo “… cancelled in ERPNext …” (QuickBooks can't void a payment through its API). **After Amend:** the same QuickBooks payment is $100.00 again, applied to B1; balance $114.35.
- **Say:** Cancel and amend work as accountants expect; QuickBooks keeps one payment, not a pile of copies.

### B9 · ERPNext

- [ ] **Do:** **New Sales Invoice**: Customer Sunrise Landscaping {X}, tick **Include Payment (POS)**; HOSE-{X}, Qty 1, Rate 50; in Payments: Mode of Payment Cash, Amount 50. Submit. (No POS Profile is needed.)
- **Expect:** **ERPNext:** Paid. **QuickBooks:** a **Sales Receipt** of $50.00 into Undeposited Funds, not an invoice.
- **Say:** A sale paid on the spot is a Sales Receipt in QuickBooks, as the accountant would enter it.

## C · Purchase cycle

*Bills, bill payments, supplier advances, paid purchases.*

### C1 · ERPNext

- [ ] **Do:** **New Purchase Invoice**: Supplier Greenleaf Nursery {X}, Supplier Invoice No GL-{X}-1; HOSE-{X}, Qty 4, Rate 25. **Write Off Amount** 5, Write Off Account Write Off - UTC, Write Off Cost Center Main - UTC. Submit.
- **Expect:** **ERPNext:** Grand Total 100.00, outstanding **95.00**. **QuickBooks:** vendor Greenleaf Nursery {X} created; a bill with line HOSE-{X} 100.00 and line Write Off −5.00; balance **$95.00**.
- **Say:** A small write-off is booked on the bill itself, so QuickBooks shows what we really owe.

### C2 · ERPNext

- [ ] **Do:** On the C1 invoice: **Create > Payment**. Mode of Payment Cheque, Account Paid From Checking - UTC, Paid Amount 95, Cheque/Reference No GL-{X}-PAY1. Submit.
- **Expect:** **ERPNext:** invoice Paid. **QuickBooks:** a bill payment, type **Check**, from Checking, reference GL-{X}-PAY1; bill balance 0.
- **Say:** Supplier payments arrive as checks against the right bill.

### C3 · ERPNext

- [ ] **Do:** **New Purchase Invoice**: Greenleaf Nursery {X}, Supplier Invoice No GL-{X}-2; HOSE-{X}, Qty 2, Rate 25. Submit. Then **Create > Payment**: Mode of Payment Credit Card, change Account Paid From to **Visa - UTC** (the mode's default is Mastercard - UTC), Paid Amount 50. Submit.
- **Expect:** **QuickBooks:** bill $50.00; a bill payment, type **Credit Card**, from Visa; bill balance 0.
- **Say:** Card payments land on the card account in QuickBooks, ready for the card statement.

### C4 · ERPNext

- [ ] **Do:** **New Payment Entry**: Payment Type Pay, Party Type Supplier, Party Greenleaf Nursery {X}, Mode of Payment Cheque, Account Paid From Checking - UTC, Paid Amount 30, Reference No GL-{X}-ADV. Submit. Then **New Purchase Invoice**: Greenleaf Nursery {X}, GL-{X}-3; HOSE-{X}, Qty 2, Rate 25; **Get Advances Paid**, Allocated 30. Submit.
- **Expect:** **After the payment:** QuickBooks journal entry: debit Accounts Payable (Greenleaf Nursery {X}) 30, credit Checking 30. **After the invoice:** ERPNext outstanding 20; QuickBooks bill $50.00, balance $20.00, and a $0 bill payment that applies the journal (memo “supplier advance applied to bills”). (Known issue #71: the payment shows *Synced with Warning*.)
- **Say:** QuickBooks has no unapplied supplier payment, so the connector writes the journal and the $0 link for you.

### C5 · ERPNext

- [ ] **Do:** On the C4 invoice: **Create > Payment**. Mode of Payment Cash, Account Paid From Cash - UTC, Paid Amount 20. Submit.
- **Expect:** **ERPNext:** invoice Paid. **QuickBooks:** a journal entry (debit Accounts Payable 20, credit Undeposited Funds 20) and a $0 bill payment that applies it; bill balance 0. (Known issue #71: *Synced with Warning*.)
- **Say:** Paid from cash: QuickBooks can't pay a bill from Undeposited Funds, so a journal and a $0 link do it.

### C6 · ERPNext

- [ ] **Do:** **New Purchase Invoice**: Greenleaf Nursery {X}, GL-{X}-5, tick **Is Paid**, Mode of Payment Cheque, **Cash/Bank Account** Checking - UTC; HOSE-{X}, Qty 1, Rate 40. Submit.
- **Expect:** **ERPNext:** Paid. **QuickBooks:** no bill: an **Expense** (payment type Check) from Checking, $40.00.
- **Say:** Paid at purchase means an expense in QuickBooks, not a bill to pay.

## D · QuickBooks → ERPNext

*Act in QuickBooks; then ERPNext Sync Dashboard > Sync now.*

### D1 · QuickBooks

- [ ] **Do:** QuickBooks: **+ New > Customer**: Lakeside Gardens {X}, billing address 1 Broadway, Oakland, CA 94607, United States. Save. **+ New > Invoice**: Lakeside Gardens {X}; product HOSE-{X}, Qty 2, Rate 100, Tax ticked. Save. Then **Sync now**.
- **Expect:** **QuickBooks:** subtotal 200.00, sales tax 21.50, total **$221.50**. **ERPNext:** customer Lakeside Gardens {X} with its address; a Sales Invoice, Grand Total **221.50**, with four tax rows: California State 12.50, Alameda County District 6.00, Contra Costa County 2.00, Oakland City District 1.00.
- **Say:** Work typed into QuickBooks lands in ERPNext with the tax split by authority.

### D2 · QuickBooks

- [ ] **Do:** QuickBooks: **Chart of accounts > New**: Account type Bank, Name Bank of Oakland {X}. Save. **+ New > Receive payment**: Lakeside Gardens {X}, Deposit to Bank of Oakland {X}, $100.00 applied to the D1 invoice. Save. Then **Sync now**.
- **Expect:** **ERPNext:** a new account “Bank of Oakland {X} - UTC” (type Bank, under Bank Accounts - UTC); a Payment Entry of 100 into it; the invoice Partly Paid, outstanding **121.50**.
- **Say:** A bank account opened in QuickBooks is created in ERPNext on its own: no setup call.

### D3 · QuickBooks

- [ ] **Do:** QuickBooks: open the D1 invoice, Qty 2 → 3. Save. Then **Sync now**.
- **Expect:** **QuickBooks:** total $332.25, balance $232.25. **ERPNext:** the invoice is replaced by an amendment (name ends in `-1`): Grand Total 332.25, outstanding 232.25; the payment moved to it (a `-1` payment). Pull result: “edited in QuickBooks: amended with 1 payment(s) moved (lines, tax, total)”.
- **Say:** Even a paid invoice edited in QuickBooks is followed, and its payment stays attached.

### D4 · QuickBooks

- [ ] **Do:** QuickBooks: open the invoice > **More > Void**. Then **Sync now**.
- **Expect:** **ERPNext:** the invoice is cancelled, status *Voided*; comments “Cancelled because the invoice was voided in QuickBooks (Id …).” and “Its payments are kept as unallocated advances…”; the $100 payment is an unallocated advance. **QuickBooks:** invoice $0 (Voided), payment $100.00 unapplied.
- **Say:** A void in QuickBooks cancels in ERPNext, and the money already received is kept.

### D5 · QuickBooks

- [ ] **Do:** QuickBooks: **+ New > Vendor** Shell Station {X}. **+ New > Expense**: Payee Shell Station {X}, payment account Visa, category Fuel, $70.00. Save. **+ New > Credit card credit**: Shell Station {X}, Visa, Fuel, $25.00. Save. Then **Sync now**.
- **Expect:** **ERPNext:** a Purchase Invoice for Shell Station {X}, **Is Paid**, Mode of Payment Credit Card, Cash/Bank Account Visa - UTC, 70.00; and a return Purchase Invoice of −25.00 (the card refund).
- **Say:** Card spending entered in QuickBooks becomes paid purchases in ERPNext, refunds included.

### D6 · QuickBooks

- [ ] **Do:** QuickBooks: open the $70 expense > **More > Delete**. Then **Sync now**.
- **Expect:** **ERPNext:** that Purchase Invoice is cancelled, comment “Cancelled because the expense was deleted in QuickBooks (Id …).”
- **Say:** Deletes are followed too, with a comment that says why.

## E · Journals

*Both ways, and in two currencies.*

### E1 · ERPNext

- [ ] **Do:** **New Journal Entry**, Entry Type Journal Entry: Rent or Lease - UTC debit 300; Checking - UTC credit 300; User Remark “December rent {X}”. Submit. (If Auto Push Journal Entry is off: **QuickBooks > Push to QuickBooks**.)
- **Expect:** **QuickBooks:** a journal entry 300 / 300, Rent or Lease and Checking, memo “December rent {X}”. **ERPNext:** *Synced* (known issue #71: *Synced with Warning* and a false Total Mismatch issue; Mark Resolved).
- **Say:** The accountant's manual journals go across line by line.

### E2 · ERPNext

- [ ] **Do:** **New Journal Entry**, tick **Multi Currency**: EUR Petty Cash - UTC debit €100 at Exchange Rate 1.10; Checking - UTC credit 110; User Remark “Euro cash top-up {X}”. Submit.
- **Expect:** **ERPNext:** *Synced*. **QuickBooks:** a journal entry in EUR, exchange rate 1.1, lines 100 / 100.
- **Say:** Two currencies in one journal: QuickBooks gets it in euros at our rate.

### E3 · QuickBooks

- [ ] **Do:** QuickBooks: **+ New > Journal entry**: Office Expenses debit 45, Checking credit 45, memo “Office supplies {X}”. Save; **Sync now**. Edit both lines to 55, Save; **Sync now**. **More > Delete**; **Sync now**.
- **Expect:** **ERPNext:** a Journal Entry 45 / 45; after the edit a `-1` amendment of 55, comment “Replaces … : the journal entry was edited in QuickBooks.”; after the delete it is cancelled, comment “Cancelled because the journal entry was deleted in QuickBooks (Id …).”
- **Say:** Journals entered by the accountant follow every change: create, edit, delete.

## F · Bank, cash & card

*Deposits, transfers, refunds, card and tax payments.*

### F1 · QuickBooks

- [ ] **Do:** QuickBooks: **+ New > Bank deposit**: account Checking; tick the B3 payment ($50, Sunrise Landscaping {X}) and the B9 sales receipt ($50); memo “Bank deposit {X}”. Save ($100.00). Then **Sync now**.
- **Expect:** **ERPNext:** a Journal Entry (Bank Entry): debit Checking - UTC 100, credit Cash - UTC 100.
- **Say:** When the cash goes to the bank in QuickBooks, ERPNext moves it from cash to checking.

### F2 · ERPNext + QuickBooks

- [ ] **Do:** ERPNext: **New Payment Entry**, Payment Type Internal Transfer, Account Paid From Checking - UTC, Account Paid To Savings - UTC, 200, Reference No TR-{X}-1. Submit. QuickBooks: **+ New > Transfer**: from Savings to Checking, $75.00, memo “Back to checking {X}”. Save. **Sync now**.
- **Expect:** **QuickBooks:** a transfer $200.00 Checking → Savings. **ERPNext:** a Payment Entry, Internal Transfer, Savings - UTC → Checking - UTC, 75.
- **Say:** Transfers work both ways.

### F3 · ERPNext

- [ ] **Do:** On the B4 invoice: **Create > Return / Credit Note**, Qty −1, **Update Outstanding for Self** ticked. Submit. On the credit note: **Create > Payment** (a refund): Account Paid From Checking - UTC, Reference No RF-{X}-1. Submit.
- **Expect:** **QuickBooks:** credit memo $50.00; a check of $50.00 from Checking to Sunrise Landscaping {X} and a $0 payment that links it to the credit memo; credit memo balance 0.
- **Say:** A refund is a check in QuickBooks, tied to its credit memo.

### F4 · QuickBooks

- [ ] **Do:** QuickBooks: **+ New > Pay down credit card**: card Visa, $100.00, paid from Checking, memo “Pay down Visa {X}”. Save. Then **Sync now**.
- **Expect:** **ERPNext:** a Payment Entry, Internal Transfer, Checking - UTC → Visa - UTC, 100.
- **Say:** Paying the card bill moves money from checking to the card in both books.

### F5 · QuickBooks

- [ ] **Do:** Optional, mention only: QuickBooks **Taxes > Sales tax > Record payment**. Then **Sync now**.
- **Expect:** **ERPNext:** a Journal Entry for the payment (QuickBooks' sales tax payment API isn't available for the US, so the pull finds it in the Transaction List). Not run in PREP: try it on P1 before you show it.
- **Say:** Sales tax paid in QuickBooks is brought across as a journal.

## G · Multi-currency

*A euro customer, paid at a different rate.*

### G1 · QuickBooks

- [ ] **Do:** QuickBooks: **+ New > Customer** Berlin Gartenbau {X}, currency EUR, address Unter den Linden 1, 10117 Berlin, Germany. **+ New > Invoice**: Berlin Gartenbau {X}; HOSE-{X}, Qty 2, Rate 100 (€200), exchange rate 1.10, no tax. **+ New > Receive payment**: Berlin Gartenbau {X}, Deposit to Checking, €120.00 at exchange rate 1.12, applied to the invoice. Then **Sync now**.
- **Expect:** **ERPNext:** Sales Invoice in EUR, €200, rate 1.1 (USD 220.00), Debit To Debtors EUR - UTC, outstanding €80; Payment Entry €120 at 1.12 (USD 134.40); a Journal Entry *Exchange Gain Or Loss* of **2.40**. **QuickBooks:** invoice balance €80.
- **Say:** Foreign customers: amounts, rates and the exchange gain agree in both books.

## H · Tax codes, classes and locations

*Short.*

### H1 · ERPNext

- [ ] **Do:** **Quickbooks Setting > Sync > Sync Tax Masters**. Then open the Sales Taxes and Charges Template list.
- **Expect:** Alerts “Tax masters sync started” and “Tax masters sync finished”. Templates made from the QuickBooks tax codes, for example “QBO - CA-Contra Costa-Alameda-Oakland - UTC” (5 on the sandbox).
- **Say:** QuickBooks tax codes become ERPNext tax templates, so users pick the same rates.

### H2 · ERPNext

- [ ] **Do:** Optional, mention only (it changes settings): **Classes and Locations** section, **Sync Classes (Cost Centers)** and **Sync Locations**.
- **Expect:** A QuickBooks class becomes an ERPNext Cost Center; a location becomes a value of the accounting dimension **QuickBooks Location**. Off by default; decide before the first import.
- **Say:** If the client tracks classes or locations, they follow the documents both ways.

## I · Reliability

*Failures are visible, explained and fixable.*

### I1 · ERPNext

- [ ] **Do:** **New Sales Invoice**: Sunrise Landscaping {X}; HOSE-{X} Qty 1 Rate 10 and HOSE-{X} Qty 1 Rate 20; template “US ST 6% - UTC”; a tax row Actual, Freight and Forwarding Charges - UTC, 15; Apply Additional Discount On Grand Total, Additional Discount Percentage 10. Submit.
- **Expect:** **ERPNext:** Grand Total 42.12; *Synced with Warning*. **QuickBooks:** $42.11. **Sync Dashboard:** issue *Total Mismatch* “Total check: QuickBooks Invoice … total is 42.11, ERPNext total is 42.12 (difference -0.01)…”. Then: issue **Actions > Mark Resolved** (“Marked resolved”), and cancel the invoice (QuickBooks: voided, $0).
- **Say:** If QuickBooks rounds differently by even a cent, we are told: nothing drifts silently.

### I2 · ERPNext

- [ ] **Do:** **New Customer** “Shell Station {X}” (the same name as the D5 vendor). A Sales Invoice for it: HOSE-{X}, Qty 1, Rate 50. Submit. Open the Sync Issue. Rename: Customer Name Shell Station Customer {X}, Save. On the issue: **Retry**.
- **Expect:** **After Submit:** *Error*; Sync Issue, Error Type *Validation*: “Cannot create Customer 'Shell Station {X}' in QuickBooks: the name is already used by another QuickBooks customer, vendor or employee. Rename the Customer in ERPNext or the record in QuickBooks.” **After Retry:** “Synced: issue resolved”; the invoice is in QuickBooks.
- **Say:** When QuickBooks refuses something, it says why in plain words; fix it and press Retry.

### I3 · ERPNext

- [ ] **Do:** **New Payment Entry**: Receive, Customer Sunrise Landscaping {X}, Account Paid To EUR Petty Cash - UTC, 10. Save. Submit anyway. Then cancel it.
- **Expect:** **On Save:** orange window “QuickBooks will refuse this payment”: “QuickBooks accepts only one foreign currency per payment. Customer Sunrise Landscaping {X} uses USD, but EUR Petty Cash - UTC is in EUR. To fix it: use an account in USD. You can submit it, but the push to QuickBooks will fail with a Sync Issue.” **After Submit:** *Error*, Sync Issue *Validation* “QuickBooks rule: … How to fix: cancel …, amend it, use an account in USD, and submit it again.” **After Cancel:** the issue is Resolved.
- **Say:** We warn before saving when QuickBooks would refuse a document.

### I4 · ERPNext + QuickBooks

- [ ] **Do:** ERPNext: **New Sales Invoice** Sunrise Landscaping {X}, HOSE-{X} Qty 1 Rate 30. Submit. QuickBooks: open it > **More > Void**. ERPNext: **Sync now**. Then on the invoice: **QuickBooks > Push to QuickBooks**.
- **Expect:** **After Sync now:** pull result “voided in QuickBooks: kept and flagged”; the invoice stays submitted with QuickBooks Sync Status *Voided in QuickBooks*, a comment, and a Sync Issue *Voided in QuickBooks*. **After Push:** “Invoice synced to QuickBooks. QB Invoice ID: …”; comment “QuickBooks Invoice … was voided in QuickBooks; sent again as Invoice ….”; the issue is Resolved.
- **Say:** If someone voids our invoice in QuickBooks, ERPNext keeps it and flags it; one click sends it again.

### I5 · ERPNext

- [ ] **Do:** **Sync Dashboard**: press **Sync now**; show **Retry all failed** and the menu (All Sync Issues, Entity Map, Sync Log). Mention **Quickbooks Setting > Sync > Import from QuickBooks**, which runs in the background.
- **Expect:** Sync now: “Pulling invoices, credit memos, bills and vendor credits from QuickBooks...”, then “Created …, updated …, skipped …, failed …”. Import from QuickBooks asks to confirm (“… It runs in the background.”) and shows a blue alert when queued.
- **Say:** One screen shows what is in sync and what needs a person.

## J · Balance check

*The proof.*

### J1 · Terminal

- [ ] **Do:** `bench --site <site> execute quickbooks_connector.reconcile.run`
- **Expect:** Every {X} customer, vendor and bank account ✓ (for example Sunrise Landscaping {X}, Lakeside Gardens {X}, Berlin Gartenbau {X} in EUR, Bank of Oakland {X}). Summary: only **Travis Waldron −81** differs. Why: his QuickBooks invoice 42 has only a subtotal line (a statement charge in Intuit's sample data) and can't be imported; his $81 payment is in ERPNext as an advance.
- **Say:** Every customer, vendor and bank balance is compared; the one difference is an Intuit sample record we can explain.

## K · What's next

*Talk, no clicks. Honest about limits.*

### K1 · Talk

- [ ] **Do:** Roadmap (docs/ROADMAP_ISSUE.md): trial balance and profit-and-loss check; webhooks for an instant pull; the batch API for a faster first import; the inventory decision; sub-customers and sub-accounts; billable expenses; 1099 vendors; budgets (one way); recurring transactions; estimates; purchase orders; attachments; time tracking.
- **Expect:** Each item gets its own issue before work starts. Fix first: #70 and #71.
- **Say:** The core money flows are done; next we add the extras, one by one, each tested like today's.

### K2 · Talk

- [ ] **Do:** Go-live (GO_LIVE_RUNBOOK.md): production Intuit keys; account mapping; first import on a staging copy; reconcile; cut-over day with a freeze, a backup, import, reconcile, then the auto push and pull switched on; a smoke test with the accountant; a signed sign-off sheet. Rollback is planned before the switch-on.
- **Expect:** After go-live: a 10-minute daily check (Sync Dashboard, Last Pull At, balance check, pending pushes).
- **Say:** Go-live is a checklist with a rollback, not a leap.

### K3 · Talk

- [ ] **Do:** What QuickBooks' API can't do: void a bill, vendor credit, credit memo, bill payment or transfer (we delete it, after a comment); void a payment (we set it to $0); make a party with a balance inactive; share a name between a customer and a vendor; transfer between two foreign currencies; record a US sales tax payment; turn multicurrency off.
- **Expect:** Each limit has a documented workaround in the connector.
- **Say:** Where QuickBooks says no, we have a safe workaround and we say so.

## 45-minute demo order

| Time | Cues |
|---|---|
| 3 min | 0.2 result, A1 tour. |
| 4 min | Live: A4, A5. Mention: A2–A3 (done before), A6. |
| 10 min | Live: B1, B2, B4, B6, B8, B9. Mention: B3 (inside B4), B5, B7. |
| 6 min | Live: C1, C2, C4. Mention: C3, C5, C6. |
| 7 min | Live: D1, D2, D3, D4. Mention: D5, D6. |
| 3 min | Live: E1. Mention: E2, E3. |
| 2 min | Live: F1. Mention: F2–F5. |
| 2 min | Live: G1 (enter the invoice before; the payment live). |
| 3 min | Live: I2, I4. Mention: I1, I3, I5. |
| 2 min | Live: J1. |
| 3 min | K, then questions. |

## Short 20-minute version

| Time | Cues |
|---|---|
| 2 min | A1 tour (short). |
| 4 min | A4: customer, item and invoice appear in QuickBooks. B1: tax, discount, freight to the cent. |
| 3 min | B2 payment; B8 cancel and amend. |
| 3 min | C1 bill with write-off; C2 check. |
| 4 min | D1 QuickBooks invoice with tax → ERPNext; D2 payment into a new bank account. |
| 2 min | I2 refused, renamed, Retry; I5 dashboard. |
| 2 min | J1 balance check; one sentence of K. |

## If something goes wrong

| Symptom | Do |
|---|---|
| Token errors, 401, “Not connected to QuickBooks” | Quickbooks Setting > QuickBooks > **Refresh Tokens**, then **Test Connection**. Still failing: **Connect to QuickBooks** again. |
| Nothing new after **Sync now** | Wait 10 seconds and press it again. Check that the record was saved in QuickBooks. |
| “Another pull is already running” | Wait a minute and press again. |
| A pull row is *Failed* | Sync Dashboard: the issue gives the reason. Fix it, then **Retry**. |
| Invoice submitted but not in QuickBooks | Check the Auto Push settings (0.3), or **QuickBooks > Push to QuickBooks** on the document. |
| Payment Entry stays *Pending* | The workers are stopped: start them (0.1), reload, or **Push to QuickBooks**. |
| “… the name is already used by another QuickBooks customer, vendor or employee” | Rename the customer or supplier in ERPNext, then **Retry** (I2). |
| Orange “QuickBooks will refuse this payment” | Cancel, amend with the account the message names, submit again (I3). |
| *Synced with Warning* and “Total check: …” | Compare both documents; fix the wrong one; **Mark Resolved** (I1). On a Journal Entry or a supplier advance it is known issue #71. |
| An invoice was replaced by a `-1` copy after a pull | Known issue #70. Go on with the `-1` copy; balances still match. |
| A credit was applied to another invoice in QuickBooks | QuickBooks **Automatically apply credits** is on: turn it off (0.5). |
| Balance check shows a new mismatch | Read the open documents it lists; see the wiki page Balance check. Don't fix data during the demo. |

More in the wiki page [Troubleshooting](wiki/troubleshooting.md).

## Likely CEO questions

**How fast is the sync?** ERPNext → QuickBooks: on submit, in a few seconds (a background job). QuickBooks → ERPNext: every 5 minutes with auto pull, or at once with Sync now. Instant pull by webhooks is on the roadmap.

**What if QuickBooks is down?** ERPNext keeps working. A push that fails becomes a Sync Issue and is retried automatically; the pull catches up from Last Pull At. Nothing is lost; the Sync Dashboard shows what waits.

**What if someone edits in both?** For a customer, supplier or item field: the system that made the record wins and both versions are kept on a Conflict issue (A6). For a document edited in QuickBooks, ERPNext amends its copy and moves the payments (D3).

**What isn't synced?** Stock quantities (ERPNext owns stock), estimates, purchase orders, attachments, time tracking, budgets, recurring templates, payroll, sub-customers. Payments to employees or shareholders. Exchange gain or loss journals (QuickBooks books its own). The US sales tax payment can't be sent (no API).

**Is it safe for go-live?** Every flow in this guide was run on the sandbox (docs/DEMO_PREP_RESULTS.md); the balance check matches except one explained sample record; automated tests run on a separate test site. Go-live follows a runbook with a backup, a freeze and a rollback. Two known bugs, #70 and #71, are fixed first.

**What's left?** #70 and #71; the roadmap items of part K; and the go-live steps: production keys, mapping, first import on staging, reconcile, sign-off.

## Reset between rehearsals

1. Dry run (changes nothing): `bench --site site1.local execute quickbooks_connector.repairs.demo_reset.run --kwargs "{'run_code': 'P1'}"`. It lists every document of the run in a cancel order that it has proven in ERPNext (cancel, then roll back), the parties, item and accounts to disable, and the open Sync Issues to close. Check that nothing is **Blocked**.
2. Get approval for that plan. Then the real run: the same command with `'dry_run': 0`. Documents made in ERPNext are cancelled and the connector voids or deletes them in QuickBooks; documents made in QuickBooks are deleted there first (invoices voided), then cancelled in ERPNext. Customers, suppliers and the item are Disabled (inactive in QuickBooks); the run's bank account is disabled and inactive in QuickBooks.
3. **Sync now**, then the balance check (`quickbooks_connector.reconcile.run`): only Travis Waldron −81.
4. In this page: **Clear ticks for this run**, and use a new run code next time. QuickBooks keeps inactive names, so a code is never used twice.

Never run the real reset without an approved dry run. Never run it on a client's live company.
