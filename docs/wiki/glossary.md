# Glossary

The words this guide uses for the connector, in plain terms.

| Term | Meaning |
|---|---|
| **Push** | Sending a record from ERPNext to QuickBooks. |
| **Pull** | Bringing a record from QuickBooks into ERPNext. Runs on **Pull from QuickBooks**, or every 5 minutes when auto pull is on. |
| **Entity Map** | The list of links: which ERPNext document belongs to which QuickBooks record (**QuickBooks Entity Map**, one row per link). The connector reads it to update the right record instead of making a second one. |
| **SyncToken** | QuickBooks' version number for a record. It goes up every time the record changes. The connector keeps the number it last saw, so it can tell "edited in QuickBooks" from "the record we just sent" ("own push from ERPNext (same SyncToken)" in a pull result). |
| **$0 link** | A QuickBooks payment of $0 that only connects records: a credit (credit memo, vendor credit, an advance journal or another journal entry) to the invoice or bill it pays. No money moves. See [How the $0 bill payment works](zero-dollar-bill-payment.md). |
| **Sync Issue** | A record that could not sync, with the reason, the retry schedule and the buttons **Retry**, **Mark Resolved** and **Ignore** (**QuickBooks Sync Issue**). |
| **Sync Log** | The history of every call to QuickBooks (**Quickbooks Sync Log**). |
| **Synced with Warning** | The record is in QuickBooks, but its sales tax or its total differs from ERPNext. The Sync Issue or the **QuickBooks Sync Error** field gives both amounts. |
| **Total check** | After every push, the total QuickBooks saved is compared with the ERPNext total, to the cent. |
| **Account Link** | A row in Quickbooks Setting that says which QuickBooks account an ERPNext account uses. |
| **ERPNext charge item** | A QuickBooks service item **ERPNext charge - <account>** the connector makes for freight, other charges and rounding on invoices, because a QuickBooks invoice line needs an item. |
| **Undeposited Funds** | The QuickBooks account for money received but not yet deposited. ERPNext's *Cash* account uses it. |
| **Not supported yet** | A Sync Issue for a case the connector can't send yet. Nothing was sent; enter it in QuickBooks by hand or wait for the feature. See [Limitations and roadmap](limitations-and-roadmap.md). |

## Related topics

- [Overview](overview.md)
- [How the $0 bill payment works](zero-dollar-bill-payment.md)
- [Sync Dashboard and Sync Issues](sync-dashboard-and-sync-issues.md)
