frappe.ui.form.on("Quickbooks Setting", {
    onload: function(frm) {
        setup_form_customizations(frm);
        if (frm.doc.is_connected) {
            start_connection_monitor(frm);
        }
    },

    refresh: function(frm) {
        frm.clear_custom_buttons();
        setup_quickbooks_buttons(frm);
        setup_sync_section(frm);
        setup_logs_section(frm);
        update_ui_based_on_connection(frm);
        toggle_environment_fields(frm);
    },

    environment: function(frm) {
        toggle_environment_fields(frm);
    },

    qb_region: function(frm) {
        frm.refresh();
    }
});

// ======================================================
// FORM SETUP FUNCTIONS
// ======================================================

function setup_form_customizations(frm) {
    add_custom_styles();

    if (frm.fields_dict.connection_status) {
        frm.fields_dict.connection_status.df.read_only = 1;
    }

    if (!frm.doc.environment) {
        frm.set_value('environment', 'Production');
    }
}

function setup_quickbooks_buttons(frm) {
    const button_group = __("QuickBooks");

    add_connection_status_indicator(frm);

    if (!frm.doc.is_connected) {
        frm.add_custom_button(
            __("Connect to QuickBooks"),
            function() { connect_to_quickbooks(frm); },
            button_group
        );

        frm.add_custom_button(
            __("Validate Settings"),
            function() { validate_quickbooks_setting(frm); },
            button_group
        );

    } else {
        frm.add_custom_button(
            __("Disconnect QuickBooks"),
            function() { disconnect_quickbooks(frm); },
            button_group
        );

        frm.add_custom_button(
            __("Test Connection"),
            function() { test_quickbooks_connection(frm); },
            button_group
        );

        frm.add_custom_button(
            __("Refresh Tokens"),
            function() { refresh_quickbooks_tokens(frm); },
            button_group
        );

        if (frm.doc.company_name) {
            frm.add_custom_button(
                __("View Company Info"),
                function() { view_company_info(frm); },
                button_group
            );
        }

        if (frm.doc.qb_region === "US") {
            frm.add_custom_button(
                __("Fetch US Tax Codes"),
                function() { fetch_us_tax_codes(frm); },
                button_group
            );
        }
    }
}

function fetch_us_tax_codes(frm) {
    frappe.call({
        method: "quickbooks_connector.core.client.get_us_tax_codes",
        freeze: true,
        freeze_message: __("Fetching tax codes from QuickBooks..."),
        callback: function(r) {
            const codes = (r.message || []).filter(c => c.Active !== false);
            if (!codes.length) {
                frappe.msgprint({ title: __("No Tax Codes"), message: __("No active TaxCodes were returned by QuickBooks."), indicator: "orange" });
                return;
            }
            const options = codes.map(c => ({
                value: String(c.Id),
                label: `${c.Name} (Id ${c.Id})${c.Taxable === false ? " - " + __("non-taxable") : ""}`
            }));
            const dialog = new frappe.ui.Dialog({
                title: __("Select US Sales Tax Code"),
                fields: [{
                    fieldname: "tax_code",
                    fieldtype: "Select",
                    label: __("QuickBooks Tax Code"),
                    options: options,
                    default: frm.doc.us_sales_tax_code || options[0].value,
                    reqd: 1
                }],
                primary_action_label: __("Set"),
                primary_action: function(values) {
                    frm.set_value("us_sales_tax_code", values.tax_code);
                    dialog.hide();
                    frappe.show_alert({ message: __("US Sales Tax Code set. Save the form to keep it."), indicator: "green" });
                }
            });
            dialog.show();
        }
    });
}

