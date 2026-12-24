// QuickBooks additions to ERPNext's Sales Invoice list (see qb_list_common.js).
quickbooks_connector.list.extend("Sales Invoice", {
	method: "quickbooks_connector.sales.bulk_push.bulk_push_sales_invoices",
	arg: "invoice_names",
	party_field: "customer_name",
	synced: ["Synced", "Synced with Warning"],
});
