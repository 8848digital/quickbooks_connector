app_name = "quickbooks_connector"
app_title = "Quickbooks Connector"
app_publisher = "Zikpro Technologies"
app_description = "Seamlessly integrate QuickBooks Online with ERPNext. Sync customers, suppliers, items, invoices and payments with UK VAT and US sales tax support."
required_apps = ["frappe/erpnext"]
app_email = "shoaibshah1255@gmail.com"
app_license = "mit"


# Includes in <head>
# ------------------

fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "in", [
                "Customer", "Supplier", "Item", "Account",
                "Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry", "Purchase Order"
            ]],
            ["fieldname", "like", "quickbooks_%"]
        ]
    }
]

# `bench --site <site> 8848-export-fixtures` (8848 skills setup). Same filter as
# `fixtures` above: these Custom Fields have no module, so a module filter matches none.
custom_fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "in", [
                "Customer", "Supplier", "Item", "Account",
                "Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry", "Purchase Order"
            ]],
            ["fieldname", "like", "quickbooks_%"]
        ]
    }
]

commands = ["quickbooks_connector.commands.export_fixtures.export_fixtures"]


# icon sprite for the "QuickBooks Integration" workspace (icon "quickbooks")
app_include_icons = ["quickbooks_connector/icons/quickbooks.svg"]

doctype_js = {
    "Quickbooks Setting": "public/js/quickbooks_setting.js",
    "Sales Invoice": "public/js/sales_invoice.js",
    "Purchase Invoice": "public/js/purchase_invoice.js",
    "Payment Entry": "public/js/payment_entry.js",
    "Journal Entry": "public/js/journal_entry.js",
    "Purchase Order": "public/js/purchase_order.js"
}

doctype_list_js = {
    "Sales Invoice": ["public/js/qb_list_common.js", "public/js/sales_invoice_list.js"],
    "Purchase Invoice": ["public/js/qb_list_common.js", "public/js/purchase_invoice_list.js"],
    "Payment Entry": "public/js/payment_entry_list.js",
    "Purchase Order": ["public/js/qb_list_common.js", "public/js/purchase_order_list.js"]
}

# Document Events
doc_events = {
    "Sales Invoice": {
        "before_insert": "quickbooks_connector.core.doc_hooks.clear_quickbooks_fields_on_amend",
        "on_submit": "quickbooks_connector.sales.invoice_hooks.on_sales_invoice_submit",
        "on_cancel": ["quickbooks_connector.sales.invoice_hooks.on_sales_invoice_cancel", "quickbooks_connector.pull.deleted.on_cancel"]
    },
    "Purchase Invoice": {
        "before_insert": "quickbooks_connector.core.doc_hooks.clear_quickbooks_fields_on_amend",
        "on_submit": "quickbooks_connector.purchases.invoice_hooks.on_purchase_invoice_submit",
        "on_cancel": ["quickbooks_connector.purchases.invoice_hooks.on_purchase_invoice_cancel", "quickbooks_connector.pull.deleted.on_cancel"]
    },
    "Payment Entry": {
        "before_insert": "quickbooks_connector.core.doc_hooks.clear_quickbooks_fields_on_amend",
        "validate": "quickbooks_connector.payments.checks.validate",
        "on_submit": "quickbooks_connector.payments.hooks.on_payment_entry_submit",
        "on_update_after_submit": "quickbooks_connector.payments.hooks.on_payment_entry_update_after_submit",
        "on_cancel": ["quickbooks_connector.payments.hooks.on_payment_entry_cancel", "quickbooks_connector.pull.deleted.on_cancel",
            "quickbooks_connector.payments.checks.on_cancel"]
    },
    "Journal Entry": {
        "before_insert": "quickbooks_connector.core.doc_hooks.clear_quickbooks_fields_on_amend",
        "on_submit": "quickbooks_connector.journals.hooks.on_journal_entry_submit",
        "on_cancel": ["quickbooks_connector.journals.hooks.on_journal_entry_cancel", "quickbooks_connector.pull.deleted.on_cancel"]
    },
    "Purchase Order": {
        "before_insert": "quickbooks_connector.core.doc_hooks.clear_quickbooks_fields_on_amend",
        "on_submit": "quickbooks_connector.purchases.order_hooks.on_purchase_order_submit",
        "on_cancel": "quickbooks_connector.purchases.order_hooks.on_purchase_order_cancel",
        "on_change": "quickbooks_connector.purchases.order_hooks.on_purchase_order_change"
    },
    "Unreconcile Payment": {
        "on_submit": "quickbooks_connector.journals.hooks.on_unreconcile_submit"
    },
    "Customer": {
        "on_update": "quickbooks_connector.masters.sync_push.on_master_update",
        "after_rename": "quickbooks_connector.masters.sync_push.on_master_rename"
    },
    "Employee": {
        "on_update": "quickbooks_connector.masters.employee_push.on_update"
    },
    "Supplier": {
        "on_update": "quickbooks_connector.masters.sync_push.on_master_update",
        "after_rename": "quickbooks_connector.masters.sync_push.on_master_rename"
    },
    "Item": {
        "on_update": "quickbooks_connector.masters.sync_push.on_master_update",
        "after_rename": "quickbooks_connector.masters.sync_push.on_master_rename"
    },
    "Address": {
        "on_update": "quickbooks_connector.masters.sync_push.on_linked_change",
        "on_trash": "quickbooks_connector.masters.sync_push.on_linked_change"
    },
    "Contact": {
        "on_update": "quickbooks_connector.masters.sync_push.on_linked_change",
        "on_trash": "quickbooks_connector.masters.sync_push.on_linked_change"
    },
    "Item Price": {
        "on_update": "quickbooks_connector.masters.sync_push.on_item_price_change",
        "on_trash": "quickbooks_connector.masters.sync_push.on_item_price_change"
    }
}
 