function setup_sync_section(frm) {
    const sync_group = __("Sync");
    

    if (frm.doc.is_connected) {

        // SYNC ALL
        frm.add_custom_button(
            __("Sync All"),
            function() { sync_all_data(frm); },
            sync_group
        );

        // SYNC CUSTOMERS
        frm.add_custom_button(
            __("Sync Customers"),
            function() { sync_customers_data(frm); },
            sync_group
        );

        // SYNC SUPPLIERS
        frm.add_custom_button(
            __("Sync Suppliers"),
            function() {
                frappe.call({
                    method: "quickbooks_connector.masters.first_import.sync_suppliers",
                    freeze: true,
                    freeze_message: __("Syncing Suppliers from QuickBooks..."),
                    callback(r) {
                        if (r.message && r.message.success) {
                            frappe.msgprint({ title: __("Sync Successful"), message: r.message.message, indicator: "green" });
                        } else {
                            frappe.msgprint({ title: __("Sync Failed"), message: r.message ? r.message.error : __("Unknown error"), indicator: "red" });
                        }
                    }
                });
            },
            sync_group
        );

        // SYNC ITEMS
        frm.add_custom_button(
            __("Sync Items"),
            function() { sync_items_data(frm); },
            sync_group
        );

        // SYNC ACCOUNTS
        frm.add_custom_button(
            __("Sync Accounts"),
            function() {
                frappe.call({
                    method: "quickbooks_connector.masters.first_import.sync_accounts",
                    freeze: true,
                    freeze_message: __("Syncing accounts from QuickBooks..."),
                    callback: function(r) {
                        if (r.message && r.message.success) {
                            frappe.msgprint({ title: __("Sync Successful"), message: r.message.message, indicator: "green" });
                        } else {
                            frappe.msgprint({ title: __("Sync Failed"), message: r.message ? r.message.error : __("Unknown error"), indicator: "red" });
                        }
                    }
                });
            },
            sync_group
        );

        // SYNC TAX MASTERS (QuickBooks -> ERPNext, background job)
        frm.add_custom_button(
            __("Sync Tax Masters"),
            function() { sync_tax_masters(frm); },
            sync_group
        );

        // SYNC PAYMENTS
        frm.add_custom_button(
            __("Sync Payments"),
            function() { sync_payments_data(frm); },
            sync_group
        );

        // SYNC BILL PAYMENTS
        frm.add_custom_button(
            __("Sync Bill Payments"),
            function() {
                frappe.call({
                    method: "quickbooks_connector.payments.first_import.sync_bill_payments",
                    freeze: true,
                    freeze_message: __("Syncing bill payments from QuickBooks..."),
                    callback: function(r) {
                        if (r.message && r.message.success) {
                            frappe.msgprint({ title: __("Sync Successful"), message: r.message.message, indicator: "green" });
                        } else {
                            frappe.msgprint({ title: __("Sync Failed"), message: r.message ? r.message.error : __("Unknown error"), indicator: "red" });
                        }
                    }
                });
            },
            sync_group
        );

        // SYNC DASHBOARD
        frm.add_custom_button(
            __("Sync Dashboard"),
            function() { frappe.set_route("quickbooks-dashboard"); },
            sync_group
        );

        // PULL INVOICES FROM QUICKBOOKS
        frm.add_custom_button(
            __("Pull from QuickBooks"),
            function() { pull_from_quickbooks(frm); },
            sync_group
        );

        // IMPORT EVERYTHING SINCE THE SYNC START DATE
        frm.add_custom_button(
            __("Import from QuickBooks"),
            function() { import_from_quickbooks(frm); },
            sync_group
        );

        // TWO-WAY MASTER SYNC
        frm.add_custom_button(
            __("Two-way Master Sync"),
            function() { two_way_master_sync(frm); },
            sync_group
        );

        // SYNC STATUS
        frm.add_custom_button(
            __("Sync Status"),
            function() { view_sync_status(frm); },
            sync_group
        );


   

    }
}

function setup_logs_section(frm) {
    frm.add_custom_button("View Sync Logs", () => {
        frappe.set_route("List", "Quickbooks Sync Log", { quickbook_settings: frm.doc.name });
    }, "Logs");

    frm.add_custom_button("Clear Logs", async () => {
        const r = await frappe.call({
            method: "quickbooks_connector.core.sync_log.clear_sync_logs",
            args: { settings_name: frm.doc.name }
        });
        frappe.msgprint(r.message?.message || "Logs cleared");
    }, "Logs");
}

