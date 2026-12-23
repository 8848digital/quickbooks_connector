# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""QuickBooks Customer / Vendor -> ERPNext Customer / Supplier (new or
linked by name; linked records go through qb_master_pull)."""

import frappe
from frappe import _

from quickbooks_connector.core import address as qb_address
from quickbooks_connector.core import entity_map as qb_entity_map
from quickbooks_connector.masters import ensure as qb_masters
from quickbooks_connector.core import settings as core_settings


DEFAULT_CUSTOMER_TYPE = "Company"


DEFAULT_CUSTOMER_GROUP = "Commercial"


DEFAULT_TERRITORY = "All Territories"


def create_or_update_customer(qb_customer):
    """Create or update customer in ERPNext"""
    try:
        customer_id = qb_customer.get('Id')
        if not customer_id:
            return "skipped"
        
        settings = core_settings.get_settings() 
        
        

      
        existing = frappe.db.get_value(
            "Customer",
            {"quickbooks_id": customer_id},
            ["name", "customer_name"]
        )
        if existing:
            # linked already: names, addresses, contact, terms (qb_master_pull)
            from quickbooks_connector.masters import sync_pull as qb_master_pull

            return qb_master_pull.update_existing("Customer", qb_customer, existing[0])
        if not existing:
            # Same-named ERPNext customer not linked yet (e.g. created in
            # ERPNext first): link it instead of creating a duplicate.
            linked = qb_masters.find_unlinked("Customer", qb_customer.get('DisplayName'))
            if linked:
                existing = (linked, None)


        customer_group = DEFAULT_CUSTOMER_GROUP
        if not frappe.db.exists("Customer Group", customer_group):
            # Sirf non-group type groups dhundo
            customer_group = frappe.db.get_value(
                "Customer Group",
                {"is_group": 0},
                "name",
                order_by="creation asc"
            )
            if not customer_group:
                frappe.throw(_("No valid Customer Group found. Please create a non-group Customer Group in ERPNext."))

        territory = DEFAULT_TERRITORY
        if not frappe.db.exists("Territory", territory):
            territory = frappe.db.get_value("Territory", 
                {}, "name") or "All Territories"

        customer_data = {
            "customer_name": qb_customer.get('DisplayName') or qb_customer.get('FullyQualifiedName'),
            "customer_type": DEFAULT_CUSTOMER_TYPE,
            "customer_group": customer_group,
            "territory": territory,
            "quickbooks_id": customer_id,
            "disabled": qb_customer.get('Active') == False,
            "custom_company": settings.company         
        }

      
        primary_email = qb_customer.get('PrimaryEmailAddr', {})
        if primary_email.get('Address'):
            customer_data["email_id"] = primary_email.get('Address')

        primary_phone = qb_customer.get('PrimaryPhone', {})
        if primary_phone.get('FreeFormNumber'):
            customer_data["mobile_no"] = primary_phone.get('FreeFormNumber')

        billing_address = qb_customer.get('BillAddr', {})
        if billing_address and billing_address.get('Country'):
            address_fields = {
                'Line1': 'address_line1',
                'Line2': 'address_line2',
                'City': 'city',
                'Country': 'country',
                'PostalCode': 'pincode'
            }
            for qb_field, erp_field in address_fields.items():
                if billing_address.get(qb_field):
                    customer_data[erp_field] = billing_address.get(qb_field)
            # ERPNext builds the primary Address from these fields, and
            # Address.country is a Link: "USA" must become "United States".
            customer_data["country"] = qb_address.normalize_country(
                customer_data.get("country"), settings
            )

        if existing:
            # QuickBooks has no group / territory / type: keep ERPNext's values.
            for field in ("customer_group", "territory", "customer_type"):
                customer_data.pop(field, None)
            customer = frappe.get_doc("Customer", existing[0])
            customer.update(customer_data)
            # data came from QuickBooks: don't push it straight back (on_update hook)
            customer.flags.from_quickbooks = True
            customer.save(ignore_permissions=True)
            _update_party_address(qb_customer.get('BillAddr', {}), "Customer", existing[0])
            qb_entity_map.record("Customer", existing[0], "Customer", qb_customer, "Pull")
            return "updated"
        else:
            customer = frappe.get_doc({
                "doctype": "Customer",
                **customer_data
            })
            customer.flags.from_quickbooks = True
            customer.insert(ignore_permissions=True)
            _update_party_address(qb_customer.get('BillAddr', {}), "Customer", customer.name)
            qb_entity_map.record("Customer", customer.name, "Customer", qb_customer, "Pull")
            return "created"

    except Exception as e:
        frappe.log_error(
            title="Customer Processing Error",
            message=f"Customer ID: {qb_customer.get('Id')}, Error: {str(e)}"
        )
        return "error"


def create_or_update_supplier(qb_vendor):
    try:
        vendor_id = qb_vendor.get("Id")
        if not vendor_id:
            return "skipped"

        supplier_name = qb_vendor.get("DisplayName") or qb_vendor.get("CompanyName")
        if not supplier_name:
            return "skipped"

        settings = core_settings.get_settings()

        existing = frappe.db.get_value(
            "Supplier",
            {"quickbooks_id": vendor_id},
            "name"
        )
        if existing:
            from quickbooks_connector.masters import sync_pull as qb_master_pull

            return qb_master_pull.update_existing("Vendor", qb_vendor, existing)
        if not existing:
            # Same-named ERPNext supplier not linked yet: link, don't duplicate.
            existing = qb_masters.find_unlinked("Supplier", supplier_name)

        supplier_data = {
            "supplier_name": supplier_name,
            "supplier_type": "Company",
            "quickbooks_id": vendor_id,
            "disabled": qb_vendor.get("Active") is False,
            "custom_company": settings.company
        }

        primary_email = qb_vendor.get('PrimaryEmailAddr', {})
        if primary_email.get('Address'):
            supplier_data["email_id"] = primary_email.get('Address')

        from quickbooks_connector.masters import contractor

        supplier_data.update(contractor.new_supplier_fields(qb_vendor))

        primary_phone = qb_vendor.get('PrimaryPhone', {})
        if primary_phone.get('FreeFormNumber'):
            supplier_data["mobile_no"] = primary_phone.get('FreeFormNumber')

        if existing:
            supplier_data.pop("supplier_type")  # keep ERPNext's Company / Individual
            sup = frappe.get_doc("Supplier", existing)
            sup.update(supplier_data)
            sup.save(ignore_permissions=True)
            _update_party_address(qb_vendor.get('BillAddr', {}), "Supplier", existing)
            qb_entity_map.record("Supplier", existing, "Vendor", qb_vendor, "Pull")
            return "updated"

        sup = frappe.get_doc({
            "doctype": "Supplier",
            **supplier_data
        })
        sup.insert(ignore_permissions=True)
        _update_party_address(qb_vendor.get('BillAddr', {}), "Supplier", sup.name)
        qb_entity_map.record("Supplier", sup.name, "Vendor", qb_vendor, "Pull")
        return "created"

    except Exception as e:
        frappe.log_error("Supplier Sync Error", str(e))
        return "error"


def _update_party_address(bill_addr, party_type, party_name):
    """Create or update billing address for Customer or Supplier"""
    try:
        if not bill_addr or not bill_addr.get('Line1'):
            return

        # City required hai ERPNext Address mein - agar missing hai toh skip karo
        if not bill_addr.get('City'):
            frappe.logger().debug(
                f"Skipping address sync for {party_type} '{party_name}': City missing from QB data"
            )
            return

        address_name = frappe.db.get_value(
            "Dynamic Link",
            {
                "link_doctype": party_type,
                "link_name": party_name,
                "parenttype": "Address"
            },
            "parent"
        )

        addr_data = {
            "address_line1": bill_addr.get('Line1', ''),
            "address_line2": bill_addr.get('Line2', ''),
            "city": bill_addr.get('City', ''),
            "state": bill_addr.get('CountrySubDivisionCode', ''),
            "pincode": bill_addr.get('PostalCode', ''),
            "country": qb_address.normalize_country(bill_addr.get('Country'), core_settings.get_settings()),
            "address_type": "Billing"
        }

        if address_name and frappe.db.exists("Address", address_name):
            addr = frappe.get_doc("Address", address_name)
            addr.update(addr_data)
            addr.save(ignore_permissions=True)
        else:
            addr = frappe.get_doc({
                "doctype": "Address",
                "address_title": party_name,
                "address_type": "Billing",
                **addr_data,
                "links": [{
                    "link_doctype": party_type,
                    "link_name": party_name
                }]
            })
            addr.insert(ignore_permissions=True)

    except Exception as e:
        frappe.log_error(
            f"{party_type} Address Sync Error",
            f"{party_name}: {str(e)}"
        )
