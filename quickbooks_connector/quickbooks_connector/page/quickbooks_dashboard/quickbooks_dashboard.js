// QuickBooks Sync Dashboard: open sync issues, sync status and the two
// actions people need most (Retry all failed, Sync now).

frappe.pages["quickbooks-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("QuickBooks Sync Dashboard"), single_column: true });
	const dash = new QuickBooksDashboard(page);
	page.set_primary_action(__("Sync now"), () => dash.sync_now(), "refresh");
	page.set_secondary_action(__("Retry all failed"), () => dash.retry_all());
	page.add_menu_item(__("All Sync Issues"), () => frappe.set_route("List", "QuickBooks Sync Issue"));
	page.add_menu_item(__("Entity Map"), () => frappe.set_route("List", "QuickBooks Entity Map"));
	page.add_menu_item(__("Sync Log"), () => frappe.set_route("List", "Quickbooks Sync Log"));
	page.add_menu_item(__("Quickbooks Setting"), () => dash.open_settings());
	dash.refresh();
	wrapper.dash = dash;
};

frappe.pages["quickbooks-dashboard"].on_page_show = function (wrapper) {
	wrapper.dash && wrapper.dash.refresh();
};

class QuickBooksDashboard {
	constructor(page) {
		this.page = page;
		this.$body = $(`<div class="qb-dash"></div>`).appendTo(page.main);
		this.add_style();
	}

	refresh() {
		frappe.call({ method: "quickbooks_connector.core.issues.get_dashboard_data" }).then((r) => {
			this.data = r.message;
			this.render();
		});
	}

