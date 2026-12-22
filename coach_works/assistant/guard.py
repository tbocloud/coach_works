"""Number guard: finds numbers in an AI answer that are not in the data it was given."""

import re

DIGIT = "0-9\u0d66-\u0d6f"
ML_DIGITS = str.maketrans("\u0d66\u0d67\u0d68\u0d69\u0d6a\u0d6b\u0d6c\u0d6d\u0d6e\u0d6f", "0123456789")

DATE_RE = re.compile(
	rf"(?<![{DIGIT}])(?:"
	rf"(?P<y1>[{DIGIT}]{{4}})-(?P<m1>[{DIGIT}]{{1,2}})-(?P<d1>[{DIGIT}]{{1,2}})"
	rf"|(?P<d2>[{DIGIT}]{{1,2}})[-/](?P<m2>[{DIGIT}]{{1,2}})[-/](?P<y2>[{DIGIT}]{{4}})"
	rf")(?![{DIGIT}])"
)
NUMBER_RE = re.compile(
	rf"(?<![{DIGIT}])(?:"
	rf"[{DIGIT}]{{1,3}}(?:,[{DIGIT}]{{3}})+"
	rf"|[{DIGIT}]{{1,3}}(?:,[{DIGIT}]{{2}})*,[{DIGIT}]{{3}}"
	rf"|[{DIGIT}]+"
	rf")(?![{DIGIT}])(?:\.[{DIGIT}]+)?"
)
LIST_MARKER_RE = re.compile(r"^[ \t]*[1-9]\.(?=\s)", re.MULTILINE)

BLANK = "—"


def _digits(text):
	return text.translate(ML_DIGITS)


def _normalise(token):
	token = _digits(token).replace(",", "")
	whole, _, fraction = token.partition(".")
	whole = whole.lstrip("0") or "0"
	fraction = fraction.rstrip("0")
	return f"{whole}.{fraction}" if fraction else whole


def _date_key(match):
	if match.group("y1"):
		y, m, d = match.group("y1"), match.group("m1"), match.group("d1")
	else:
		y, m, d = match.group("y2"), match.group("m2"), match.group("d2")
	return f"D:{int(_digits(y)):04d}-{int(_digits(m)):02d}-{int(_digits(d)):02d}"


def _scan(text, skip_list_markers=False):
	"""Return (start, end, token as written, key, kind) for every date and number in text.

	kind is "date" or "number". Digits inside a date are not scanned as separate numbers.
	"""
	text = text or ""
	found = []
	taken = []
	for match in DATE_RE.finditer(text):
		found.append((match.start(), match.end(), match.group(0), _date_key(match), "date"))
		taken.append((match.start(), match.end()))
	markers = []
	if skip_list_markers:
		markers = [(m.start(), m.end()) for m in LIST_MARKER_RE.finditer(text)]
	for match in NUMBER_RE.finditer(text):
		if any(a <= match.start() < b for a, b in taken):
			continue
		if any(start <= match.start() and match.end() <= end for start, end in markers):
			# a list marker such as "3." at the start of a line
			continue
		found.append((match.start(), match.end(), match.group(0), _normalise(match.group(0)), "number"))
	found.sort()
	return found


def _date_parts(token):
	return [_normalise(part) for part in re.split(r"[-/]", token)]


def known_numbers(*texts):
	"""All normalised numbers and dates found in the given texts (question, tool results)."""
	known = set()
	for text in texts:
		if text is None:
			continue
		for _start, _end, token, key, kind in _scan(str(text)):
			known.add(key)
			if kind == "date":
				known.update(_date_parts(token))
			elif "," in token:
				# compact data such as [101,102] may also mean separate numbers
				known.update(_normalise(part) for part in token.split(",") if part)
	return known


def unknown_numbers(answer, known):
	"""Numbers in answer, as written, that are not in known. In order, no duplicates."""
	result = []
	for _start, _end, token, key, _kind in _scan(answer, skip_list_markers=True):
		if key not in known and token not in result:
			result.append(token)
	return result


def strip_unknown(answer, unknown):
	"""Replace each unknown number or date token with a dash, keeping surrounding text.

	Works by position from the same scan unknown_numbers uses, so known dates, list markers and
	longer numbers that merely contain the token are left alone.
	"""
	answer = answer or ""
	if not unknown:
		return answer
	wanted = set(unknown)
	for start, end, token, _key, kind in reversed(_scan(answer, skip_list_markers=True)):
		if kind in ("number", "date") and token in wanted:
			answer = answer[:start] + BLANK + answer[end:]
	return answer
