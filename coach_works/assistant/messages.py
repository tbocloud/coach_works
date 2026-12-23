"""Fixed sentences the assistant shows, in English and Malayalam.

A sentence is in Malayalam when the question has Malayalam letters, otherwise in English.
"""

import re

MALAYALAM_RE = re.compile("[\u0d00-\u0d7f]")

TEXTS = {
	"not_set_up": (
		"AI is not set up yet. Ask your administrator.",
		"AI ഇതുവരെ തയ്യാറാക്കിയിട്ടില്ല. അഡ്മിനോട് പറയൂ.",
	),
	"not_answering": (
		"The AI service is not answering right now. Please try again in a few minutes.",
		"AI ഇപ്പോൾ മറുപടി തരുന്നില്ല. കുറച്ചു കഴിഞ്ഞ് വീണ്ടും ചോദിക്കൂ.",
	),
	"went_wrong": (
		"Something went wrong. Please try again.",
		"എന്തോ പ്രശ്നം പറ്റി. ഒന്നുകൂടി ചോദിക്കൂ.",
	),
	"daily_limit": (
		"Today's question limit is reached.",
		"ഇന്നത്തെ ചോദ്യങ്ങൾ കഴിഞ്ഞു. നാളെ വീണ്ടും ചോദിക്കൂ.",
	),
	"please_wait": (
		"Please wait for the answer to your last question.",
		"കഴിഞ്ഞ ചോദ്യത്തിന്റെ മറുപടി വരുന്നതുവരെ കാത്തിരിക്കൂ.",
	),
	"guard_note": (
		"Some numbers were removed because they were not in the data.",
		"ഡാറ്റയിൽ ഇല്ലാത്ത ചില നമ്പറുകൾ മാറ്റിയിട്ടുണ്ട്.",
	),
	"cannot_finish": (
		"I could not finish this answer. Please ask a shorter question.",
		"ഈ ഉത്തരം പൂർത്തിയാക്കാൻ കഴിഞ്ഞില്ല. ചോദ്യം ചുരുക്കി ചോദിക്കാമോ?",
	),
	"my_day_chip": ("My day", "എന്റെ ഇന്ന്"),
}


def is_malayalam(text) -> bool:
	return bool(MALAYALAM_RE.search(text or ""))


def text(key: str, question: str | None = None) -> str:
	"""The sentence `key` in the language of `question`."""
	english, malayalam = TEXTS[key]
	return malayalam if is_malayalam(question) else english


def english(key: str) -> str:
	return TEXTS[key][0]
