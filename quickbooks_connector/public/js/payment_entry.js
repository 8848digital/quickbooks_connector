frappe.ui.form.on("Payment Entry", {
    refresh(frm) {
        if (frm.doc.docstatus !== 1) return;
        const linked = frm.doc.quickbooks_payment_id || frm.doc.quickbooks_bill_payment_id || frm.doc.quickbooks_journal_id;
        const label = linked && !["Deleted", "Voided in QuickBooks"].includes(frm.doc.quickbooks_sync_status) ? __("Update in QuickBooks") : __("Push to QuickBooks");
        frm.add_custom_button(label, async () => {
            const r = await frappe.call({
                method: "quickbooks_connector.qb_payment_push.push_payment_entry",
                args: { payment_entry: frm.doc.name },
                freeze: true,
                freeze_message: __("Sending to QuickBooks...")
            });
            const res = r.message || {};
            frappe.msgprint({
                title: res.success ? __("QuickBooks") : __("Not sent to QuickBooks"),
                message: res.success ? res.message : (res.error || res.message || __("Failed")),
                indicator: res.success ? "green" : "red"
            });
            frm.reload_doc();
        }, __("QuickBooks"));

        if (frm.doc.quickbooks_sync_status) {
            const colour = { Synced: "green", "Synced with Warning": "orange", Pending: "orange", Error: "red", Voided: "grey", Deleted: "grey", "Voided in QuickBooks": "grey" }[frm.doc.quickbooks_sync_status] || "blue";
            frm.dashboard.add_indicator(__("QuickBooks: {0}", [__(frm.doc.quickbooks_sync_status)]), colour);
        }
    }
});
