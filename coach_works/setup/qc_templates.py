"""Quality Inspection Templates from the paper pre-delivery checklist (sections A-J).

Each section is a Quality Inspection Parameter Group that names the Operation it checks, so a
NOT OK point can be traced to the workers of that operation. `sync` runs on install and migrate
and only creates what is missing; a group's operation is filled in once that Operation exists.

Transcribed from the "Quality Inspection Checklist" of Unicorn Coach Works (two pages).
Parameter names are unique across all sections, as ERPNext names a parameter by its text.
"""

import frappe

VEHICLE_TEMPLATE = "Coach Works Vehicle QC"
FOOD_CART_TEMPLATE = "Coach Works Food Cart QC"
FOOD_TRUCK_TEMPLATE = "Coach Works Food Truck QC"

# every point is checked as OK or NOT OK: the inspector sets the reading's status by hand
ACCEPTANCE_VALUE = "OK"

# letter -> (parameter group, parameters), in the order printed on the checklist
SECTIONS: dict[str, tuple[str, list[str]]] = {
	"A": (
		"A. Structural & Fabrication Works",
		[
			"Complete Body & Frame Work Fabrication",
			"All Welded Joints Properly Completed",
			"Overall Dimensions Match Approved Template",
			"Excess Weld Ground; Weld Spatter Removed",
			"No Gaps in Steel Joints",
			"Clear Silicone Applied to All Steel Joints",
			"Roof Steel Work Sealed with Silicone",
			"Chequered Sheet Fixed Using Rivets & Silicone",
			"Tighten All Nut Bolts Between the Body and Frame Properly",
		],
	),
	"B": (
		"B. Fiber, ACP & Finishing Works",
		[
			"ACP & Fiber Sheet Joints Aligned and Neat",
			"No Pin Holes or Surface Defects on ACP",
			"Fiber Bonding Completed on All Cut-Outs",
			"Fiber Doors Properly Cut and Shaped",
			"Fiber Roof Sheet Taper Shaping Completed",
			"ACP Protective Film Removed Completely",
			"Masking Tape Removed from All Surfaces",
			"Silicone Applied on ACP Joints & Door Edges",
		],
	),
	"C": (
		"C. Doors, Locks & Safety Hardware",
		[
			"Door Hinges Welded and Aligned Properly",
			"WD-40 Applied to All Hinges",
			"Stay Rods Fixed with Nut & Weld Connection",
			"Air Shocks Installed for All Doors",
			"SS Stay Rod Lock Clips Fixed",
			"'T' Locking System Installed for All Doors",
			"All Key Locks Functioning Correctly",
			"Rear & Side Door Wire Rope Tightened",
		],
	),
	"D": (
		"D. Electrical Systems",
		[
			"Electrical Wiring Routed and Secured Properly",
			"All Switches & Plug Points Functional",
			"LED Square Lights & Strip Lights Working",
			"Battery, UPS & Power Plugs Tested",
			"Battery Protection Plate Installed",
			"Tail Lamp Connections Secure",
			"Reverse Sensor Installed and Tested",
		],
	),
	"E": (
		"E. Plumbing, Water & Drainage",
		[
			"Fresh Water Tank Tested After Plumbing",
			"Water Tank Inlet & Outlet Bonded Securely",
			"All Plumbing Lines Leak-Free",
			"Water Supply Pipeline Pressure Tested",
			"All Water Taps (Inside & Outside) Working",
			"Drainage Valve Fixed with Clamp",
			# printed "> 90°": a document name cannot hold "<" or ">"
			"Drain Outlet Pipe Bend More Than 90°",
			"Outside Wash Basin Stopper Checked",
			"Drainage Tank Air Hole to Be Checked and Cleared",
		],
	),
	"F": (
		"F. Gas & Fire Safety",
		[
			"Gas Frame and Stove Legs Fixed Properly",
			"Gas Leakage Test Completed",
			"Stove Burners Fixed Securely",
			"Fire Extinguisher Provided with Mounting Hook",
		],
	),
	"G": (
		"G. Interior, Fittings & Accessories",
		[
			"Interior Fittings Installed Correctly",
			"Dosa Tawa Fixed with Handle",
			"Water Purifier Installed",
			# printed with double quotes around UNICORN
			"UNICORN Name Board & Name Plate Fixed",
			"Power Cable, Keys & Accessories Handed Over",
		],
	),
	"H": (
		"H. Paint & Exterior Finish",
		[
			"Paint Coverage Complete on Entire Body",
			"No Paint Bubbles, Cracks, or Peel-Off",
			"Black Paint Applied on Door Angles & Clamps",
			"Roof Black Paint Completed",
		],
	),
	"I": (
		"I. Food Cart - Additional Checks",
		[
			"'V' Hooks Fixed on Front & Rear Floor",
			"ACP Joint Auto-Beading Completed",
			"Wheel Nuts Tightened & Tyre Pressure Checked",
			"Silicone Sealing Around All Glass",
			"Water Inlet PVC Connector Fixed",
			"Wire Mesh Installed Above Work Table",
			"Window Water Channel Sealed with Silicone",
		],
	),
	"J": (
		"J. Food Truck - Additional Checks",
		[
			"All Fittings in the Driver Cabin Should Be Reset Properly",
			"Rear Door Footstep Locking Stopper (Self Bolt) to Be Fixed",
			"Fibre 'L' Angle Water Channel to Be Fitted Properly",
			"Door Handle Fitting to Be Checked and Secured",
			"All ACP Sheets Should Be Smooth and Clean",
			"Tower Bolt to Be Tightened Properly Using Grip Pliers",
			"All Valves to Be Checked for Proper Functioning",
			"Silicone Sealant to Be Applied to All Windows",
		],
	),
}

