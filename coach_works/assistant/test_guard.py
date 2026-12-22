from erpnext.tests.utils import ERPNextTestSuite

from coach_works.assistant.guard import known_numbers, strip_unknown, unknown_numbers


class TestGuard(ERPNextTestSuite):
	def unknown(self, answer, *texts):
		return unknown_numbers(answer, known_numbers(*texts))

	def test_indian_format_in_data(self):
		self.assertEqual(self.unknown("Balance ₹1,20,000", '{"balance_due": 120000}'), [])

	def test_malayalam_digit(self):
		self.assertEqual(self.unknown("൩ വണ്ടി", '[{"n": 3}]'), [])

	def test_malayalam_digits_in_data(self):
		self.assertEqual(self.unknown("3 വണ്ടി", "൩ വണ്ടി"), [])

	def test_date_formats(self):
		self.assertEqual(self.unknown("Due 25-01-2027", '"2027-01-25"'), [])
		self.assertEqual(self.unknown("Due 25/01/2027", '"2027-01-25"'), [])
		self.assertEqual(self.unknown("Due 2027-01-25", "25-01-2027"), [])

	def test_date_parts_not_checked_alone(self):
		self.assertEqual(self.unknown("Due 26-01-2027", '"2027-01-25"'), ["26-01-2027"])

	def test_unknown_number(self):
		self.assertEqual(self.unknown("Total ₹5,02,900", '{"a": 410000}'), ["5,02,900"])

	def test_decimals(self):
		self.assertEqual(self.unknown("1,234.50", "1234.5"), [])
		self.assertEqual(self.unknown("1234.50", '{"x": 1234.5}'), [])
		self.assertEqual(self.unknown("10.00", "10"), [])
		self.assertEqual(self.unknown("10.5", "10"), ["10.5"])

	def test_question_text_is_known(self):
		self.assertEqual(self.unknown("Job 45 is done", "status of job 45?"), [])

	def test_negative_sign_ignored(self):
		self.assertEqual(self.unknown("Short by -500", "500"), [])

	def test_duplicates_and_order(self):
		self.assertEqual(self.unknown("9 then 7 then 9 then 8", "1"), ["9", "7", "8"])

	def test_list_markers_ignored(self):
		self.assertEqual(self.unknown("1. Alpha\n2. Beta", ""), [])
		self.assertEqual(self.unknown("1. Alpha costs 7", ""), ["7"])

	def test_strip_unknown(self):
		self.assertEqual(strip_unknown("Total ₹5,02,900", ["5,02,900"]), "Total ₹—")

	def test_strip_keeps_other_numbers(self):
		self.assertEqual(strip_unknown("15 and 5", ["5"]), "15 and —")

	def test_compact_json_list(self):
		self.assertEqual(self.unknown("jobs 1 and 2", "[1,2,3]"), [])
		self.assertEqual(self.unknown("jobs 101 and 102", "[101,102]"), [])
		self.assertEqual(self.unknown("jobs 101,102", "[101,102]"), [])
		self.assertEqual(self.unknown("jobs 4", "[1,2,3]"), ["4"])

	def test_grouping_still_valid(self):
		self.assertEqual(self.unknown("1,20,000 and 1,234,567", "120000 1234567"), [])

	def test_date_in_words_uses_known_date_parts(self):
		self.assertEqual(self.unknown("Due 25 January 2027", '"2027-01-25"'), [])
		self.assertEqual(self.unknown("Due 26 January 2027", '"2027-01-25"'), ["26"])

	def test_strip_leaves_dates_alone(self):
		self.assertEqual(strip_unknown("25 jobs due 25-01-2027", ["25"]), "— jobs due 25-01-2027")

	def test_strip_leaves_list_markers_alone(self):
		self.assertEqual(strip_unknown("7 jobs\n7. Foo", ["7"]), "— jobs\n7. Foo")

	def test_strip_unknown_date(self):
		answer = "Due 26-01-2027, promised 2027-01-25"
		unknown = self.unknown(answer, '"2027-01-25"')
		self.assertEqual(unknown, ["26-01-2027"])
		self.assertEqual(strip_unknown(answer, unknown), "Due —, promised 2027-01-25")
