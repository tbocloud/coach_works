// The server's refusals in Malayalam. The server answers in English; the phone shows these instead
// when its language is Malayalam. {0}, {1} are the names and numbers the server filled in.
//
// The keys are the exact English texts of the Python code: test_page.py fails when one that the
// phone can get is missing here. A text that is not here is shown in English, under a line that
// asks the person to show it to the office.
import { getLang } from "./strings";

const ML = {
	// login
	"Wrong phone number or PIN.": "ഫോൺ നമ്പറോ PIN-ഓ തെറ്റാണ്.",
	"Too many wrong tries. Try again after 15 minutes.":
		"പല തവണ തെറ്റി. 15 മിനിറ്റ് കഴിഞ്ഞ് വീണ്ടും നോക്കുക.",
	"This PIN is locked. Ask the office for a new PIN.":
		"ഈ PIN ലോക്ക് ആയി. ഓഫീസിൽ നിന്ന് പുതിയ PIN വാങ്ങുക.",
	"This app is for workshop staff.": "ഈ app പണിശാലയിലെ ജോലിക്കാർക്ക് മാത്രം.",
	"Use your normal login for this account.": "ഇതിന് ഓഫീസ് ലോഗിൻ ഉപയോഗിക്കുക.",
	"The App PIN must be 4 digits.": "PIN 4 അക്കം ആകണം.",
	"You hit the rate limit because of too many requests. Please try after sometime.":
		"കുറേ തവണ അമർത്തി. കുറച്ച് കഴിഞ്ഞ് വീണ്ടും നോക്കുക.",

	// start, stop, logged work and photos
	"This job is not yours.": "ഈ Job നിങ്ങളുടേതല്ല.",
	"This job is already finished.": "ഈ Job നേരത്തെ തീർന്നു.",
	"This job was already stopped.": "ഈ Job നേരത്തെ നിർത്തി.",
	"Your earlier job could not be stopped. Ask your supervisor.":
		"മുമ്പത്തെ Job നിർത്താൻ പറ്റിയില്ല. സൂപ്പർവൈസറോട് പറയുക.",
	"First finish {0}.": "ആദ്യം {0} തീർക്കണം.",
	"Choose what you did.": "എന്ത് ചെയ്തു എന്ന് തൊടുക.",
	"The phone time is wrong. Ask your supervisor.": "ഫോണിലെ സമയം തെറ്റാണ്. സൂപ്പർവൈസറോട് പറയുക.",
	"The action id is not valid.": "ഇത് അയക്കാൻ പറ്റിയില്ല. ഓഫീസിൽ പറയുക.",
	"This action could not be found.": "ഇത് സെർവറിൽ കണ്ടില്ല. ഓഫീസിൽ പറയുക.",
	"This action belongs to another user.": "ഇത് വേറെ ആൾ ചെയ്തതാണ്.",
	"No photo was sent.": "Photo കിട്ടിയില്ല.",
	"The photo is too big. The most is 2 MB.": "Photo വലുതാണ്. 2 MB വരെ മാത്രം പറ്റും.",
	"Only a photo can be added.": "Photo മാത്രമേ ചേർക്കാൻ പറ്റൂ.",
	"This photo has no work entry to go with it.": "ഈ Photo ഏത് ജോലിയുടേതാണ് എന്ന് കണ്ടില്ല.",
	"Only a supervisor can do this.": "ഇത് സൂപ്പർവൈസർക്ക് മാത്രമേ പറ്റൂ.",
	"End time must be after start time.": "നിർത്തിയ സമയം തുടങ്ങിയതിന് ശേഷം ആകണം.",
	"This worker has a job running since {0}. Stop it first.":
		"ഈ ജോലിക്കാരന്റെ ഒരു Job {0} മുതൽ ഓടുന്നുണ്ട്. ആദ്യം അത് നിർത്തുക.",
	"Use the worker app for this.": "ഇതിന് ഫോണിലെ app ഉപയോഗിക്കുക.",
	"Row #{0}: Work Done must be one of: {1}": "വരി {0}: ചെയ്ത ജോലി ഇതിൽ ഒന്ന് ആകണം: {1}",
	"{0} logs their own work. Ask the manager to allow supervisor logging for them.":
		"{0} സ്വന്തം ജോലി സ്വയം ചേർക്കും. നിങ്ങൾക്ക് ചേർക്കണമെങ്കിൽ മാനേജരോട് പറയുക.",
	"Row {0}: From Time and To Time of {1} is overlapping with {2}":
		"ഈ സമയത്ത് വേറെ ജോലി ഉണ്ട് ({2}). സമയം നോക്കുക.",

	// materials
	"{0} is already finished": "{0} നേരത്തെ തീർന്നു.",
	"{0} is not a material of {1}": "{0} എന്ന സാധനം {1} ജോലിയുടേതല്ല.",
	"Enter how much to issue.": "എത്ര എടുക്കണം എന്ന് എഴുതുക.",
	"{0}: only {1} is still needed for {2}": "{0}: {2} ജോലിക്ക് ഇനി {1} മാത്രം മതി.",
	"There are no materials to issue for {0}": "{0} ജോലിക്ക് എടുക്കാൻ സാധനം ഒന്നുമില്ല.",
	"{0} does not have enough of these:": "{0} സ്റ്റോറിൽ ഇവ കുറവാണ്:",
	"{0}: need {1}, have {2}": "{0}: വേണ്ടത് {1}, ഉള്ളത് {2}",
	"{0} units of {1} needed in {2} to complete this transaction.":
		"{2} സ്റ്റോറിൽ {1} കുറവാണ്. {0} കൂടി വേണം.",
	"{0} units of {1} needed in {2} on {3} {4} for {5} to complete this transaction.":
		"{2} സ്റ്റോറിൽ {1} കുറവാണ്. {0} കൂടി വേണം.",
	"Enter how much to return": "എത്ര തിരികെ കൊടുക്കണം എന്ന് എഴുതുക.",
	"{0}: only {1} is in {2}": "{0}: {2}-ൽ {1} മാത്രമേ ഉള്ളൂ.",
	"Please set the WIP Warehouse in the Job Card": "ഈ Job-ന് പണി സ്റ്റോർ ഇല്ല. ഓഫീസിൽ പറയുക.",
	"Choose {0}": "സ്റ്റോർ സെറ്റ് ചെയ്തിട്ടില്ല ({0}). ഓഫീസിൽ പറയുക.",
	"{0} cannot be used as {1}": "{0} സ്റ്റോർ ഇതിന് പറ്റില്ല ({1}). ഓഫീസിൽ പറയുക.",
	"Set the stores for {0} in Coach Works Settings.":
		"{0} കമ്പനിക്ക് സ്റ്റോർ സെറ്റ് ചെയ്തിട്ടില്ല. ഓഫീസിൽ പറയുക.",

	// place
	"This place has no work store. Ask the office.":
		"ഈ സ്ഥലത്തിന് പണി സ്റ്റോർ ഇല്ല. ഓഫീസിൽ പറയുക.",
	"Not permitted": "ഇത് ചെയ്യാൻ നിങ്ങൾക്ക് അനുവാദമില്ല.",
	"{0} is given to a subcontractor, so its place cannot change.":
		"{0} പുറത്ത് പണിക്ക് കൊടുത്തതാണ്. സ്ഥലം മാറ്റാൻ പറ്റില്ല.",
	"Materials are already in {0}. Return them first.":
		"സാധനങ്ങൾ {0}-ൽ എത്തി. ആദ്യം അവ തിരികെ കൊടുക്കുക.",
	"Workstation {0} not found": "{0} എന്ന സ്ഥലം കണ്ടില്ല.",
	"The previous job's output is already in {0}.":
		"മുമ്പത്തെ പണി തീർന്ന് {0}-ൽ എത്തി. ഇനി സ്ഥലം മാറ്റാൻ പറ്റില്ല.",

	// finish
	"{0} is done by a subcontractor. It finishes when their work is received.":
		"{0} പുറത്താണ് ചെയ്യുന്നത്. അത് തിരികെ കിട്ടുമ്പോൾ തീരും.",
	"No time is recorded on {0} yet. Start the job first.":
		"{0} ജോലിയിൽ സമയം ഒന്നും ഇല്ല. ആദ്യം Job Start ചെയ്യുക.",
	"Finish {0} first.": "ആദ്യം {0} തീർക്കണം.",
	"{0}, complete the operation {1} before the operation {2}.": "ആദ്യം {1} തീർക്കണം.",
	"Issue the materials for {0} first.": "ആദ്യം {0} ജോലിയുടെ സാധനങ്ങൾ എടുക്കുക.",
	"Set the Default Operating Cost Account on company {0} first. The cost of each finished operation is booked to it.":
		"{0} കമ്പനിയുടെ അക്കൗണ്ട് സെറ്റ് ചെയ്തിട്ടില്ല. ഓഫീസിൽ പറയുക.",

	// QC
	"Quality Check starts when all the work is finished. This job is at {0}.":
		"എല്ലാ പണിയും തീർന്നാലേ QC തുടങ്ങാൻ പറ്റൂ. ഈ Job ഇപ്പോൾ {0}-ൽ ആണ്.",
	"Quality Check can be submitted when all the work is finished. This job is at {0}.":
		"എല്ലാ പണിയും തീർന്നാലേ QC Submit ചെയ്യാൻ പറ്റൂ. ഈ Job ഇപ്പോൾ {0}-ൽ ആണ്.",
	"The checklist {0} is missing. Ask the manager to set it up.":
		"{0} എന്ന QC ലിസ്റ്റ് ഇല്ല. മാനേജരോട് പറയുക.",
	"This job has no work started yet.": "ഈ Job-ൽ പണി തുടങ്ങിയിട്ടില്ല.",
	"The job's last operation has no Job Card.": "അവസാന പണിക്ക് Job Card ഇല്ല. ഓഫീസിൽ പറയുക.",
	"This Quality Check is already submitted.": "ഈ QC നേരത്തെ Submit ചെയ്തു.",
	"This point is not on this checklist. Open the checklist again.":
		"ഇത് ഈ QC ലിസ്റ്റിൽ ഇല്ല. ലിസ്റ്റ് വീണ്ടും തുറക്കുക.",
	"Choose OK or NOT OK.": "OK അല്ലെങ്കിൽ NOT OK തൊടുക.",
	"Mark every point first.": "ആദ്യം എല്ലാം മാർക്ക് ചെയ്യുക.",
	"Mark every point OK or NOT OK first. Not marked: {0}.":
		"ആദ്യം എല്ലാം OK അല്ലെങ്കിൽ NOT OK മാർക്ക് ചെയ്യുക. ബാക്കി: {0}.",
	"Pick the Overall Result: PASS, FAIL or REWORK REQUIRED.":
		"PASS, FAIL, REWORK REQUIRED ഇതിൽ ഒന്ന് തൊടുക.",
	"Point {0} is NOT OK, so the result cannot be PASS.":
		"{0} NOT OK ആണ്. അതുകൊണ്ട് PASS കൊടുക്കാൻ പറ്റില്ല.",
	"A photo goes only with a NOT OK point.": "NOT OK ആയതിന് മാത്രമേ Photo ചേർക്കാൻ പറ്റൂ.",

	// from Frappe, on any call
	"Error: {0} ({1}) has been modified after you have opened it. Please refresh to get the latest document.":
		"ഇത് ഇപ്പോൾ വേറെ ആൾ മാറ്റി. പുതുക്കി വീണ്ടും നോക്കുക.",
	"No permission for {0}": "ഇത് ചെയ്യാൻ നിങ്ങൾക്ക് അനുവാദമില്ല ({0}).",
};

