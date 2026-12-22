// Copyright (c) 2026, 8848 Digital LLP and contributors
// For license information, please see license.txt

frappe.query_reports["QuickBooks Trial Balance Check"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "kind",
			label: __("Check"),
			fieldtype: "Select",
			options: ["Trial Balance", "Profit and Loss"],
			default: "Trial Balance",
		},
		{
			fieldname: "as_of",
			label: __("As of (Trial Balance)"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			depends_on: "eval:doc.kind == 'Trial Balance'",
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			description: __("Profit and Loss start; for the Trial Balance, where the document list starts (fiscal year start when empty)."),
		},
		{
			fieldname: "to_date",
			label: __("To Date (Profit and Loss)"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			depends_on: "eval:doc.kind == 'Profit and Loss'",
		},
		{
			fieldname: "show_zero",
			label: __("Include Zero Rows"),
			fieldtype: "Check",
			default: 0,
		},
		{
			fieldname: "show_documents",
			label: __("Show Documents of Differences"),
			fieldtype: "Check",
			default: 1,
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "status" && data) {
			const colour = data.status === "✓" ? "green" : "red";
			value = `<span style="color: var(--${colour}-600)">${value}</span>`;
		}
		return value;
	},
};
