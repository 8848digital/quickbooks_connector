<!-- Copyright (c) 2026, 8848 Digital LLP and contributors -->
<!-- For license information, please see license.txt -->

# QuickBooks Connector for ERPNext

Keeps ERPNext and QuickBooks Online in sync, both ways.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](license.txt)
[![Frappe v15](https://img.shields.io/badge/Frappe-v15-blue.svg)](https://github.com/frappe/frappe/tree/version-15)
[![ERPNext v15](https://img.shields.io/badge/ERPNext-v15-blue.svg)](https://github.com/frappe/erpnext/tree/version-15)

## What it does

Your team can work in ERPNext and your accountant in QuickBooks, and both see the same customers, invoices, bills, payments and balances. A document you submit, amend or cancel in ERPNext is sent to QuickBooks. A record created, edited, voided or deleted in QuickBooks is brought into ERPNext. When something can't sync, it shows on a dashboard with a plain reason and is retried automatically.

## What syncs

| Record | ERPNext → QuickBooks | QuickBooks → ERPNext |
|---|:---:|:---:|
| Customers, suppliers (vendors), items | ✅ | ✅ |
| Accounts | ✅ | ✅ |
| Payment terms | ✅ | ✅ |
| Tax codes and tax rates (US) | — | ✅ |
| Sales invoices and credit notes | ✅ | ✅ |
| Paid (POS) sales invoices ↔ sales receipts | ✅ | ✅ |
| Purchase invoices and debit notes ↔ bills and vendor credits | ✅ | ✅ |
| Paid purchase invoices ↔ expenses, checks, card charges | ✅ | ✅ |
| Customer payments and bill payments | ✅ | ✅ |
| Advances | ✅ | ✅ |
| Payment reconciliation (linking payments and credits to invoices) | ✅ | ✅ |
| Journal entries | ✅ | ✅ |
| Bank deposits | — | ✅ |
| Transfers between bank, cash and card accounts | ✅ | ✅ |
| Refunds to customers and from suppliers | ✅ | ✅ |
| Credit card payments | — | ✅ |
| Sales tax payments | — | ✅ |
| Classes and locations (optional) | ✅ | ✅ |

Details for every record: [Overview](docs/wiki/overview.md).

## Key features

- **US companies.** Built and tested for US companies, including US sales tax and QuickBooks Automated Sales Tax. UK VAT is supported from the original connector; the newer features are not fully tested for UK.
- **Multi-currency.** Foreign-currency invoices, bills, payments and journals keep their currency and exchange rate.
- **Edits, voids and deletes are followed** in both directions. A change to the amounts in QuickBooks cancels the ERPNext document and creates an amended one.
- **Conflicts handled.** When a customer, supplier or item changes in both systems, the system that created it wins, and both versions are kept for review.
- **Total check.** After every push, the QuickBooks total is compared with the ERPNext total. A difference shows **Synced with Warning**.
- **Sync Dashboard and Sync Issues.** Every failure is listed with a plain reason and retried automatically. You can also retry or ignore it by hand.
- **Balance check.** One command compares customer, vendor and bank balances in both systems.
- **First import.** Brings existing QuickBooks accounts, customers, vendors, items and documents into ERPNext from a start date.

## Requirements

| What | Version / notes |
|---|---|
| Frappe Framework and ERPNext | v15 |
| QuickBooks Online | A US company: built and tested. A UK company: VAT is supported from the original connector; the newer features are not fully tested for UK. Classes and locations need a plan that has them (Plus or Advanced). |
| Intuit developer app | A free app at [developer.intuit.com](https://developer.intuit.com/) for **QuickBooks Online Accounting**, with its Client ID and Client Secret. |
| Bench services | Background workers and the scheduler must run: payments, auto pull, retries and token refresh run in the background. |

## Installation

```bash
cd ~/frappe-bench
bench get-app https://github.com/8848digital/quickbooks_connector
bench --site <your-site> install-app quickbooks_connector
bench --site <your-site> migrate
bench restart
```

After the install, the **QuickBooks Integration** workspace is in the sidebar.

## Quick start

1. **Create the Intuit app.** In the Intuit developer portal, add this redirect URI:
   `https://<your-site>/api/method/quickbooks_connector.api.oauth_callback`
2. **Fill in Quickbooks Setting.** Enter the Client ID, Client Secret and the same redirect URI. Select the **Environment** (Sandbox or Production), the ERPNext **Company** and the **QuickBooks Region** (US or UK). Save.
3. **Connect.** Click **QuickBooks > Connect to QuickBooks**, sign in to QuickBooks and pick the company. Then click **QuickBooks > Test Connection**.
4. **Import accounts and masters.** Click **Sync > Sync Accounts**, then **Sync > Two-way Master Sync**.
5. **Map the accounts payments use.** In the **Account Links** table, link each ERPNext bank, cash or card account to its QuickBooks account when the names differ.
6. **Choose what runs automatically.** Tick the auto push switches (sales invoices, purchase invoices, payments), **Enable Auto Pull** and **Retry Failed Syncs Automatically**.
7. **First import.** Set **Sync Start Date**, click **Sync > Import from QuickBooks**, then open **Sync > Sync Dashboard** and handle any open issues.

Step by step, with the expected result of each step: [Installation and connecting](docs/wiki/installation-and-connecting.md) and [Initial setup and first import](docs/wiki/initial-setup-and-first-import.md). For a real company, follow the [go-live runbook](docs/GO_LIVE_RUNBOOK.md).

## How it works

- **Push.** Invoices and bills are sent when you submit them, or with **Push to QuickBooks** (one or many). Payments are sent in the background.
- **Pull.** Records created or changed in QuickBooks are brought in every 5 minutes, or when you click **Pull from QuickBooks**.
- **No loops.** A pulled document is never sent back, and a sent record is never pulled back as a new document.
- **Every failure becomes a Sync Issue,** with the reason and the time of the next automatic retry.

## Limitations

- **What QuickBooks doesn't allow.** Bills, vendor credits, credit memos, bill payments and transfers can't be voided, so cancelling in ERPNext deletes them in QuickBooks (a comment records what they were). A transfer between two different foreign currencies is refused.
- **Stock stays in ERPNext.** Stock quantities, cost of goods sold and inventory value are not synced.
- **One company each.** One ERPNext company syncs with one QuickBooks company.
- **UK region.** Discount, freight and other charges, rounding and write-off lines are not sent yet. The document still syncs, and the total check marks it **Synced with Warning**.
- **Payments into a non-bank account.** A QuickBooks payment deposited to an account that is not a bank, cash or card account is not synced. A Sync Issue asks you to correct the account in QuickBooks; the next pull then brings it in.
- **Deleted or voided in QuickBooks.** A document created in ERPNext and deleted or voided in QuickBooks is kept and flagged for review (a Sync Issue), not cancelled; **Push to QuickBooks** sends it again as a new QuickBooks record. You can change this in Quickbooks Setting (**When a document made in ERPNext is deleted or voided in QuickBooks**). A document created in QuickBooks and deleted or voided there is cancelled in ERPNext.
- **Not supported yet.** Paid (POS) returns, a write-off on a paid sales invoice, paid debit notes, merged records, sub-customers and sub-accounts. Each one opens a "Not supported yet" Sync Issue.
- **No instant updates.** The pull runs every 5 minutes; QuickBooks webhooks are not used yet.

Full list, and the QuickBooks settings we recommend: [Limitations and roadmap](docs/wiki/limitations-and-roadmap.md).

## Documentation

| Guide | For |
|---|---|
| [User guide](docs/wiki/overview.md) (`docs/wiki/`) | Everyone: what syncs, each document type, settings, monitoring |
| [Sync Dashboard and Sync Issues](docs/wiki/sync-dashboard-and-sync-issues.md) | Daily checks and fixing failed syncs |
| [Balance check](docs/wiki/balance-check.md) | Comparing balances in both systems |
| [Troubleshooting](docs/wiki/troubleshooting.md) | Common problems and their fixes |
| [Go-live runbook](docs/GO_LIVE_RUNBOOK.md) | Connecting a real company: checklist, cut-over and rollback |
| [Demo practice guide](docs/DEMO_PRACTICE_GUIDE.md) ([HTML run sheet](docs/DEMO_PRACTICE_GUIDE.html)) | Rehearsing and giving the demo; reset between runs with `quickbooks_connector.repairs.demo_reset` |
| [Developer reference](docs/wiki/developer-reference.md) | Modules, hooks, scheduled jobs, DocTypes and tests |
| [Changelog](docs/wiki/changelog.md) | What changed, version by version |

The user guide can also be published to a Frappe Wiki site (Wiki app v3):

```bash
bench --site <wiki-site> execute quickbooks_connector.docs_tools.publish_wiki.run
```

## Development

Run the tests on a test site only, never on a working site. The tests refuse to run on a site that is not marked as a test site, and QuickBooks is mocked, so nothing is sent to Intuit.

```bash
bench new-site qbtest.local --install-app erpnext --install-app quickbooks_connector
bench --site qbtest.local set-config allow_tests true
bench --site qbtest.local set-config quickbooks_test_site 1
bench --site qbtest.local set-config pause_scheduler 1
bench --site qbtest.local run-tests --app quickbooks_connector
```

Every change starts from a GitHub issue: one branch and one pull request per issue, `Closes #<issue>` in the pull request, `Refs #<issue>` and [Conventional Commits](https://www.conventionalcommits.org/) in each commit. Coding and project rules: [CLAUDE.md](CLAUDE.md).

## License and credits

MIT. See [license.txt](license.txt).

This project is a fork of [Zikpro/quickbooks_connector](https://github.com/Zikpro/quickbooks_connector), the original QuickBooks Online connector for ERPNext by Zikpro Technologies. It is maintained by 8848 Digital.
