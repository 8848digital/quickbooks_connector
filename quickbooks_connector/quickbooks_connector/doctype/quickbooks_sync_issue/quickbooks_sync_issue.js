// QuickBooks Sync Issue: Retry, Resolve, Ignore, open the ERPNext document
// or the QuickBooks record.

frappe.ui.form.on("QuickBooks Sync Issue", {
	refresh(frm) {
		const call = (method, label) => frappe.call({
			method: `quickbooks_connector.core.issues.${method}`,
			args: { name: frm.doc.name },
			freeze: true,
			freeze_message: label,
			callback: (r) => {
				const m = r.message || {};
				if (m.message) {
					frappe.show_alert({ message: m.message, indicator: m.resolved ? "green" : "orange" });
				}
				frm.reload_doc();
			},
		});

		if (frm.doc.resolution === "Open") {
			frm.add_custom_button(__("Retry"), () => call("retry_issue", __("Retrying...")));
			frm.add_custom_button(__("Mark Resolved"), () => call("mark_resolved", __("Saving...")), __("Actions"));
			frm.add_custom_button(__("Ignore"), () => call("ignore_issue", __("Saving...")), __("Actions"));
		}
		if (frm.doc.reference_doctype && frm.doc.reference_name) {
			frm.add_custom_button(__("Open ERPNext Document"),
				() => frappe.set_route("Form", frm.doc.reference_doctype, frm.doc.reference_name), __("View"));
		}
		if (frm.doc.qbo_id) {
			frm.add_custom_button(__("View in QuickBooks"), () => {
				frappe.call({
					method: "quickbooks_connector.core.issues.quickbooks_url",
					args: { name: frm.doc.name },
					callback: (r) => r.message && window.open(r.message, "_blank"),
				});
			}, __("View"));
		}
		const colour = { Open: frm.doc.status === "Partial" ? "orange" : "red", Resolved: "green", Ignored: "gray" };
		frm.page.set_indicator(__(frm.doc.resolution), colour[frm.doc.resolution] || "gray");
	},
});
