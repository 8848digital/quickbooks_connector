// Shared by the Sales Invoice and Purchase Invoice list scripts (loaded
// before them through doctype_list_js): the QuickBooks indicator and the
// "Push to QuickBooks" bulk action. ERPNext's own list settings are extended,
// never replaced, so its Paid / Unpaid / Overdue indicators stay.
frappe.provide("quickbooks_connector.list");

/**
 * Add the QuickBooks indicator and bulk push to a doctype's list settings.
 *
 * @param {string} doctype - "Sales Invoice" or "Purchase Invoice".
 * @param {Object} opts - method (bulk push method), arg (its argument name),
 *     party_field (shown in the confirm dialog), synced (statuses that count
 *     as already in QuickBooks).
 * @returns {void}
 */
quickbooks_connector.list.extend = function (doctype, opts) {
	const settings = (frappe.listview_settings[doctype] = frappe.listview_settings[doctype] || {});
	settings.add_fields = (settings.add_fields || []).concat(["quickbooks_sync_status", opts.party_field]);

	const erpnext_indicator = settings.get_indicator;
	settings.get_indicator = function (doc) {
		return quickbooks_connector.list.indicator(doc) || (erpnext_indicator ? erpnext_indicator(doc) : undefined);
	};

	const erpnext_onload = settings.onload;
	settings.onload = function (listview) {
		if (erpnext_onload) erpnext_onload(listview);
		listview.page.add_action_item(__("Push to QuickBooks"), () =>
			quickbooks_connector.list.push_selected(listview, doctype, opts)
		);
	};
};

/**
 * The QuickBooks indicator of a list row, only for a problem: a failed push
 * or a US tax warning. Everything else keeps ERPNext's status.
 *
 * @param {Object} doc - The list row.
 * @returns {Array|null} [label, colour, filter] or null.
 */
quickbooks_connector.list.indicator = function (doc) {
	if (doc.docstatus === 1 && doc.quickbooks_sync_status === "Error") {
		return [__("Sync Error"), "red", "quickbooks_sync_status,=,Error"];
	}
	if (doc.quickbooks_sync_status === "Synced with Warning") {
		return [__("QB Tax Warning"), "orange", "quickbooks_sync_status,=,Synced with Warning"];
	}
	return null;
};

/**
 * Push the selected submitted documents that are not in QuickBooks yet. With
 * nothing selected, offer every such document.
 *
 * @param {Object} listview - The list view.
 * @param {string} doctype - The list's doctype.
 * @param {Object} opts - As for extend().
 * @returns {void}
 */
quickbooks_connector.list.push_selected = function (listview, doctype, opts) {
	const selected = listview.get_checked_items();
	const unsynced = selected.filter((doc) => doc.docstatus === 1 && !opts.synced.includes(doc.quickbooks_sync_status));
	if (selected.length && !unsynced.length) {
		frappe.msgprint({ title: __("Already Synced"), message: __("All selected documents are already in QuickBooks."), indicator: "blue" });
		return;
	}
	if (unsynced.length) {
		quickbooks_connector.list.confirm_push(listview, unsynced, opts);
		return;
	}
	frappe.db
		.get_list(doctype, {
			filters: [
				["docstatus", "=", 1],
				["quickbooks_sync_status", "not in", opts.synced],
			],
			fields: ["name", opts.party_field],
			limit: 1000,
		})
		.then((rows) => {
			if (rows.length) {
				quickbooks_connector.list.confirm_push(listview, rows, opts);
			} else {
				frappe.msgprint({ title: __("Nothing to Sync"), message: __("No unsynced documents found."), indicator: "blue" });
			}
		});
};

/**
 * Ask, then push the documents and show the counts.
 *
 * @param {Object} listview - The list view.
 * @param {Array<Object>} rows - Rows with name and the party field.
 * @param {Object} opts - As for extend().
 * @returns {void}
 */
quickbooks_connector.list.confirm_push = function (listview, rows, opts) {
	const esc = frappe.utils.escape_html;
	const shown = rows
		.slice(0, 10)
		.map((row) => `• ${esc(row.name)}${row[opts.party_field] ? ` (${esc(row[opts.party_field])})` : ""}`)
		.join("<br>");
	const more = rows.length > 10 ? `<br>${__("... and {0} more", [rows.length - 10])}` : "";
	frappe.confirm(
		`<b>${__("Push {0} document(s) to QuickBooks?", [rows.length])}</b><br><br>` +
			`<div style="max-height: 200px; overflow-y: auto; margin: 10px 0;">${shown}${more}</div>`,
		() =>
			frappe.call({
				method: opts.method,
				args: { [opts.arg]: rows.map((row) => row.name) },
				freeze: true,
				freeze_message: __("Pushing to QuickBooks..."),
				callback: (r) => {
					quickbooks_connector.list.show_result(r.message || {});
					listview.refresh();
				},
			})
	);
};

/**
 * Show the result of a bulk push. The count of pushed documents is
 * "synced"; "success" is only true / false.
 *
 * @param {Object} result - The bulk push method's return value.
 * @returns {void}
 */
quickbooks_connector.list.show_result = function (result) {
	if (result.success === false) {
		frappe.msgprint({ title: __("Bulk Push Failed"), message: frappe.utils.escape_html(result.error || ""), indicator: "red" });
		return;
	}
	frappe.msgprint({
		title: __("Bulk Push Completed"),
		indicator: result.failed > 0 ? "orange" : "green",
		message: __("Pushed: {0}, skipped: {1}, failed: {2}", [result.synced || 0, result.skipped || 0, result.failed || 0]),
	});
};