function update_ui_based_on_connection(frm) {
    const status_field = frm.get_field('connection_status');
    if (status_field && status_field.$wrapper) {
        const badge = frm.doc.is_connected ?
            `<span class="indicator green">● Connected</span>` :
            `<span class="indicator red">● Disconnected</span>`;

        status_field.$wrapper.find('.control-value').html(`
            <div style="display: flex; align-items: center; gap: 10px;">
                ${badge}
                ${frm.doc.company_name ? `<strong>${frm.doc.company_name}</strong>` : ''}
            </div>
        `);
    }

    if (frm.doc.is_connected && frm.doc.company_name) {
        frm.set_title(`${frm.doctype}: ${frm.doc.company_name}`);
    }

    frm.toggle_display(['last_sync', 'company_name'], frm.doc.is_connected);
}

function toggle_environment_fields(frm) {
    if (frm.doc.environment === 'Sandbox') {
        frm.toggle_display('api_endpoint_sandbox', true);
        frm.toggle_display('api_endpoint_production', false);
    } else {
        frm.toggle_display('api_endpoint_sandbox', false);
        frm.toggle_display('api_endpoint_production', true);
    }
}

function add_connection_status_indicator(frm) {
    const indicator = frm.doc.is_connected ?
        `<div class="qb-status-indicator connected">
            <span class="indicator green"></span>
            Connected to ${frm.doc.company_name || 'QuickBooks'}
            ${frm.doc.last_sync ? `<br><small>Last sync: ${moment(frm.doc.last_sync).fromNow()}</small>` : ''}
        </div>` :
        `<div class="qb-status-indicator disconnected">
            <span class="indicator red"></span>
            Not connected to QuickBooks
        </div>`;

    if (frm.doc.is_connected) {
        frappe.show_alert({ message: __(`Connected to ${frm.doc.company_name || 'QuickBooks'}`), indicator: 'green' }, 10);
    }

    const $wrapper = $(frm.wrapper);
    const existingIndicator = $wrapper.find('.qb-status-indicator');
    if (existingIndicator.length) {
        existingIndicator.replaceWith(indicator);
    } else {
        $wrapper.find('.form-section:first').before(`<div class="qb-status-section">${indicator}</div>`);
    }
}

// ======================================================
// QUICKBOOKS ACTION FUNCTIONS
// ======================================================

function connect_to_quickbooks(frm) {
    const required_fields = ['client_id', 'client_secret', 'redirect_uri'];
    const missing_fields = [];

    required_fields.forEach(field => {
        if (!frm.doc[field]) {
            missing_fields.push(field.replace(/_/g, ' '));
        }
    });

    if (missing_fields.length > 0) {
        frappe.msgprint({
            title: __("Missing Required Fields"),
            message: __("Please fill in the following fields before connecting:") + "<br><br>" +
                missing_fields.map(field => `• ${field}`).join("<br>"),
            indicator: "orange"
        });
        return;
    }

    frappe.confirm(
        __("<b>Connect to QuickBooks</b><br><br>You will be redirected to QuickBooks to authorize ERPNext access."),
        function() {
            frappe.show_progress(__('Connecting...'), 10, 100, __('Preparing connection'));

            frappe.call({
                method: "quickbooks_connector.core.oauth.get_authorization_url",
                freeze: true,
                freeze_message: __("Generating QuickBooks authorization URL..."),
                callback: function(r) {
                    frappe.hide_progress();

                    if (r.message && r.message.success) {
                        const authWindow = window.open(r.message.authorization_url, 'QuickBooks Auth', 'width=800,height=600,scrollbars=yes');

                        if (!authWindow) {
                            frappe.msgprint({ title: __("Popup Blocked"), message: __("Please allow popups for this site."), indicator: "orange" });
                            return;
                        }

                        const pollTimer = setInterval(function() {
                            if (authWindow.closed) {
                                clearInterval(pollTimer);
                                setTimeout(() => { frm.reload_doc(); }, 1000);
                            }
                        }, 500);

                    } else {
                        frappe.msgprint({
                            title: __("Connection Error"),
                            message: r.message ? (r.message.error || __("Failed to generate authorization URL")) : __("Server error occurred"),
                            indicator: "red"
                        });
                    }
                }
            });
        },
        __("Cancel")
    );
}

