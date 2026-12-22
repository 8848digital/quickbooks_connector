// Copyright (c) 2026, 8848 Digital LLP and contributors
// For license information, please see license.txt

// QuickBooks additions to ERPNext's Purchase Order list (see qb_list_common.js).
quickbooks_connector.list.extend("Purchase Order", {
	method: "quickbooks_connector.qb_purchase_order_hooks.bulk_push_purchase_orders",
	arg: "purchase_orders",
	party_field: "supplier",
	synced: ["Synced", "Synced with Warning", "Closed"],
});
