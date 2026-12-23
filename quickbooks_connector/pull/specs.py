# Copyright (c) 2026, 8848 Digital LLP and contributors
# For license information, please see license.txt

"""What the pull reads: one Spec per QuickBooks document type, the order,
page sizes and entity groups."""

from dataclasses import dataclass


PAGE_SIZE = 100


OVERLAP_MINUTES = 5


CDC_MAX_DAYS = 30  # QuickBooks CDC answers at most 30 days back


GENERIC_EXPENSE_ITEM = "QuickBooks Expense"


@dataclass(frozen=True)
class Spec:
	entity: str
	doctype: str
	is_return: int
	party_type: str
	party_ref: str
	label: str

	@property
	def selling(self):
		return self.doctype == "Sales Invoice"


SPECS = {
	"Invoice": Spec("Invoice", "Sales Invoice", 0, "Customer", "CustomerRef", "invoice"),
	"CreditMemo": Spec("CreditMemo", "Sales Invoice", 1, "Customer", "CustomerRef", "credit memo"),
	"Bill": Spec("Bill", "Purchase Invoice", 0, "Supplier", "VendorRef", "bill"),
	"VendorCredit": Spec("VendorCredit", "Purchase Invoice", 1, "Supplier", "VendorRef", "vendor credit"),
	"Purchase": Spec("Purchase", "Purchase Invoice", 0, "Supplier", "EntityRef", "expense"),
	"JournalEntry": Spec("JournalEntry", "Journal Entry", 0, "", "", "journal entry"),
	"Payment": Spec("Payment", "Payment Entry", 0, "Customer", "CustomerRef", "payment"),
	"BillPayment": Spec("BillPayment", "Payment Entry", 0, "Supplier", "VendorRef", "bill payment"),
	"SalesReceipt": Spec("SalesReceipt", "Sales Invoice", 0, "Customer", "CustomerRef", "sales receipt"),
	"RefundReceipt": Spec("RefundReceipt", "Sales Invoice", 1, "Customer", "CustomerRef", "refund receipt"),
}


# documents first, payments last (they allocate to the documents)
PULL_ORDER = ("Invoice", "CreditMemo", "Bill", "VendorCredit", "Purchase", "SalesReceipt", "RefundReceipt", "JournalEntry",
	"Payment", "BillPayment", "Deposit", "Transfer", "CreditCardPayment")


# entities QuickBooks can void (TotalAmt 0, note "Voided"): a void of a document made in QuickBooks
# cancels like a delete (one made in ERPNext: qb_deleted.handle_void, any entity)
VOIDABLE_ENTITIES = ("Invoice", "SalesReceipt", "RefundReceipt")


# QuickBooks bank records -> the function that pulls them (qb_bank_journals.apply):
# deletes cancel through qb_bank_journals.cancel_deleted
BANK_ENTITIES = {
	"Deposit": "quickbooks_connector.journals.bank_journals.apply_deposit",
	"Transfer": "quickbooks_connector.payments.bank_transfers.apply_transfer",
	"CreditCardPayment": "quickbooks_connector.payments.bank_transfers.apply_card_payment",
}


# entity name in the endpoint / query / CDC -> key QuickBooks puts its records under
# (sandbox, 16 Dec: CreditCardPayment records come back as "CreditCardPaymentTxn")
RESPONSE_KEYS = {"CreditCardPayment": "CreditCardPaymentTxn"}


DOCUMENT_ENTITIES = ("Invoice", "CreditMemo", "Bill", "VendorCredit")


PAYMENT_ENTITIES = ("Payment", "BillPayment")


# LinkedTxn.TxnType on an Invoice / Bill / credit -> payment entity
LINKED_PAYMENT_TYPES = {"Payment": "Payment", "BillPayment": "BillPayment",
	"BillPaymentCheck": "BillPayment", "BillPaymentCreditCard": "BillPayment"}


# QuickBooks master entity -> api function that creates / updates it in ERPNext
MASTER_PULL = (("Customer", "create_or_update_customer"), ("Vendor", "create_or_update_supplier"),
	("Item", "create_or_update_item"))
