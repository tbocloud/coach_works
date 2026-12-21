// Coach Works Assistant: a chat panel on the right of the desk.
// Everything the model writes is untrusted: it is escaped before it is shown, links are built
// with .text(), and a record is opened only through frappe.set_route.
(function () {
	const boot = (frappe.boot && frappe.boot.coach_works_assistant) || {};
	if (!boot.enabled) return;

	const API = "coach_works.assistant.api.";
	const STORE_KEY = "coach_works_assistant";
	const POLL_MS = 5000;
	const POLL_MAX_MS = 3 * 60 * 1000;
	const NOT_SET_UP = "AI is not set up yet. Ask your administrator.";

	// Hide Flow as early as possible, and again when the desk is ready
	function hide_flow() {
		document.body && document.body.classList.add("cw-assistant-on");
		if (frappe.flow) frappe.flow.can_offer = () => false;
	}
	hide_flow();
	$(function () {
		hide_flow();
	});
	$(document).on("app_ready", hide_flow);

	if (!boot.allowed) return;

	const state = {
		open: false,
		conversation: null,
		waiting: false,
		context: null,
		context_removed: null,
		timer: null,
		poll_started: 0,
	};
	let $panel, $messages, $input, $send, $chips, $context, $history;

	function load_store() {
		try {
			return JSON.parse(localStorage.getItem(STORE_KEY)) || {};
		} catch (e) {
			return {};
		}
	}

	function save_store() {
		try {
			localStorage.setItem(
				STORE_KEY,
				JSON.stringify({ open: state.open, conversation: state.conversation })
			);
		} catch (e) {
			// storage can be blocked; the panel still works
		}
	}

	// ---- text safety --------------------------------------------------------------------

	// Escape first, then add only <b>, <br> and <ul><li>. No links, no raw model HTML.
	function format_text(text) {
		const lines = frappe.utils.escape_html(text || "").split("\n");
		let html = "";
		let in_list = false;
		lines.forEach((line) => {
			const item = line.match(/^\s*[-*•]\s+(.*)$/);
			if (item) {
				if (!in_list) html += "<ul>";
				in_list = true;
				html += "<li>" + bold(item[1]) + "</li>";
				return;
			}
			if (in_list) html += "</ul>";
			in_list = false;
			html += bold(line) + "<br>";
		});
		if (in_list) html += "</ul>";
		return html.replace(/(<br>)+$/, "");
	}

	function bold(escaped) {
		return escaped.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
	}

	// ---- building the panel -------------------------------------------------------------

	function build() {
		if ($panel) return;
		$panel = $(`
			<aside class="cw-assistant" aria-label="Coach Works Assistant" hidden>
				<div class="cw-head">
					<div class="cw-head-text">
						<div class="cw-title"></div>
						<div class="cw-subtitle"></div>
					</div>
					<button class="btn btn-xs btn-default cw-history-btn"></button>
					<button class="btn btn-xs btn-default cw-close" aria-label="Close">&times;</button>
				</div>
				<div class="cw-history" hidden></div>
				<div class="cw-context" hidden></div>
				<div class="cw-messages" aria-live="polite"></div>
				<div class="cw-chips"></div>
				<div class="cw-input">
					<textarea class="form-control" rows="2"></textarea>
					<button class="btn btn-primary btn-sm cw-send"></button>
				</div>
				<div class="cw-note text-muted"></div>
			</aside>
		`).appendTo(document.body);

		$panel.find(".cw-title").text(__("Coach Works Assistant"));
		$panel.find(".cw-subtitle").text("മലയാളത്തിലോ ഇംഗ്ലീഷിലോ ചോദിക്കാം");
		$panel.find(".cw-history-btn").text(__("History"));
		$panel.find(".cw-send").text(__("Send"));
		$panel
			.find(".cw-note")
			.text("AI ഒന്നും സ്വയം save ചെയ്യില്ല — ഓരോ മാറ്റവും നിങ്ങൾ confirm ചെയ്യണം.");
		$messages = $panel.find(".cw-messages");
		$input = $panel.find("textarea");
		$send = $panel.find(".cw-send");
		$chips = $panel.find(".cw-chips");
		$context = $panel.find(".cw-context");
		$history = $panel.find(".cw-history");

		$panel.find(".cw-close").on("click", () => set_open(false));
		$panel.find(".cw-history-btn").on("click", toggle_history);
		$send.on("click", () => send($input.val()));
		$input.on("keydown", (e) => {
			if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
				e.preventDefault();
				send($input.val());
			}
		});

		if (!boot.configured) {
			show_not_set_up();
		}
	}

	function show_not_set_up() {
		$panel.find(".cw-input, .cw-chips, .cw-history-btn").hide();
		const $note = $('<div class="cw-bubble cw-assistant-msg"></div>').text(__(NOT_SET_UP));
		if (boot.is_manager) {
			const $link = $('<a href="#" class="cw-settings-link"></a>').text(
				__("Open Coach Works AI Settings")
			);
			$link.on("click", (e) => {
				e.preventDefault();
				frappe.set_route("Form", "Coach Works AI Settings");
			});
			$note.append("<br>").append($link);
		}
		$messages.empty().append($note);
	}

	// ---- open, close, route -------------------------------------------------------------

	function set_open(open) {
		build();
		state.open = open;
		$panel.prop("hidden", !open);
		document.body.classList.toggle("cw-assistant-open", open);
		save_store();
		if (open) {
			refresh_context();
			render_chips();
			if (boot.configured) $input.trigger("focus");
			if (state.conversation && !$messages.children().length) {
				load_conversation(state.conversation);
			}
		}
	}

	function toggle() {
		set_open(!state.open);
	}

	function current_form() {
		const route = frappe.get_route() || [];
		if (route[0] === "Form" && route[1] && route[2]) {
			return { doctype: route[1], name: route[2] };
		}
		return null;
	}

	function refresh_context() {
		if (!$panel) return;
		const form = current_form();
		const key = form && form.doctype + "/" + form.name;
		if (!form || state.context_removed === key) {
			state.context = null;
		} else {
			state.context = form;
		}
		$context.empty();
		if (state.context) {
			const $chip = $('<span class="cw-chip-context"></span>').text(
				__("Looking at: {0} {1}", [state.context.doctype, state.context.name])
			);
			const $x = $('<button class="cw-chip-x" aria-label="Remove"></button>').text("×");
			$x.on("click", () => {
				state.context_removed = key;
				refresh_context();
			});
			$context.append($chip.append($x)).prop("hidden", false);
		} else {
			$context.prop("hidden", true);
		}
		render_chips();
	}

	function render_chips() {
		if (!$chips) return;
		$chips.empty();
		if (!boot.configured || state.waiting) return;
		const on_job = state.context && state.context.doctype === "Coach Job";
		const list = on_job
			? ["ഈ ജോബ് എവിടെ എത്തി?", "What is left on this job?"]
			: ["Late jobs", "ഈ മാസം എത്ര വണ്ടി deliver ചെയ്തു?"];
		list.forEach((text) => {
			$('<button class="btn btn-xs btn-default cw-suggestion"></button>')
				.text(text)
				.on("click", () => send(text))
				.appendTo($chips);
		});
	}

	// ---- messages -----------------------------------------------------------------------

	function add_user(text) {
		const $b = $('<div class="cw-bubble cw-user-msg"></div>').html(
			frappe.utils.escape_html(text)
		);
		$messages.append($b);
		scroll_down();
	}

	function add_assistant(text, links) {
		const $b = $('<div class="cw-bubble cw-assistant-msg"></div>');
		$b.append($('<div class="cw-text"></div>').html(format_text(text)));
		if (links && links.length) {
			const $row = $('<div class="cw-links"></div>');
			links.forEach((link) => {
				if (!link || !link.doctype || !link.name) return;
				$('<button class="btn btn-xs btn-default cw-link"></button>')
					.text(String(link.label || link.name))
					.on("click", () => frappe.set_route("Form", link.doctype, link.name))
					.appendTo($row);
			});
			$b.append($row);
		}
		$messages.append($b);
		scroll_down();
	}

	function add_note(text) {
		$messages.append(
			$('<div class="cw-bubble cw-assistant-msg cw-note-msg"></div>').text(text)
		);
		scroll_down();
	}

	function show_thinking() {
		$messages.find(".cw-thinking").remove();
		$messages.append(
			$('<div class="cw-bubble cw-assistant-msg cw-thinking"></div>').text(__("Thinking…"))
		);
		scroll_down();
	}

	function scroll_down() {
		$messages.scrollTop($messages[0].scrollHeight);
	}

	function render_conversation(doc) {
		$messages.empty();
		(doc.messages || []).forEach((m) => {
			if (m.role === "user") add_user(m.content);
			else add_assistant(m.content, m.links);
		});
	}

	function load_conversation(name, done) {
		return frappe
			.call({ method: API + "conversation", args: { name: name } })
			.then((r) => {
				const doc = r.message;
				if (!doc) return;
				state.conversation = doc.name;
				save_store();
				render_conversation(doc);
				const last = (doc.messages || []).slice(-1)[0];
				const answered = !last || last.role !== "user";
				if (answered) stop_waiting();
				else if (!state.waiting) start_waiting();
				if (done) done(answered);
			})
			.catch(() => {
				// a conversation that is gone or not ours: start fresh
				if (state.conversation === name) {
					state.conversation = null;
					save_store();
				}
				stop_waiting();
			});
	}

	// ---- asking -------------------------------------------------------------------------

	function send(text) {
		text = (text || "").trim();
		if (!text || state.waiting || !boot.configured) return;
		$input.val("");
		add_user(text);
		set_waiting(true);
		show_thinking();
		const args = { message: text, conversation: state.conversation || null };
		if (state.context) {
			args.context_doctype = state.context.doctype;
			args.context_name = state.context.name;
		}
		frappe
			.call({ method: API + "ask", type: "POST", args: args, error: () => {} })
			.then((r) => {
				if (!r || !r.message) return stop_waiting();
				state.conversation = r.message.conversation;
				save_store();
				start_polling();
			})
			.catch((err) => {
				stop_waiting();
				$messages.find(".cw-thinking").remove();
				add_note(error_text(err));
			});
	}

	// The server's own message, shown as a plain note in the panel
	function error_text(err) {
		let text = "";
		try {
			const raw = err && err.responseJSON && err.responseJSON._server_messages;
			if (raw) {
				const first = JSON.parse(JSON.parse(raw)[0]);
				text = $("<div>").html(first.message).text();
			}
		} catch (e) {
			text = "";
		}
		return text || __("Something went wrong. Please try again.");
	}

	function set_waiting(on) {
		state.waiting = on;
		if ($send) $send.prop("disabled", on);
		if ($input) $input.prop("disabled", on);
		render_chips();
	}

	function start_waiting() {
		set_waiting(true);
		if (!$messages.find(".cw-thinking").length) show_thinking();
		start_polling();
	}

	function stop_waiting() {
		clearInterval(state.timer);
		state.timer = null;
		$messages && $messages.find(".cw-thinking").remove();
		set_waiting(false);
	}

	// Realtime is the fast path. Polling is the safety net when it is down.
	function start_polling() {
		clearInterval(state.timer);
		state.poll_started = Date.now();
		state.timer = setInterval(() => {
			if (Date.now() - state.poll_started > POLL_MAX_MS) {
				stop_waiting();
				add_note(__("The answer is taking too long. Please try again."));
				return;
			}
			if (state.conversation) load_conversation(state.conversation);
		}, POLL_MS);
	}

	function on_realtime(data) {
		if (!data || !state.conversation || data.conversation !== state.conversation) return;
		if (data.state === "done" || data.state === "error") {
			load_conversation(state.conversation);
		}
	}

	// ---- history ------------------------------------------------------------------------

	function toggle_history() {
		if (!$history.prop("hidden")) {
			$history.prop("hidden", true);
			return;
		}
		frappe.call({ method: API + "conversations" }).then((r) => {
			$history.empty();
			const $new = $('<button class="btn btn-xs btn-default cw-history-item"></button>')
				.text(__("New conversation"))
				.on("click", () => {
					stop_waiting();
					state.conversation = null;
					save_store();
					$messages.empty();
					$history.prop("hidden", true);
					render_chips();
				});
			$history.append($new);
			(r.message || []).forEach((row) => {
				$('<button class="btn btn-xs btn-default cw-history-item"></button>')
					.text(row.title || row.name)
					.on("click", () => {
						$history.prop("hidden", true);
						stop_waiting();
						load_conversation(row.name);
					})
					.appendTo($history);
			});
			$history.prop("hidden", false);
		});
	}

	// ---- the Ask AI button next to the page title ---------------------------------------

	function add_button() {
		$(".cw-ask-btn").remove();
		const $btn = $('<button class="btn btn-xs btn-default cw-ask-btn"></button>')
			.text(__("Ask AI"))
			.attr("title", "Ctrl+J")
			.on("click", toggle);
		const $title = $(".page-container:visible .page-head .title-area .title-text").first();
		if ($title.length) {
			$btn.insertAfter($title);
		} else {
			$btn.addClass("cw-ask-floating").appendTo(document.body);
		}
	}

	function on_page_change() {
		// wait a tick so the new page's header exists
		setTimeout(() => {
			add_button();
			refresh_context();
		}, 100);
	}

	// ---- start --------------------------------------------------------------------------

	function init() {
		hide_flow();
		frappe.realtime.on("coach_works_assistant", on_realtime);
		$(document).on("page-change", on_page_change);
		frappe.ui.keys.add_shortcut({
			shortcut: "ctrl+j",
			action: () => {
				toggle();
				return false;
			},
			description: __("Coach Works Assistant"),
		});
		on_page_change();
		const saved = load_store();
		if (saved.conversation) state.conversation = saved.conversation;
		if (saved.open) set_open(true);
	}

	$(document).on("app_ready", init);
})();