function test_quickbooks_connection(frm) {
    frappe.call({
        method: "quickbooks_connector.core.client.test_connection",
        freeze: true,
        freeze_message: __("Testing QuickBooks connection..."),
        callback: function(r) {
            if (r.message && r.message.success) {
                let message = __("Successfully connected to: ") + `<b>${r.message.company_name}</b>`;
                if (r.message.warning) {
                    message += "<br><br>" + __("Warning: ") + frappe.utils.escape_html(r.message.warning);
                }
                frappe.msgprint({
                    title: __("Connection Successful"),
                    message: message,
                    indicator: r.message.warning ? "orange" : "green"
                });
                frm.reload_doc();
            } else {
                frappe.msgprint({ title: __("Connection Failed"), message: r.message ? (r.message.error || __("Unknown error")) : __("Server error"), indicator: "red" });
            }
        }
    });
}

function disconnect_quickbooks(frm) {
    frappe.confirm(
        __("<b>Disconnect QuickBooks</b><br><br>This will remove all connection data and tokens. Are you sure?"),
        function() {
            frappe.call({
                method: "quickbooks_connector.core.oauth.disconnect",
                freeze: true,
                freeze_message: __("Disconnecting from QuickBooks..."),
                callback: function(r) {
                    if (r.message && r.message.success) {
                        frappe.msgprint({ title: __("Disconnected"), message: __("Successfully disconnected from QuickBooks."), indicator: "green" });
                        frm.reload_doc();
                    } else {
                        frappe.msgprint({ title: __("Disconnect Error"), message: r.message ? r.message.error : __("Server error"), indicator: "red" });
                    }
                }
            });
        },
        __("Cancel")
    );
}

function refresh_quickbooks_tokens(frm) {
    frappe.call({
        method: "quickbooks_connector.core.oauth.refresh_tokens",
        freeze: true,
        freeze_message: __("Refreshing QuickBooks tokens..."),
        callback: function(r) {
            if (r.message && r.message.success) {
                frappe.msgprint({ title: __("Tokens Refreshed"), message: __("Tokens refreshed successfully."), indicator: "green" });
                frm.reload_doc();
            } else {
                frappe.msgprint({ title: __("Token Refresh Failed"), message: r.message ? r.message.error : __("Server error"), indicator: "orange" });
            }
        }
    });
}

function validate_quickbooks_setting(frm) {
    const errors = [];

    if (!frm.doc.client_id) errors.push("Client ID is required");
    if (!frm.doc.client_secret) errors.push("Client Secret is required");
    if (!frm.doc.redirect_uri) errors.push("Redirect URI is required");
    if (!frm.doc.authorization_endpoint) errors.push("Authorization Endpoint is required");
    if (!frm.doc.token_endpoint) errors.push("Token Endpoint is required");

    if (frm.doc.environment === 'Sandbox' && !frm.doc.api_endpoint_sandbox) {
        errors.push("Sandbox API Endpoint is required");
    }
    if (frm.doc.environment === 'Production' && !frm.doc.api_endpoint_production) {
        errors.push("Production API Endpoint is required");
    }

    if (errors.length > 0) {
        frappe.msgprint({
            title: __("Validation Failed"),
            message: `<b>${__("Please fix the following issues:")}</b><br><br>` + errors.map(e => `• ${e}`).join("<br>"),
            indicator: "orange"
        });
    } else {
        frappe.msgprint({ title: __("Validation Successful"), message: __("All required settings are properly configured."), indicator: "green" });
    }
}

function view_company_info(frm) {
    frappe.call({
        method: "quickbooks_connector.core.client.get_company_info",
        freeze: true,
        freeze_message: __("Fetching company information..."),
        callback: function(r) {
            if (r.message && r.message.CompanyInfo) {
                const company = r.message.CompanyInfo;
                let message = `
                    <div style="max-height: 400px; overflow-y: auto;">
                        <table class="table table-bordered" style="width: 100%;">
                            <tr><th>Company Name</th><td>${company.CompanyName || 'N/A'}</td></tr>
                            <tr><th>Legal Name</th><td>${company.LegalName || 'N/A'}</td></tr>
                            <tr><th>Country</th><td>${company.Country || 'N/A'}</td></tr>
                            <tr><th>Email</th><td>${company.Email ? company.Email.Address : 'N/A'}</td></tr>
                            <tr><th>Fiscal Year Start</th><td>${company.FiscalYearStartMonth || 'N/A'}</td></tr>
                        </table>
                    </div>
                `;
                frappe.msgprint({ title: __("QuickBooks Company Information"), message: message, indicator: "blue", width: "large" });
            } else {
                frappe.msgprint({ title: __("Error"), message: __("Failed to fetch company information"), indicator: "red" });
            }
        }
    });
}

