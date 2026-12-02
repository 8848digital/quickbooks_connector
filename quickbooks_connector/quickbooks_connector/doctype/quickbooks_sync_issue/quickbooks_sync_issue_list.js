frappe.listview_settings["QuickBooks Sync Issue"] = {
	add_fields: ["resolution", "status"],
	get_indicator(doc) {
		if (doc.resolution === "Resolved") return [__("Resolved"), "green", "resolution,=,Resolved"];
		if (doc.resolution === "Ignored") return [__("Ignored"), "gray", "resolution,=,Ignored"];
		return [__(doc.status || "Open"), doc.status === "Partial" ? "orange" : "red", "resolution,=,Open"];
	},
	filters: [["resolution", "=", "Open"]],
};
