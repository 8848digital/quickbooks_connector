// QuickBooks additions to ERPNext's Purchase Invoice list (see qb_list_common.js).
quickbooks_connector.list.extend("Purchase Invoice", {
	method: "quickbooks_connector.purchases.bulk_push.bulk_push_purchase_invoices",
	arg: "invoice_names",
	party_field: "supplier",
	synced: ["Synced"],
});