// ======================================================
// SYNC FUNCTIONS
// ======================================================

function sync_all_data(frm) {
    frappe.confirm(
        __("<b>Sync All Data</b><br><br>This will sync all data types from QuickBooks to ERPNext. Continue?"),
        function() {
            frappe.call({
                method: "quickbooks_connector.masters.first_import.sync_all",
                freeze: true,
                freeze_message: __("Syncing data from QuickBooks..."),
                callback: function(r) { handle_sync_response(frm, r, "Full Sync"); }
            });
        },
        __("Cancel")
    );
}

function sync_customers_data(frm) {
    frappe.confirm(
        __("Sync customers from QuickBooks?"),
        function() {
            frappe.call({
                method: "quickbooks_connector.masters.first_import.sync_customers",
                freeze: true,
                freeze_message: __("Syncing customers..."),
                callback: function(r) { handle_sync_response(frm, r, "Customers Sync"); }
            });
        }
    );
}

function sync_items_data(frm) {
    frappe.confirm(
        __("Sync items from QuickBooks?"),
        function() {
            frappe.call({
                method: "quickbooks_connector.masters.first_import.sync_items",
                freeze: true,
                freeze_message: __("Syncing items..."),
                callback: function(r) { handle_sync_response(frm, r, "Items Sync"); }
            });
        }
    );
}

function sync_payments_data(frm) {
    frappe.confirm(
        __("Sync payments from QuickBooks?"),
        function() {
            frappe.call({
                method: "quickbooks_connector.payments.first_import.sync_payments",
                freeze: true,
                freeze_message: __("Syncing payments..."),
                callback: function(r) { handle_sync_response(frm, r, "Payments Sync"); }
            });
        }
    );
}

function handle_sync_response(frm, r, sync_type) {
    if (r.message && r.message.success) {
        let message = `<b>${sync_type} Completed Successfully</b><br><br>`;
        if (sync_type === "Full Sync" && r.message.results) {
            Object.keys(r.message.results).forEach(key => {
                if (r.message.results[key].success) {
                    message += `• ${key}: ${r.message.results[key].message}<br>`;
                }
            });
        } else if (r.message.message) {
            message += r.message.message;
        }
        frappe.msgprint({ title: __("Sync Successful"), message: message, indicator: "green" });
        frm.reload_doc();
    } else {
        frappe.msgprint({
            title: __("Sync Failed"),
            message: `<b>${sync_type} Failed</b><br><br>` + (r.message ? r.message.error : __("Unknown error")),
            indicator: "red"
        });
    }
}

function view_sync_status(frm) {
    frappe.call({
        method: "quickbooks_connector.core.sync_log.get_sync_status",
        callback: function(r) {
            if (r.message && r.message.success) {
                let message = `
                    <table class="table table-bordered" style="width: 100%;">
                        <tr><th>Connection Status</th><td>${r.message.is_connected ? '<span class="indicator green">Connected</span>' : '<span class="indicator red">Disconnected</span>'}</td></tr>
                        <tr><th>Company Name</th><td>${r.message.company_name || 'N/A'}</td></tr>
                        <tr><th>Realm ID</th><td>${r.message.realm_id || 'N/A'}</td></tr>
                        <tr><th>Last Sync</th><td>${r.message.last_sync ? moment(r.message.last_sync).format('LLL') : 'Never'}</td></tr>
                    </table>
                `;
                frappe.msgprint({ title: __("Sync Status"), message: message, indicator: "blue" });
            }
        }
    });
}

// ======================================================
// UTILITY FUNCTIONS
// ======================================================