# Installation
after_install = "quickbooks_connector.install.after_install"
after_uninstall = "quickbooks_connector.install.after_uninstall"


# include js, css files in header of desk.html
# app_include_css = "/assets/quickbooks_connector/css/quickbooks_connector.css"
# app_include_js = "/assets/quickbooks_connector/js/quickbooks_connector.js"

# include js, css files in header of web template
# web_include_css = "/assets/quickbooks_connector/css/quickbooks_connector.css"
# web_include_js = "/assets/quickbooks_connector/js/quickbooks_connector.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "quickbooks_connector/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "quickbooks_connector/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "quickbooks_connector.utils.jinja_methods",
# 	"filters": "quickbooks_connector.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "quickbooks_connector.install.before_install"
# after_install = "quickbooks_connector.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "quickbooks_connector.uninstall.before_uninstall"
# after_uninstall = "quickbooks_connector.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "quickbooks_connector.utils.before_app_install"
# after_app_install = "quickbooks_connector.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "quickbooks_connector.utils.before_app_uninstall"
# after_app_uninstall = "quickbooks_connector.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "quickbooks_connector.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------
# Moved from the old module paths by patches.move_scheduled_jobs (#102).

scheduler_events = {
    "hourly": [
        "quickbooks_connector.core.scheduler.scheduled_token_refresh"
    ],
    "daily": [
        "quickbooks_connector.core.scheduler.scheduled_sync"
    ],
    "cron": {
        "*/5 * * * *": [
            "quickbooks_connector.pull.run.scheduled_pull",
            "quickbooks_connector.core.issues.retry_due"
        ]
    },
}

# scheduler_events = {
# 	"all": [
# 		"quickbooks_connector.tasks.all"
# 	],
# 	"daily": [
# 		"quickbooks_connector.tasks.daily"
# 	],
# 	"hourly": [
# 		"quickbooks_connector.tasks.hourly"
# 	],
# 	"weekly": [
# 		"quickbooks_connector.tasks.weekly"
# 	],
# 	"monthly": [
# 		"quickbooks_connector.tasks.monthly"
# 	],
# }

# Testing
# -------

before_tests = "quickbooks_connector.core.test_guard.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "quickbooks_connector.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "quickbooks_connector.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["quickbooks_connector.utils.before_request"]
# after_request = ["quickbooks_connector.utils.after_request"]

# Job Events
# ----------
# before_job = ["quickbooks_connector.utils.before_job"]
# after_job = ["quickbooks_connector.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"quickbooks_connector.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

