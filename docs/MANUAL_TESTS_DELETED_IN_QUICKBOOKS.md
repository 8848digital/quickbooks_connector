<!-- Copyright (c) 2026, 8848 Digital LLP and contributors. For license information, please see license.txt -->

# Manual tests: documents deleted in QuickBooks (#20)

These tests check what happens when a document made in ERPNext is deleted
in QuickBooks, and how **Push to QuickBooks** sends it again. Run them on
`site1.local` with the QuickBooks sandbox connected. The full run takes
about 30 minutes.

"QBO" means the QuickBooks sandbox. "Pull" means: open **Quickbooks
Setting** and click **Pull from QuickBooks** (or wait for the 5-minute
auto pull). To delete a record in QBO, open it and click **More >
Delete** (for a payment: **More > Delete** at the bottom of the form).

## 0. Prepare

1. Run `bench --site site1.local migrate` once after the update (version 0.4.0).
2. In **Quickbooks Setting**, section *QuickBooks → ERPNext Pull*, check
   that **When a document made in ERPNext is deleted in QuickBooks** is
   **Keep and flag**.
3. Keep **Auto Push Sales Invoice** and **Auto Push Payment Entry on
   Submit** ticked.
4. Pick a suffix, for example `X = 1712`. Create customer **Del C 1712**
   and supplier **Del S 1712**. Use the item **Pest Control**.

---

## 1. Sales Invoice deleted in QBO

**Example:** a $100 invoice.

1. New **Sales Invoice** for Del C 1712, Pest Control 1 × $100. Submit.
   Wait until the QuickBooks section shows a QuickBooks ID, for example
   **997**.
2. In **QBO**, delete Invoice 997. Pull.
3. **Expected in ERPNext:**
   - The invoice is still **submitted**. QuickBooks Sync Status **Deleted**.
   - Comment: "QuickBooks Invoice 997 was deleted in QuickBooks. This Sales
     Invoice was made in ERPNext, so it is kept. Cancel it here, or click
     Push to QuickBooks to send it again."
   - **QuickBooks Sync Issue**: Error Type **Deleted in QuickBooks**,
     status **Partial**, resolution **Open**, **Next Retry At** empty.
4. Pull again. **Expected:** nothing changes (the invoice is not
   cancelled by the second pull).
5. On the invoice, click **QuickBooks > Push to QuickBooks**.
6. **Expected:**
   - ERPNext: status **Synced**, a new QuickBooks ID (for example **998**),
     comment "QuickBooks Invoice 997 was deleted in QuickBooks; sent again
     as Invoice 998.". The Sync Issue is **Resolved**.
   - QBO: Invoice 998 for Del C 1712, $100.

---

## 2. Customer payment deleted in QBO

**Example:** $40 received on the invoice from test 1.

1. New **Payment Entry**: Receive from Del C 1712, Paid To
   `Checking - UTC`, $40, allocated to the invoice from test 1. Submit.
   Wait for the QuickBooks Payment ID, for example **999**.
2. In **QBO**, delete Payment 999. Pull.
3. **Expected:** the Payment Entry stays submitted, status **Deleted**,
   the comment and an open Sync Issue **Deleted in QuickBooks**.
4. Click **QuickBooks > Push to QuickBooks**.
5. **Expected:**
   - ERPNext: **Synced**, new Payment ID (for example **1000**), comment
     "QuickBooks Payment 999 was deleted in QuickBooks; sent again as
     Payment 1000.", Sync Issue **Resolved**.
   - QBO: Payment 1000, $40, applied to Invoice 998. The invoice balance is
     $60.

---

## 3. Supplier advance deleted in QBO

**Example:** $30 paid to the supplier with no bill.

1. New **Payment Entry**: Pay to Del S 1712, Paid From `Checking - UTC`,
   $30, no references. Submit.
   - **Expected:** QuickBooks Entity **JournalEntry**, for example **1001**
     (Dr Accounts Payable for Del S 1712, Cr Checking).
2. In **QBO**, delete JournalEntry 1001. Pull.
3. **Expected:** status **Deleted**, the comment, an open Sync Issue.
   (Before this fix, the Payment Entry stayed **Synced**.)
4. Click **QuickBooks > Push to QuickBooks**.
5. **Expected:**
   - ERPNext: **Synced**, new JournalEntry ID (for example **1002**),
     comment "…sent again as JournalEntry 1002.", Sync Issue **Resolved**.
     No "Supplier advance … is not allocated" message.
   - QBO: JournalEntry 1002: Dr Accounts Payable (Del S 1712) $30, Cr
     Checking $30.

---

## 4. Flagged document cancelled in ERPNext

**Example:** a $5 invoice.

1. Make and submit a $5 Sales Invoice for Del C 1712. Wait for its
   QuickBooks ID.
2. Delete it in **QBO**. Pull. The invoice is flagged (status **Deleted**).
3. **Cancel** the invoice in ERPNext.
4. **Expected:** the invoice is cancelled; its Sync Issue **Deleted in
   QuickBooks** is **Resolved**. No new Sync Issue "Could not remove
   QuickBooks Invoice…" (the record is already gone).

---

## 5. Setting "Cancel in ERPNext"

**Example:** a $20 supplier advance and a $10 invoice.

1. In **Quickbooks Setting**, set **When a document made in ERPNext is
   deleted in QuickBooks** to **Cancel in ERPNext**. Save.
2. Make and submit a $20 supplier advance (as in test 3) and a $10 Sales
   Invoice for Del C 1712. Wait for both QuickBooks IDs.
3. In **QBO**, delete both records. Pull.
4. **Expected:**
   - The Payment Entry is **cancelled**, status **Deleted**, comment
     "Cancelled because QuickBooks JournalEntry … was deleted in
     QuickBooks."
   - The Sales Invoice is **cancelled**, comment "Cancelled because the
     invoice was deleted in QuickBooks (Id …)."
   - No Sync Issue.
5. Set the setting back to **Keep and flag**. Save.

---

## Result sheet

| Test | Pass / Fail | ERPNext names | QBO IDs (old → new) | Notes |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |

## Clean up

1. Cancel the Payment Entries from tests 2 and 3, then the invoice from
   test 1. The normal cancel removes their QBO records (the payment is set
   to $0, the invoice is voided, the journal is deleted).
2. Pull, then check that no Sync Issue for these documents is open.
