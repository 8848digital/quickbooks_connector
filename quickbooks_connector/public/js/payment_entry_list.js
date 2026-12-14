frappe.listview_settings["Payment Entry"] = frappe.listview_settings["Payment Entry"] || {};
(function (settings) {
    const add_fields = settings.add_fields || [];
    settings.add_fields = add_fields.concat(["quickbooks_sync_status"]);
    const previous_onload = settings.onload;
    settings.onload = function (listview) {
        if (previous_onload) previous_onload(listview);
        listview.page.add_action_item(__("Push to QuickBooks"), () => {
            const names = listview.get_checked_items()
                .filter(d => d.docstatus === 1)
                .map(d => d.name);
            if (!names.length) {
                frappe.msgprint(__("Select submitted Payment Entries."));
                return;
            }
            frappe.call({
                method: "quickbooks_connector.qb_payment_push.bulk_push_payment_entries",
                args: { names: names },
                freeze: true,
                freeze_message: __("Sending {0} Payment Entries to QuickBooks...", [names.length]),
                callback(r) {
                    const s = r.message || {};
                    if (s.queued) {
                        frappe.msgprint(__("{0} Payment Entries are being sent in the background. Results: Sync Dashboard.", [s.count]));
                    } else {
                        let msg = __("Sent: {0}, skipped: {1}, failed: {2}", [s.pushed, s.skipped, s.failed]);
                        (s.errors || []).forEach(e => { msg += `<br>${e.name}: ${frappe.utils.escape_html(e.error)}`; });
                        frappe.msgprint({ title: __("QuickBooks"), message: msg, indicator: s.failed ? "orange" : "green" });
                    }
                    listview.refresh();
                }
            });
        });
    };
})(frappe.listview_settings["Payment Entry"]);