function format_address(addr) {
    if (!addr) return '';
    const parts = [];
    if (addr.Line1) parts.push(addr.Line1);
    if (addr.City) parts.push(addr.City);
    if (addr.PostalCode) parts.push(addr.PostalCode);
    if (addr.Country) parts.push(addr.Country);
    return parts.join(', ');
}

function start_connection_monitor(frm) {
    if (window.qbConnectionMonitor) {
        clearInterval(window.qbConnectionMonitor);
    }
    window.qbConnectionMonitor = setInterval(function() {
        if (frm.doc.is_connected && frm.doc.last_sync) {
            const $wrapper = $(frm.wrapper);
            const lastSyncElement = $wrapper.find('.qb-status-indicator small');
            if (lastSyncElement.length) {
                lastSyncElement.text(`Last sync: ${moment(frm.doc.last_sync).fromNow()}`);
            }
        }
    }, 300000);
}

function add_custom_styles() {
    if (document.getElementById('qb-custom-styles')) return;

    const style = document.createElement('style');
    style.id = 'qb-custom-styles';
    style.textContent = `
        .qb-status-indicator { padding: 10px; border-radius: 4px; margin-bottom: 10px; font-size: 13px; }
        .qb-status-indicator.connected { background-color: #e7f7e7; border-left: 4px solid #2CA01C; }
        .qb-status-indicator.disconnected { background-color: #ffeaea; border-left: 4px solid #ff5858; }
        .qb-status-section { margin-bottom: 15px; }
    `;
    document.head.appendChild(style);
}

frappe.ui.form.on("Quickbooks Setting", "before_unload", function(frm) {
    if (window.qbConnectionMonitor) {
        clearInterval(window.qbConnectionMonitor);
        delete window.qbConnectionMonitor;
    }
    const customStyle = document.getElementById('qb-custom-styles');
    if (customStyle) customStyle.remove();
});
function two_way_master_sync(frm) {
    frappe.call({
        method: "quickbooks_connector.masters.first_import.get_master_sync_counts",
        callback: function(r) {
            const c = r.message || {};
            const message = __("Pull customers, vendors and items from QuickBooks, then create the ERPNext ones that are missing in QuickBooks.")
                + "<br><br>" + __("Not yet in QuickBooks: {0} customers, {1} suppliers, {2} items.",
                    [c.Customer || 0, c.Supplier || 0, c.Item || 0])
                + "<br><br>" + __("Same-named records are linked, not duplicated. Runs in the background.");
            frappe.confirm(message, function() {
                frappe.realtime.off("quickbooks_master_sync_done");
                frappe.realtime.on("quickbooks_master_sync_done", function(result) {
                    frappe.realtime.off("quickbooks_master_sync_done");
                    show_master_sync_result(result);
                    frm.reload_doc();
                });
                frappe.call({
                    method: "quickbooks_connector.masters.first_import.two_way_master_sync",
                    callback: function() {
                        frappe.show_alert({ message: __("Two-way master sync started"), indicator: "blue" });
                    }
                });
            });
        }
    });
}

function sync_tax_masters(frm) {
    const message = __("Pull tax agencies, tax rates and tax codes from QuickBooks.")
        + "<br><br>" + __("Each tax rate gets a tax account, each tax code a Sales / Purchase Taxes and Charges Template \"QBO - <tax code>\". Nothing is deleted. Runs in the background.");
    frappe.confirm(message, function() {
        frappe.realtime.off("quickbooks_tax_masters_done");
        frappe.realtime.on("quickbooks_tax_masters_done", function(result) {
            frappe.realtime.off("quickbooks_tax_masters_done");
            show_tax_masters_result(result || {});
        });
        frappe.call({
            method: "quickbooks_connector.tax.masters.start_sync",
            callback: function() {
                frappe.show_alert({ message: __("Tax masters sync started"), indicator: "blue" });
            }
        });
    });
}

