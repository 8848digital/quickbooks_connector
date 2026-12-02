import frappe

from quickbooks_connector.qb_constants import MINOR_VERSION


def on_customer_update(doc, method=None):
    """Auto sync customer address/contact to QuickBooks on update"""
    from quickbooks_connector.qb_doc_hooks import pull_in_progress
    if pull_in_progress(doc):
        return
    # Saved by the QuickBooks -> ERPNext customer sync: the data already
    # matches QuickBooks, and pushing every synced customer back (a GET and a
    # POST each) made Sync Customers time out.
    if doc.flags.get("from_quickbooks"):
        return

    try:

        from quickbooks_connector.api import get_settings
        settings = get_settings()

        if not settings.is_connected:
            return

        qb_customer_id = doc.quickbooks_id
        if not qb_customer_id:
            return

        # Sync to QB
        blocked = sync_customer_to_qb(doc, qb_customer_id)
        if blocked:
            from quickbooks_connector.qb_master_push import report_inactive_blocked

            report_inactive_blocked(doc, "Customer", blocked)
            return

    except Exception as e:
        frappe.log_error(
            title="QB Customer Auto Sync Error",
            message=f"Customer: {doc.name}, Error: {str(e)}"
        )
        from quickbooks_connector import qb_issues

        qb_issues.record_failure("Push", f"Could not update QuickBooks Customer {doc.quickbooks_id}: {e}",
            entity="Customer", qbo_id=doc.quickbooks_id, reference_doctype="Customer", reference_name=doc.name,
            operation="Update", details={"error": str(e), "traceback": frappe.get_traceback()})
    else:
        if getattr(doc, "quickbooks_id", None):
            from quickbooks_connector import qb_issues

            qb_issues.resolve("Push", reference_doctype="Customer", reference_name=doc.name)


def sync_customer_to_qb(doc, qb_customer_id):
    """Update customer in QuickBooks"""
    from quickbooks_connector.api import QuickBooksAPI
    from quickbooks_connector.qb_address import subdivision_code

    api = QuickBooksAPI()

    qb_customer = api.make_request(
        f"customer/{qb_customer_id}",
        params={"minorversion": MINOR_VERSION}
    )

    customer_data = qb_customer.get("Customer", {})
    sync_token = customer_data.get("SyncToken")

    if not sync_token:
        frappe.log_error("QB Customer Sync Error", f"No SyncToken for customer {qb_customer_id}")
        return

    # Update payload 
    payload = {
        "Id": str(qb_customer_id),
        "SyncToken": str(sync_token),
        "DisplayName": doc.customer_name,
        "Active": not getattr(doc, "disabled", 0),  # ERPNext disabled -> QuickBooks inactive
        "sparse": True 
    }

    # Email update
    if doc.email_id:
        payload["PrimaryEmailAddr"] = {"Address": doc.email_id}

    # Phone update
    if doc.mobile_no:
        payload["PrimaryPhone"] = {"FreeFormNumber": doc.mobile_no}

    # Address update 

    address_name = frappe.db.get_value(
        "Dynamic Link",
        {
            "link_doctype": "Customer",
            "link_name": doc.name,
            "parenttype": "Address"
        },
        "parent"
    )

    if doc.customer_primary_address:
        address_name = doc.customer_primary_address

    primary_address = None
    if address_name:
        primary_address = frappe.db.get_value(
            "Address",
            address_name,
            ["address_line1", "address_line2", "city", "state", 
            "pincode", "country", "email_id"],
            as_dict=True
        )

    if primary_address:
        bill_addr = {}
        if primary_address.address_line1:
            bill_addr["Line1"] = primary_address.address_line1
        if primary_address.address_line2:
            bill_addr["Line2"] = primary_address.address_line2
        if primary_address.city:
            bill_addr["City"] = primary_address.city
        if primary_address.state:
            bill_addr["CountrySubDivisionCode"] = subdivision_code(primary_address.state, api.settings)
        if primary_address.pincode:
            bill_addr["PostalCode"] = primary_address.pincode
        if primary_address.country:
            bill_addr["Country"] = primary_address.country
        if bill_addr:
            payload["BillAddr"] = bill_addr

        if primary_address.email_id and not doc.email_id:
            payload["PrimaryEmailAddr"] = {"Address": primary_address.email_id}

    from quickbooks_connector.qb_master_push import post_master

    _saved, blocked = post_master(api, "Customer", payload, doc)

    frappe.logger().info(f"Customer {doc.name} synced to QB successfully")
    return blocked