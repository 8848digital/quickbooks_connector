// Copyright (c) 2026, 8848 Digital LLP and contributors
// For license information, please see license.txt

// QuickBooks on the Purchase Order form: push button and sync status.
frappe.ui.form.on("Purchase Order", {
	/**
	 * Add "QuickBooks > Push to QuickBooks" (or Update) and the status indicator.
	 *
	 * @param {Object} frm - The form.
	 * @returns {void}
	 */
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		const in_quickbooks = frm.doc.quickbooks_id && frm.doc.quickbooks_sync_status !== "Deleted";
		frm.add_custom_button(
			in_quickbooks ? __("Update in QuickBooks") : __("Push to QuickBooks"),
			async () => {
				const r = await frappe.call({
					method: "quickbooks_connector.qb_purchase_order_hooks.push_purchase_order",
					args: { purchase_order: frm.doc.name },
					freeze: true,
					freeze_message: __("Sending to QuickBooks..."),
				});
				const res = r.message || {};
				frappe.msgprint({
					title: res.success ? __("QuickBooks") : __("Not sent to QuickBooks"),
					message: frappe.utils.escape_html(res.success ? res.message : res.error || res.message || __("Failed")),
					indicator: res.success ? "green" : "red",
				});
				frm.reload_doc();
			},
			__("QuickBooks")
		);
		if (frm.doc.quickbooks_sync_status) {
			const colour = { Synced: "green", "Synced with Warning": "orange", Pending: "orange", Error: "red", Skipped: "grey", Closed: "grey", Deleted: "grey" }[frm.doc.quickbooks_sync_status] || "blue";
			const status = frm.doc.quickbooks_po_status ? ` (${__(frm.doc.quickbooks_po_status)})` : "";
			frm.dashboard.add_indicator(__("QuickBooks: {0}", [__(frm.doc.quickbooks_sync_status) + status]), colour);
		}
	},
});
