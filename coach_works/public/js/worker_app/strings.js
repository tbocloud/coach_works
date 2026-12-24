// Every text of the phone page, in Malayalam (default) and English. Both use the same keys.
// The Malayalam is everyday speech; English words the staff already use (Job, Start, Stop,
// Photo, PIN) are kept as they are.
const LANG_KEY = "cw_lang";

export const STRINGS = {
	ml: {
		hello: "നമസ്കാരം, {name}",
		todays_work: "ഇന്നത്തെ ജോലി",
		place: "സ്ഥലം: {place}",
		no_place: "നിങ്ങളുടെ സ്ഥലം സെറ്റ് ചെയ്യാൻ ഓഫീസിൽ പറയുക.",
		no_cards: "ഇപ്പോൾ Job ഒന്നുമില്ല.",
		phone: "ഫോൺ നമ്പർ",
		pin: "PIN (4 അക്കം)",
		login: "കയറുക",
		login_wait: "നോക്കുന്നു...",
		office_login: "ഓഫീസ് ലോഗിൻ",
		need_phone_pin: "ഫോൺ നമ്പറും 4 അക്ക PIN-ഉം നൽകുക.",
		login_again: "വീണ്ടും കയറുക. അയക്കാനുള്ളവ ഫോണിൽ ഉണ്ട്.",
		not_staff: "ഈ app പണിശാലയിലെ ജോലിക്കാർക്ക് മാത്രം.",
		start: "▶ Start",
		stop: "■ Stop",
		working_now: "ഇപ്പോൾ ചെയ്യുന്നു",
		today_time: "ഇന്ന് {time}",
		blocked: "ആദ്യം {op} തീർക്കണം",
		will_send: "സേവ് ചെയ്യും",
		confirm_switch: "മറ്റേ Job നിർത്തണോ?",
		confirm_switch_detail: "{job} നിർത്തി, ഇത് തുടങ്ങും.",
		yes: "ശരി",
		no: "വേണ്ട",
		what_done: "എന്ത് ചെയ്തു?",
		choose_what_done: "എന്ത് ചെയ്തു എന്ന് തൊടുക.",
		photo: "Photo (വേണമെങ്കിൽ)",
		take_photo: "Photo എടുക്കുക",
		remove_photo: "Photo മാറ്റുക",
		photo_failed: "Photo തുറക്കാൻ പറ്റിയില്ല.",
		remark: "കുറിപ്പ് (വേണമെങ്കിൽ)",
		save_stop: "Stop സേവ് ചെയ്യുക",
		cancel: "വേണ്ട",
		offline: "നെറ്റ് ഇല്ല. നെറ്റ് വന്നാൽ അയക്കും.",
		offline_list: "നെറ്റ് ഇല്ല. പഴയ ലിസ്റ്റ് ആണ് കാണിക്കുന്നത്.",
		waiting: "{n} എണ്ണം അയക്കാനുണ്ട്",
		not_sent: "അയച്ചില്ല. സൂപ്പർവൈസറോട് പറയുക.",
		dismiss: "ശരി, മാറ്റുക",
		load_failed: "ലിസ്റ്റ് കിട്ടിയില്ല. പുതുക്കുക അമർത്തുക.",
		server_error: "സെർവറിൽ പ്രശ്നം.",
		save_failed: "ഈ ഫോണിൽ സേവ് ചെയ്യാൻ പറ്റിയില്ല. വീണ്ടും നോക്കുക.",
		server_gave_up: "സെർവറിൽ ഇത് സേവ് ആയില്ല. സൂപ്പർവൈസറോട് പറയുക.",
		unsent_on_phone: "ഈ ഫോണിൽ അയക്കാത്ത ജോലി ഉണ്ട്. വേറെ ആൾ കയറിയാൽ അത് പോകും.",
		unsent_switch: "മുമ്പത്തെ ആളുടെ അയക്കാത്ത {n} ജോലി ഈ ഫോണിൽ നിന്ന് പോകും. തുടരണോ?",
		server_save_failed: "സെർവറിൽ ഇത് സേവ് ആയില്ല. വീണ്ടും നോക്കുക.",
		photo_not_sent: "Stop സേവ് ആയി, പക്ഷേ Photo അയക്കാൻ പറ്റിയില്ല.",
		no_network: "നെറ്റ് ഇല്ല.",
		menu: "മെനു",
		language: "ഭാഷ",
		refresh: "പുതുക്കുക",
		logout: "Log out",
		logout_waiting: "{n} എണ്ണം ഇനിയും അയച്ചിട്ടില്ല. Log out ചെയ്താൽ അവ പോകും. ചെയ്യണോ?",
		close: "അടയ്ക്കുക",
		action_start: "Start",
		action_stop: "Stop",
		action_log: "ജോലി ചേർക്കൽ",
		action_photo: "Photo",
		jobs_by_place: "സ്ഥലം തിരിച്ച് Job-കൾ",
		no_place_name: "സ്ഥലം ഇല്ല",
		since: "{time} മുതൽ",
		nobody_working: "ഇപ്പോൾ ആരും ഇല്ല",
		log_work: "ജോലി ചേർക്കുക",
		worker: "ജോലിക്കാരൻ",
		choose_worker: "ജോലിക്കാരനെ തിരഞ്ഞെടുക്കുക",
		no_workers: "ജോലി ചേർക്കാൻ പറ്റുന്ന ആരും ഇല്ല.",
		from_time: "തുടങ്ങിയ സമയം",
		to_time: "നിർത്തിയ സമയം",
		times_needed: "രണ്ട് സമയവും നൽകുക. നിർത്തിയ സമയം തുടങ്ങിയതിന് ശേഷം ആകണം.",
		time_future: "ഇപ്പോഴത്തെ സമയം കഴിഞ്ഞുള്ള സമയം പറ്റില്ല.",
		save: "സേവ് ചെയ്യുക",
		refused_list: "അയക്കാൻ പറ്റാത്തവ",
		log_photo_not_sent: "ജോലി ചേർത്തു, പക്ഷേ Photo അയക്കാൻ പറ്റിയില്ല.",
		needs_network: "നെറ്റ്‌വർക്ക് വേണം",
		result_unknown: "നടന്നോ എന്ന് അറിയില്ല. നെറ്റ് നോക്കി അതേ ബട്ടൺ വീണ്ടും അമർത്തുക.",
		please_wait: "ചെയ്യുന്നു, കാത്തിരിക്കുക...",
		done: "ശരിയായി ✓",
		materials: "സാധനങ്ങൾ",
		issue_title: "സ്റ്റോറിൽ നിന്ന് എടുക്കാൻ",
		issue: "എടുക്കുക",
		nothing_to_issue: "എടുക്കാൻ ഒന്നും ബാക്കിയില്ല.",
		return_title: "സ്റ്റോറിലേക്ക് തിരികെ കൊടുക്കാൻ",
		return_items: "തിരികെ കൊടുക്കുക",
		nothing_to_return: "തിരികെ കൊടുക്കാൻ ഒന്നുമില്ല.",
		quantity: "എത്ര",
		tick_items: "വേണ്ട സാധനം ടിക്ക് ചെയ്യുക.",
		enter_quantity: "എത്ര വേണം എന്ന് എഴുതുക: {item}",
		change_place: "സ്ഥലം",
		change_place_title: "സ്ഥലം മാറ്റുക",
		here_now: "ഇപ്പോൾ ഇവിടെ",
		move: "മാറ്റുക",
		no_other_place: "മാറ്റാൻ വേറെ സ്ഥലം ഇല്ല.",
		finish: "തീർക്കുക",
		finish_confirm: "{vehicle} — {operation} തീർക്കട്ടെ? ഈ കാർഡിൽ ഓടുന്ന ടൈമറുകൾ നിർത്തും.",
		unsent_on_card:
			"ഈ കാർഡിലെ കുറച്ച് ജോലി ഇനിയും അയച്ചിട്ടില്ല. അത് അയക്കുന്നത് വരെ കാത്തിരിക്കുക, എന്നിട്ട് തീർക്കുക.",
	},
	en: {
		hello: "Hello, {name}",
		todays_work: "Today's work",
		place: "Place: {place}",
		no_place: "Ask the office to set your place.",
		no_cards: "No jobs right now.",
		phone: "Phone number",
		pin: "PIN (4 digits)",
		login: "Log in",
		login_wait: "Checking...",
		office_login: "Office login",
		need_phone_pin: "Enter your phone number and 4-digit PIN.",
		login_again: "Please log in again. Your waiting items are kept on the phone.",
		not_staff: "This app is for workshop staff.",
		start: "▶ Start",
		stop: "■ Stop",
		working_now: "Working now",
		today_time: "Today {time}",
		blocked: "First finish {op}",
		will_send: "Will send",
		confirm_switch: "Stop the other job?",
		confirm_switch_detail: "{job} will stop and this one will start.",
		yes: "Yes",
		no: "No",
		what_done: "What did you do?",
		choose_what_done: "Tap what you did.",
		photo: "Photo (if you want)",
		take_photo: "Take photo",
		remove_photo: "Remove photo",
		photo_failed: "Could not open the photo.",
		remark: "Remark (if you want)",
		save_stop: "Save Stop",
		cancel: "Cancel",
		offline: "No network. Will send when the network is back.",
		offline_list: "No network. Showing the last list.",
		waiting: "{n} waiting to send",
		not_sent: "Not sent. Tell your supervisor.",
		dismiss: "Dismiss",
		load_failed: "Could not get the list. Tap Refresh.",
		server_error: "Server problem.",
		save_failed: "Could not save on this phone. Try again.",
		server_gave_up: "The server could not save this. Tell your supervisor.",
		unsent_on_phone:
			"There is unsent work on this phone. If another person logs in it will be lost.",
		unsent_switch: "{n} unsent jobs from the last person will be removed. Continue?",
		server_save_failed: "The server could not save this. Try again.",
		photo_not_sent: "The Stop was saved, but the photo could not be sent.",
		no_network: "No network.",
		menu: "Menu",
		language: "Language",
		refresh: "Refresh",
		logout: "Log out",
		logout_waiting: "{n} items are not sent yet. They will be lost if you log out. Log out?",
		close: "Close",
		action_start: "Start",
		action_stop: "Stop",
		action_log: "Log work",
		action_photo: "Photo",
		jobs_by_place: "Jobs by place",
		no_place_name: "No place",
		since: "since {time}",
		nobody_working: "Nobody working now",
		log_work: "Log work",
		worker: "Worker",
		choose_worker: "Choose a worker",
		no_workers: "No workers you can log for.",
		from_time: "Start time",
		to_time: "End time",
		times_needed: "Enter both times. The end must be after the start.",
		time_future: "A time later than now is not allowed.",
		save: "Save",
		refused_list: "Not sent",
		log_photo_not_sent: "The work was saved, but the photo could not be sent.",
		needs_network: "Needs network",
		result_unknown:
			"We do not know if this was done. Check the network and tap the same button again.",
		please_wait: "Please wait...",
		done: "Done ✓",
		materials: "Materials",
		issue_title: "To take from the store",
		issue: "Issue",
		nothing_to_issue: "Nothing left to issue.",
		return_title: "To give back to the store",
		return_items: "Return",
		nothing_to_return: "Nothing to return.",
		quantity: "Quantity",
		tick_items: "Tick the items first.",
		enter_quantity: "Enter how much: {item}",
		change_place: "Place",
		change_place_title: "Change place",
		here_now: "Here now",
		move: "Move",
		no_other_place: "There is no other place to move to.",
		finish: "Finish",
		finish_confirm:
			"Finish {operation} for {vehicle}? Running timers on this card will be stopped.",
		unsent_on_card:
			"Some work on this card is not sent yet. Wait until it is sent, then finish.",
	},
};

export const LANGS = [
	["ml", "മലയാളം"],
	["en", "English"],
];

let lang = readLang();

function readLang() {
	try {
		const saved = window.localStorage.getItem(LANG_KEY);
		return saved && STRINGS[saved] ? saved : "ml";
	} catch (e) {
		return "ml";
	}
}

export function getLang() {
	return lang;
}

export function setLang(value) {
	if (!STRINGS[value]) return;
	lang = value;
	try {
		window.localStorage.setItem(LANG_KEY, value);
	} catch (e) {
		// private mode: the choice lasts until the page closes
	}
	document.documentElement.lang = value;
}

// t("hello", {name: "Raju"}): the text in the current language, with {name} filled in
export function t(key, params) {
	const text = STRINGS[lang][key] ?? STRINGS.en[key] ?? key;
	if (!params) return text;
	return text.replace(/\{(\w+)\}/g, (whole, name) =>
		name in params ? String(params[name]) : whole
	);
}