# letter -> the Operation the section checks; None where no one trade owns the section
SECTION_OPERATIONS: dict[str, str | None] = {
	"A": "Fabrication",
	"B": None,  # fiber and ACP panel work: no operation of its own in the spec's list
	"C": "Doors & Locks",
	"D": "Electrical",
	"E": "Plumbing",
	"F": "Gas",
	"G": "Interior",
	"H": "Paint",
	"I": None,  # food cart extras: mixed trades
	"J": None,  # food truck extras: mixed trades
}

COMMON = ["A", "B", "C", "D", "E", "F", "G", "H"]
TEMPLATES: dict[str, list[str]] = {
	VEHICLE_TEMPLATE: COMMON,
	FOOD_CART_TEMPLATE: [*COMMON, "I"],
	FOOD_TRUCK_TEMPLATE: [*COMMON, "J"],
}


def sync() -> None:
	"""Create the missing groups, parameters and templates. Never changes what a site has edited."""
	for letter, (group, parameters) in SECTIONS.items():
		_sync_group(group, SECTION_OPERATIONS.get(letter))
		for parameter in parameters:
			if not frappe.db.exists("Quality Inspection Parameter", parameter):
				frappe.get_doc(
					{
						"doctype": "Quality Inspection Parameter",
						"parameter": parameter,
						"parameter_group": group,
					}
				).insert(ignore_permissions=True, ignore_if_duplicate=True)

	for template, letters in TEMPLATES.items():
		if frappe.db.exists("Quality Inspection Template", template):
			continue
		doc = frappe.get_doc(
			{"doctype": "Quality Inspection Template", "quality_inspection_template_name": template}
		)
		for letter in letters:
			group, parameters = SECTIONS[letter]
			for parameter in parameters:
				doc.append(
					"item_quality_inspection_parameter",
					{
						"specification": parameter,
						"parameter_group": group,
						"numeric": 0,
						"value": ACCEPTANCE_VALUE,
					},
				)
		doc.insert(ignore_permissions=True, ignore_if_duplicate=True)


def _sync_group(group: str, operation: str | None) -> None:
	"""The group's operation is set only when it is blank and that Operation exists."""
	operation = operation if operation and frappe.db.exists("Operation", operation) else None
	if not frappe.db.exists("Quality Inspection Parameter Group", group):
		frappe.get_doc(
			{"doctype": "Quality Inspection Parameter Group", "group_name": group, "operation": operation}
		).insert(ignore_permissions=True, ignore_if_duplicate=True)
		return
	if operation and not frappe.db.get_value("Quality Inspection Parameter Group", group, "operation"):
		frappe.db.set_value("Quality Inspection Parameter Group", group, "operation", operation)