const UNKNOWN = "ഇത് ചെയ്യാൻ പറ്റിയില്ല. ഇത് ഓഫീസിൽ കാണിക്കുക:";

// each English text as a pattern, with the numbers of its {n} in the order they stand; the most
// exact first, so "Choose {0}" does not take "Choose OK or NOT OK."
const PATTERNS = Object.entries(ML)
	.map(([english, malayalam]) => {
		const order = [];
		const pattern = english
			.replace(/[.*+?^$()|[\]\\]/g, "\\$&")
			.replace(/\{(\d+)\}/g, (whole, number) => {
				order.push(number);
				return "(.+?)";
			});
		return { pattern: new RegExp(`^${pattern}$`), order, malayalam };
	})
	.sort((a, b) => a.order.length - b.order.length);

function translated(line) {
	for (const { pattern, order, malayalam } of PATTERNS) {
		const found = pattern.exec(line);
		if (!found) continue;
		return malayalam.replace(/\{(\d+)\}/g, (whole, n) => found[order.indexOf(n) + 1]);
	}
	return null;
}

// A plain server text in the phone's language. A text of several lines (a list of short items) is
// looked up line by line.
export function serverText(text) {
	if (!text || getLang() !== "ml") return text || "";
	let known = false;
	const lines = text.split("\n").map((line) => {
		const own = translated(line.trim());
		if (own !== null) known = true;
		return own ?? line;
	});
	if (known) return lines.join("\n");
	// already Malayalam: a text of the phone itself, kept with an action that was not sent
	if (/[\u0D00-\u0D7F]/.test(text)) return text;
	return `${UNKNOWN}\n${text}`;
}