function show_tax_masters_result(result) {
    if (result.error) {
        frappe.msgprint({ title: __("Tax Masters Sync Failed"), message: frappe.utils.escape_html(result.error), indicator: "red" });
        return;
    }
    const labels = {
        accounts_created: __("Tax accounts created"),
        accounts_linked: __("Tax accounts linked"),
        accounts_updated: __("Tax accounts updated"),
        templates_created: __("Templates created"),
        templates_updated: __("Templates updated"),
        skipped: __("Skipped"),
    };
    const rows = Object.keys(labels).map((key) => `<tr><td>${labels[key]}</td><td>${result[key] || 0}</td></tr>`);
    frappe.show_alert({ message: __("Tax masters sync finished"), indicator: "green" });
    frappe.msgprint({ title: __("Tax Masters Sync"), message: `<table class="table table-bordered">${rows.join("")}</table>`,
        indicator: "green" });
}

function show_master_sync_result(result) {
    const rows = [];
    Object.entries(result.pull || {}).forEach(([key, res]) => {
        rows.push(`<tr><td>${__("Pull")} ${key}</td><td>${frappe.utils.escape_html(res.success ? res.message : res.error || "")}</td></tr>`);
    });
    const errors = [];
    Object.entries(result.push || {}).forEach(([doctype, res]) => {
        rows.push(`<tr><td>${__("Push")} ${__(doctype)}</td><td>${__("{0} linked / created, {1} failed", [res.synced, res.failed])}</td></tr>`);
        (res.errors || []).forEach((e) => errors.push(`<li><b>${frappe.utils.escape_html(e.name)}</b>: ${frappe.utils.escape_html(e.error)}</li>`));
    });
    let html = `<table class="table table-bordered">${rows.join("")}</table>`;
    if (errors.length) {
        html += `<p>${__("Failed")}:</p><ul>${errors.join("")}</ul>`;
    }
    frappe.msgprint({
        title: __("Two-way Master Sync"),
        message: html,
        indicator: errors.length ? "orange" : "green",
        wide: true
    });
}


function pull_from_quickbooks(frm) {
    frappe.call({
        method: "quickbooks_connector.pull.run.pull_invoices",
        freeze: true,
        freeze_message: __("Pulling invoices, credit memos, bills and vendor credits from QuickBooks..."),
        callback: function(r) {
            const m = r.message || {};
            const esc = frappe.utils.escape_html;
            const row = (label, list) => (list || []).map((x) =>
                `<tr><td>${label}</td><td>${esc(x.doc_number || x.qb_id || "")}</td>` +
                `<td>${esc(x.entity || "")}</td>` +
                `<td>${x.document ? `<a href="/app/${frappe.router.slug(x.doctype || "Sales Invoice")}/${encodeURIComponent(x.document)}">${esc(x.document)}</a>` : ""}</td>` +
                `<td>${esc(x.reason || "")}</td></tr>`).join("");
            const rows = row(__("Created"), m.created_list) + row(__("Updated"), m.updated_list) +
                row(__("Failed"), m.failed_list) + row(__("Skipped"), m.skipped_list);
            frappe.msgprint({
                title: __("Pull from QuickBooks"),
                indicator: m.failed ? "orange" : "green",
                wide: true,
                message: `<p>${__("Created {0}, updated {1}, skipped {2}, failed {3}", [m.created || 0, m.updated || 0, m.skipped || 0, m.failed || 0])}</p>` +
                    (rows ? `<table class="table table-bordered"><tr><th>${__("Result")}</th><th>${__("QB Number")}</th><th>${__("QuickBooks")}</th><th>${__("ERPNext Document")}</th><th>${__("Reason")}</th></tr>${rows}</table>` : "")
            });
            frm.reload_doc();
        }
    });
}


function import_from_quickbooks(frm) {
    if (!frm.doc.sync_start_date) {
        frappe.msgprint(__("Set the Sync Start Date (QuickBooks → ERPNext Pull section) and save first."));
        return;
    }
    frappe.confirm(
        __("Import customers, vendors, items, invoices, credit memos, bills, vendor credits, expenses and payments changed in QuickBooks since {0}? It runs in the background.",
            [frappe.datetime.str_to_user(frm.doc.sync_start_date)]),
        function() {
            frappe.call({
                method: "quickbooks_connector.pull.first_import.start_import",
                callback: function(r) {
                    if (r.message) frappe.show_alert({ message: r.message.message, indicator: "blue" }, 10);
                }
            });
        }
    );
}
