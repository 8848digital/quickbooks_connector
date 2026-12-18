// QuickBooks on the Journal Entry form: push button and sync status.
frappe.ui.form.on("Journal Entry", {
	/**
	 * Add "QuickBooks > Push to QuickBooks" (or Update) and the status indicator.
	 *
	 * @param {Object} frm - The form.
	 * @returns {void}
	 */
	refresh(frm) {
		if (frm.doc.docstatus !== 1 || ["Purchase", "CreditApplication"].includes(frm.doc.quickbooks_entity)) return;
		const label = frm.doc.quickbooks_id && !["Deleted", "Voided in QuickBooks"].includes(frm.doc.quickbooks_sync_status) ? __("Update in QuickBooks") : __("Push to QuickBooks");
		frm.add_custom_button(
			label,
			async () => {
				const r = await frappe.call({
					method: "quickbooks_connector.qb_journal_hooks.push_journal_entry",
					args: { journal_entry: frm.doc.name },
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
			const colour = { Synced: "green", "Synced with Warning": "orange", Pending: "orange", Error: "red", Deleted: "grey", "Voided in QuickBooks": "grey", Skipped: "grey" }[frm.doc.quickbooks_sync_status] || "blue";
			frm.dashboard.add_indicator(__("QuickBooks: {0}", [__(frm.doc.quickbooks_sync_status)]), colour);
		}
	},
});
