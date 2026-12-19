"""Job Card and Work Order extensions (hooks.extend_doctype_class): returns count against issues.

A Coach Works return is a plain Material Transfer from the card's WIP back to the store, with
`job_card` and `coach_job` set (services.production.return_materials). ERPNext only counts
"Material Transfer for Manufacture" entries, so without these a card and its Work Order would
still show returned materials as issued: Finish would try to use them, and issuing them again
would be refused as an excess transfer.

Only a job's cards and Work Orders are changed; everything else runs ERPNext's own code.
"""

import frappe
from frappe import _
from frappe.utils import flt


class CoachJobCard:
	def set_transferred_qty_in_job_card_item(self, ste_doc):
		if not self.get("coach_job"):
			return super().set_transferred_qty_in_job_card_item(ste_doc)

		from erpnext.manufacturing.doctype.job_card.job_card import JobCardOverTransferError

		from coach_works.services.production import net_transferred_qty

		net = net_transferred_qty(self.name)
		allow_excess = frappe.db.get_single_value("Manufacturing Settings", "job_card_excess_transfer")
		if not allow_excess:
			# the same check as ERPNext's, on the quantity that is really in the WIP
			for row in ste_doc.items:
				if not row.get("job_card_item"):
					continue
				required_qty = frappe.db.get_value("Job Card Item", row.job_card_item, "required_qty")
				if flt(net.get(row.job_card_item)) > flt(required_qty):
					frappe.throw(
						_(
							"Row #{0}: Cannot transfer more than Required Qty {1} for Item {2} against Job Card {3}"
						).format(
							row.idx,
							frappe.bold(self.get_qty_with_uom(required_qty, row.item_code)),
							frappe.bold(row.item_code),
							self.name,
						),
						title=_("Excess Transfer"),
						exc=JobCardOverTransferError,
					)

		for item in self.items:
			qty = max(flt(net.get(item.name)), 0)
			if flt(item.transferred_qty) != qty:
				item.transferred_qty = qty
				item.db_set("transferred_qty", qty, update_modified=False)

		self.set_status(update_status=True)

	def set_transferred_qty(self, update_status=False):
		super().set_transferred_qty(update_status)
		if not self.get("coach_job"):
			return

		from coach_works.services.production import _returned_qty, net_transferred_qty

		if not _returned_qty(self.name):
			return
		# nothing left in the WIP: the card counts as not issued (Change Place is allowed again)
		in_wip = sum(max(flt(qty), 0) for qty in net_transferred_qty(self.name).values())
		qty = min(flt(self.transferred_qty), flt(self.for_quantity)) if in_wip > 0 else 0
		if flt(self.transferred_qty) != qty:
			self.db_set("transferred_qty", qty)


class CoachWorkOrder:
	def _material_transfer_qty_by_item_warehouse_and_operation(self):
		qty_by_key = super()._material_transfer_qty_by_item_warehouse_and_operation()
		if not self.get("coach_job"):
			return qty_by_key

		from coach_works.services.production import returned_by_operation

		# what came back to a store no longer counts as transferred from it
		for key, qty in returned_by_operation(self.name).items():
			if key in qty_by_key:
				qty_by_key[key] = max(qty_by_key[key] - qty, 0.0)
		return qty_by_key