	render() {
		const d = this.data, s = d.settings, esc = frappe.utils.escape_html;
		const when = (v) => (v ? frappe.datetime.prettyDate(v) : __("never"));
		const card = (label, value, tone, hint) => `
			<div class="qb-card ${tone || ""}"><div class="qb-card-value">${value}</div>
			<div class="qb-card-label">${label}</div>${hint ? `<div class="qb-card-hint">${hint}</div>` : ""}</div>`;
		const chips = (obj) => Object.keys(obj).length
			? Object.entries(obj).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<span class="qb-chip">${esc(__(k))} <b>${v}</b></span>`).join("")
			: `<span class="text-muted">${__("None")}</span>`;
		const on_off = (v) => (v ? `<span class="indicator-pill green">${__("On")}</span>` : `<span class="indicator-pill gray">${__("Off")}</span>`);

		const rows = d.issues.map((i) => `
			<tr>
				<td><a href="/app/quickbooks-sync-issue/${encodeURIComponent(i.name)}">${esc(i.name)}</a></td>
				<td><span class="indicator-pill ${i.status === "Partial" ? "orange" : "red"}">${esc(__(i.status || ""))}</span></td>
				<td>${esc(i.direction || "")}<div class="text-muted small">${esc(i.operation || "")}</div></td>
				<td>${esc(i.qbo_entity || "")} ${esc(i.qbo_doc_number || i.qbo_id || "")}</td>
				<td>${i.reference_name ? `<a href="/app/${frappe.router.slug(i.reference_doctype)}/${encodeURIComponent(i.reference_name)}">${esc(i.reference_name)}</a>` : "-"}</td>
				<td class="qb-msg"><div class="small">${esc(i.error_type || "")}</div>${esc((i.message || "").slice(0, 180))}</td>
				<td class="text-right">${i.attempts || 0}</td>
				<td>${i.next_retry_at ? when(i.next_retry_at) : `<span class="text-muted">${__("manual")}</span>`}</td>
				<td class="text-right"><button class="btn btn-xs btn-default" data-retry="${esc(i.name)}">${__("Retry")}</button>
					<button class="btn btn-xs btn-default" data-ignore="${esc(i.name)}">${__("Ignore")}</button></td>
			</tr>`).join("");

		const links = {};
		(d.links || []).forEach((l) => { links[l.qbo_entity] = (links[l.qbo_entity] || 0) + l.count; });

		this.$body.html(`
			<div class="qb-cards">
				${card(__("Open issues"), d.open_total, d.open_total ? "bad" : "good", d.open_total ? __("need attention") : __("all clear"))}
				${card(__("Resolved in 24 h"), d.resolved_24h, "good")}
				${card(__("Last pull"), when(s.last_pull_at), "", s.last_pull_at ? frappe.datetime.str_to_user(s.last_pull_at) : "")}
				${card(__("Next automatic retry"), d.next_retry_at ? when(d.next_retry_at) : "-", "")}
			</div>
			<div class="qb-panels">
				<div class="qb-panel"><h6>${__("Open issues by type")}</h6>${chips(d.by_type)}</div>
				<div class="qb-panel"><h6>${__("Open issues by QuickBooks record")}</h6>${chips(d.by_entity)}</div>
				<div class="qb-panel"><h6>${__("Status")}</h6>
					<div>${__("Connection")}: ${s.connected ? `<span class="indicator-pill green">${__("Connected")}</span>` : `<span class="indicator-pill red">${__("Not connected")}</span>`} ${esc(s.environment || "")}</div>
					<div>${__("Auto pull (5 min)")}: ${on_off(s.enable_auto_pull)} &nbsp; ${__("Auto retry")}: ${on_off(s.auto_retry_failed)}</div>
					<div>${__("Access token valid until")}: ${s.token_expiry ? frappe.datetime.str_to_user(s.token_expiry) : "-"}</div>
				</div>
				<div class="qb-panel"><h6>${__("Linked records")}</h6>${chips(links)}</div>
			</div>
			<div class="qb-panel">
				<h6>${__("Open issues")} ${d.open_total > d.issues.length ? `<span class="text-muted">(${__("latest {0}", [d.issues.length])})</span>` : ""}</h6>
				${d.issues.length ? `<div class="table-responsive"><table class="table table-sm qb-table">
					<thead><tr><th>${__("Issue")}</th><th>${__("Status")}</th><th>${__("Direction")}</th><th>${__("QuickBooks")}</th>
					<th>${__("ERPNext")}</th><th>${__("Reason")}</th><th class="text-right">${__("Tries")}</th><th>${__("Next retry")}</th><th></th></tr></thead>
					<tbody>${rows}</tbody></table></div>`
				: `<div class="qb-empty">${__("No open issues. Everything synced.")}</div>`}
			</div>`);

		this.$body.find("[data-retry]").on("click", (e) => this.act("retry_issue", $(e.currentTarget).data("retry"), __("Retrying...")));
		this.$body.find("[data-ignore]").on("click", (e) => this.act("ignore_issue", $(e.currentTarget).data("ignore"), __("Saving...")));
	}

	act(method, name, label) {
		frappe.call({ method: `quickbooks_connector.core.issues.${method}`, args: { name }, freeze: true, freeze_message: label })
			.then((r) => {
				const m = r.message || {};
				frappe.show_alert({ message: m.message || __("Done"), indicator: m.resolved ? "green" : "orange" });
				this.refresh();
			});
	}

	retry_all() {
		frappe.call({ method: "quickbooks_connector.core.issues.retry_all_failed", freeze: true, freeze_message: __("Retrying failed syncs...") })
			.then((r) => {
				const m = r.message || {};
				frappe.show_alert({ message: __("Retried {0}, resolved {1}", [m.retried || 0, m.resolved || 0]), indicator: "blue" });
				this.refresh();
			});
	}

	sync_now() {
		frappe.call({ method: "quickbooks_connector.pull.run.pull_invoices", freeze: true,
			freeze_message: __("Pulling invoices, credit memos, bills and vendor credits from QuickBooks...") })
			.then((r) => {
				const m = r.message || {};
				frappe.show_alert({ message: m.busy ? __("Another pull is already running")
					: __("Created {0}, updated {1}, skipped {2}, failed {3}", [m.created || 0, m.updated || 0, m.skipped || 0, m.failed || 0]),
					indicator: m.failed ? "orange" : "green" }, 8);
				this.refresh();
			});
	}

	open_settings() {
		const name = this.data && this.data.settings.settings_name;
		name ? frappe.set_route("Form", "Quickbooks Setting", name) : frappe.set_route("List", "Quickbooks Setting");
	}

	add_style() {
		if (document.getElementById("qb-dash-style")) return;
		$(`<style id="qb-dash-style">
			.qb-dash { display: grid; gap: 16px; padding-bottom: 24px; }
			.qb-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
			.qb-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: var(--border-radius-md); padding: 14px 16px; }
			.qb-card-value { font-size: 26px; font-weight: 600; line-height: 1.2; }
			.qb-card-label { color: var(--text-muted); font-size: var(--text-sm); }
			.qb-card-hint { color: var(--text-light); font-size: var(--text-xs); margin-top: 2px; }
			.qb-card.bad .qb-card-value { color: var(--red-500); }
			.qb-card.good .qb-card-value { color: var(--green-600); }
			.qb-panels { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
			.qb-panel { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: var(--border-radius-md); padding: 14px 16px; display: grid; gap: 8px; align-content: start; min-width: 0; }
			.qb-panel h6 { margin: 0; font-weight: 600; }
			.qb-chip { display: inline-block; background: var(--subtle-fg); border-radius: 999px; padding: 2px 10px; margin: 0 6px 6px 0; font-size: var(--text-sm); }
			.qb-table td { vertical-align: top; font-size: var(--text-sm); }
			.qb-msg { max-width: 360px; overflow-wrap: anywhere; }
			.qb-empty { color: var(--text-muted); padding: 12px 0; }
		</style>`).appendTo("head");
	}
}
