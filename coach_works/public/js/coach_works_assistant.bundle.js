// Coach Works Assistant: a chat panel on the right of the desk.
// Everything the model writes is untrusted: it is escaped before it is shown, links are built
// with .text(), and a record is opened only through frappe.set_route.
(function () {
	const boot = (frappe.boot && frappe.boot.coach_works_assistant) || {};
	if (!boot.enabled) return;

	const API = "coach_works.assistant.api.";
	const STORE_PREFIX = "coach_works_assistant:";
	const MOBILE_WIDTH = 640;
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
	let loading = false;
	let load_id = 0;
	let $panel, $messages, $input, $send, $chips, $context, $history;

	function is_mobile() {
		return window.innerWidth <= MOBILE_WIDTH; // same as the CSS max-width: 640px
	}

	// one key per user, so a shared office PC never opens the previous user's conversation
	function store_key() {
		return STORE_PREFIX + frappe.session.user;
	}

	// ---- server calls -------------------------------------------------------------------

	// Plain GET with the real HTTP status, so the panel can tell "gone" (403/404) from a
	// passing network error. Nothing here shows a popup.
	function get_json(method, args) {
		const query = $.param(args || {});
		return fetch("/api/method/" + method + (query ? "?" + query : ""), {
			credentials: "same-origin",
			headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token },
		}).then((response) =>
			response
				.json()
				.catch(() => ({}))
				.then((body) => ({ status: response.status, message: body.message, body: body }))
		);
	}

	function load_store() {
		try {
			return JSON.parse(localStorage.getItem(store_key())) || {};
		} catch (e) {
			return {};
		}
	}

	function save_store() {
		try {
			localStorage.setItem(
				store_key(),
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
		$input.attr("placeholder", "ചോദിക്കൂ… (ഉദാ: ഇന്ന് ഏത് വണ്ടി ready ആകും?)");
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
		const my_day = boot.my_day_chip || "My day";
		const list = on_job
			? ["ഈ ജോബ് എവിടെ എത്തി?", "What is left on this job?"]
			: [my_day, "Late jobs", "ഈ മാസം എത്ര വണ്ടി deliver ചെയ്തു?"];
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

	function add_assistant(text, links, basis) {
		const $b = $('<div class="cw-bubble cw-assistant-msg"></div>');
		$b.append($('<div class="cw-text"></div>').html(format_text(text)));
		(basis || []).slice(0, 3).forEach((b) => {
			if (!b || !b.doctype) return;
			const parts = [__("Based on:") + " " + String(b.doctype)];
			(b.filters || []).forEach((f) => parts.push(String(f)));
			if (b.total != null && b.shown != null && b.total > b.shown)
				parts.push(__("{0} of {1} shown", [b.shown, b.total]));
			const $line = $('<div class="cw-basis"></div>').text(parts.join(" · "));
			if (typeof b.open === "string" && b.open.indexOf("/app/") === 0) {
				$line.append(document.createTextNode(" · "));
				$('<a class="cw-basis-open"></a>')
					.text(__("Open list"))
					.attr("href", b.open)
					.on("click", () => {
						if (is_mobile()) set_open(false);
					})
					.appendTo($line);
			}
			$b.append($line);
		});
		if (links && links.length) {
			const $row = $('<div class="cw-links"></div>');
			links.forEach((link) => {
				if (!link || !link.doctype || !link.name) return;
				$('<button class="btn btn-xs btn-default cw-link"></button>')
					.text(String(link.label || link.name))
					.on("click", () => {
						if (is_mobile()) set_open(false);
						frappe.set_route("Form", link.doctype, link.name);
					})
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
			else add_assistant(m.content, m.links, m.basis);
		});
		// every render wipes the bubble, so put it back while the answer is still awaited
		if (state.waiting) show_thinking();
	}

	function load_conversation(name) {
		if (loading) return Promise.resolve();
		loading = true;
		const my_id = ++load_id;
		return get_json(API + "conversation", { name: name })
			.then((r) => {
				if (my_id !== load_id) return; // a newer load started: this answer is stale
				loading = false;
				if (state.conversation !== name) return; // the user moved to another conversation
				if (r.status === 403 || r.status === 404) {
					// an expired session also answers 403: let Frappe handle it and keep the conversation
					if (frappe.request.handle_session_expiry(r.body)) return;
					// not ours or gone (for example purged after 30 days): start fresh
					state.conversation = null;
					save_store();
					stop_waiting();
					return;
				}
				const doc = r.message;
				if (r.status !== 200 || !doc) return; // transient: keep the conversation, keep polling
				if (state.conversation !== doc.name) return;
				save_store();
				if (doc.pending) {
					if (!state.waiting) start_waiting();
				} else {
					stop_waiting();
				}
				render_conversation(doc);
				if (!doc.pending && $input) $input.trigger("focus");
			})
			.catch(() => {
				if (my_id === load_id) loading = false; // network error: the next poll tries again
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
		frappe.call({
			method: API + "ask",
			type: "POST",
			args: args,
			silent: true,
			callback: (r) => {
				if (!r || !r.message) return fail(__("Something went wrong. Please try again."));
				state.conversation = r.message.conversation;
				save_store();
				start_polling();
			},
			error: (xhr) => fail(error_text(xhr)),
		});
	}

	function fail(text) {
		stop_waiting();
		add_note(text);
	}

	// The server's own message, shown as a plain note in the panel
	function error_text(x) {
		// v16 passes the parsed body for a 417 and the jqXHR for other codes; 403/404 pass nothing
		const body = (x && x.responseJSON) || x || {};
		let text = "";
		try {
			const raw = body._server_messages;
			if (raw) {
				const items = typeof raw === "string" ? JSON.parse(raw) : raw;
				text = items
					.map((item) => {
						let m = item;
						try {
							m = typeof item === "string" ? JSON.parse(item) : item;
						} catch (e) {
							m = item;
						}
						return frappe.utils.strip_html(String((m && m.message) || m || ""));
					})
					.filter(Boolean)
					.join(" ");
			}
		} catch (e) {
			text = "";
		}
		if (!text && typeof body.exception === "string") {
			text = frappe.utils.strip_html(body.exception.split(":").slice(1).join(":").trim());
		}
		if (!text && typeof body.exc === "string") text = "";
		return text || __("Something went wrong. Please try again.");
	}

	function set_waiting(on) {
		const was = state.waiting;
		state.waiting = on;
		if ($send) $send.prop("disabled", on);
		if ($input) $input.prop("disabled", on);
		render_chips();
		if (was && !on && state.open && $input) $input.trigger("focus");
	}

	function start_waiting() {
		set_waiting(true);
		if (!$messages.find(".cw-thinking").length) show_thinking();
		if (!state.timer) start_polling();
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
			loading = false;
			load_conversation(state.conversation);
		}
	}

	// ---- history ------------------------------------------------------------------------

	function toggle_history() {
		if (!$history.prop("hidden")) {
			$history.prop("hidden", true);
			return;
		}
		get_json(API + "conversations")
			.then((r) => {
				if (r.status !== 200) throw new Error("history");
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
							state.conversation = row.name;
							loading = false;
							load_conversation(row.name);
						})
						.appendTo($history);
				});
				$history.prop("hidden", false);
			})
			.catch(() => {
				add_note(__("Could not load the history. Please try again."));
			});
	}

	// ---- the Ask AI button next to the page title ---------------------------------------

	function add_button() {
		$(".cw-ask-btn").remove();
		const $btn = $('<button class="btn btn-default btn-sm cw-ask-btn"></button>')
			.text(__("Ask AI"))
			.attr("title", "Alt+A")
			.on("click", toggle);
		// v16 page header: the visible page's .page-actions
		const $actions = $(".page-container:visible .page-head .page-actions").first();
		if ($actions.length) {
			$actions.prepend($btn);
		} else {
			// only for pages with no page head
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
		// Escape closes the panel, also while waiting, unless a dialog is open
		$(document).on("keydown", (e) => {
			if (e.key === "Escape" && state.open && !$(".modal.show").length) set_open(false);
		});
		frappe.realtime.on("coach_works_assistant", on_realtime);
		$(document).on("page-change", on_page_change);
		frappe.ui.keys.add_shortcut({
			shortcut: "alt+a",
			action: () => {
				toggle();
				// nothing returned: v16 then calls preventDefault
			},
			description: __("Coach Works Assistant"),
			ignore_inputs: true,
		});
		on_page_change();
		const saved = load_store();
		if (saved.conversation) state.conversation = saved.conversation;
		if (saved.open && !is_mobile()) set_open(true);
	}

	$(document).on("app_ready", init);
})();
