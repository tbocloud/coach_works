// The screens of the phone page: login, the worker's cards, and the supervisor's cards by place.
// Server and user text is only ever put on the page as text (h() makes text nodes), never as HTML.
import { t } from "./strings";
import * as store from "./store";
import * as queue from "./queue";
import { resizePhoto } from "./photo";
import { cardActions, openReworkDoneSheet } from "./supervisor_actions";
import { loadQc, qcPanel, startQc } from "./qc";
import { unsentChecklists } from "./qc_kept";
import { keptRequest, startRequest, waitingPanel } from "./whatsapp_login";

const TICK_MS = 10 * 1000;
const FUTURE_SLACK_MS = 60 * 1000;
const REMARK_MAX = 140;

const state = {
	boot: {},
	role: "guest",
	root: null,
	data: null,
	fromCache: false,
	// the last list fetch got a server error (5xx or 429): the kept list is shown, as offline
	serverDown: false,
	loadError: null,
	rows: [],
	needLogin: false,
	loginDrawn: false,
	// the person chose the PIN on the login screen
	usePin: false,
	// the supervisor's tab: "cards" or "qc"
	tab: "cards",
};

// ---------- small helpers ----------

// h("div", {class: "x", onclick: fn}, "text", child): an element; strings become text nodes
export function h(tag, props, ...children) {
	const el = document.createElement(tag);
	for (const [key, value] of Object.entries(props || {})) {
		if (value === null || value === undefined || value === false) continue;
		if (key === "class") el.className = value;
		else if (key.startsWith("on") && typeof value === "function") {
			el.addEventListener(key.slice(2), value);
		} else if (key === "value") el.value = value;
		else el.setAttribute(key, value === true ? "" : String(value));
	}
	append(el, children);
	return el;
}

export function append(el, children) {
	for (const child of children.flat(Infinity)) {
		if (child === null || child === undefined || child === false) continue;
		el.append(child instanceof Node ? child : document.createTextNode(String(child)));
	}
}

// "2026-12-23 10:05:00(.123)" from the server: a time on the phone's own clock face
export function parseServerTime(text) {
	const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(text || "");
	if (!m) return null;
	return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime();
}

export function formatDuration(ms) {
	const minutes = Math.max(0, Math.floor(ms / 60000));
	return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

function clock(ms) {
	if (ms === null || ms === undefined) return "";
	return new Date(ms).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

export function cardName(card) {
	return card.vehicle || card.job || card.job_card;
}

export function cardLabel(card) {
	const name = cardName(card);
	return card.operation ? `${name} · ${card.operation}` : name;
}

function actionName(method) {
	return (
		{
			start: t("action_start"),
			stop: t("action_stop"),
			log_for: t("action_log"),
			attach_photo: t("action_photo"),
			// as the server names them, in the list of refused actions
			log: t("action_log"),
			photo: t("action_photo"),
		}[method] || method
	);
}

// ---------- sheets (bottom dialogs) ----------

export function openSheet(title) {
	const body = h("div", { class: "cwp-sheet-body" });
	const sheet = h(
		"div",
		{ class: "cwp-sheet", role: "dialog", "aria-modal": "true", "aria-label": title },
		h("h2", { class: "cwp-sheet-title" }, title),
		body
	);
	const overlay = h("div", { class: "cwp-overlay" }, sheet);
	document.body.append(overlay);
	document.body.classList.add("cwp-locked");
	const close = () => {
		overlay.remove();
		if (!document.querySelector(".cwp-overlay")) document.body.classList.remove("cwp-locked");
	};
	return { body, close };
}

function infoSheet(text) {
	const { body, close } = openSheet(text);
	append(body, [
		h(
			"div",
			{ class: "cwp-actions" },
			h(
				"button",
				{ type: "button", class: "cwp-btn cwp-btn-primary", onclick: close },
				t("close")
			)
		),
	]);
}

function confirmSheet(title, detail) {
	return new Promise((resolve) => {
		const { body, close } = openSheet(title);
		const done = (answer) => {
			close();
			resolve(answer);
		};
		append(body, [
			detail ? h("p", { class: "cwp-sheet-text" }, detail) : null,
			h(
				"div",
				{ class: "cwp-actions" },
				h(
					"button",
					{
						type: "button",
						class: "cwp-btn cwp-btn-primary",
						onclick: () => done(true),
					},
					t("yes")
				),
				h(
					"button",
					{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: () => done(false) },
					t("no")
				)
			),
		]);
	});
}

// Big radio buttons; calls onPick(value). An option is a text, or {value, label, note} where a
// note marks the one that cannot be picked.
export function choiceList(name, options, onPick) {
	return h(
		"div",
		{ class: "cwp-choices", role: "radiogroup" },
		options.map((option) => {
			const { value, label, note } =
				typeof option === "string" ? { value: option, label: option } : option;
			return h(
				"label",
				{ class: "cwp-choice" + (note ? " cwp-choice-off" : "") },
				h("input", {
					type: "radio",
					name,
					value,
					disabled: Boolean(note),
					onchange: (event) => onPick(event.target.value),
				}),
				h("span", null, label),
				note ? h("span", { class: "cwp-badge" }, note) : null
			);
		})
	);
}

// The optional camera photo of the Stop and Log work sheets and of a QC point:
// {parts, blob(), busy()}. onChange runs when a photo starts and ends being made small, onProblem
// gets a text to show, onPhoto gets each new photo, or null when it is removed.
export function photoPicker({ onChange, onProblem, onPhoto = () => {}, photo = null }) {
	let busy = false;
	const preview = h("div", { class: "cwp-photo-preview" });
	const fileInput = h("input", {
		type: "file",
		accept: "image/*",
		capture: "environment",
		class: "cwp-hidden",
	});
	const showPhoto = () => {
		preview.replaceChildren();
		if (!photo) return;
		const url = URL.createObjectURL(photo);
		const img = h("img", { src: url, alt: "" });
		img.addEventListener("load", () => URL.revokeObjectURL(url));
		preview.append(
			img,
			h(
				"button",
				{
					type: "button",
					class: "cwp-btn cwp-btn-plain",
					onclick: () => {
						photo = null;
						showPhoto();
						onPhoto(null);
					},
				},
				t("remove_photo")
			)
		);
	};
	fileInput.addEventListener("change", async () => {
		const file = fileInput.files && fileInput.files[0];
		fileInput.value = "";
		if (!file) return;
		busy = true;
		onChange();
		onProblem("");
		let taken = null;
		try {
			taken = await resizePhoto(file);
		} catch (e) {
			// an earlier photo stays
			onProblem(t("photo_failed"));
		}
		busy = false;
		if (taken) {
			photo = taken;
			showPhoto();
			onPhoto(photo);
		}
		onChange();
	});
	showPhoto();
	return {
		parts: [
			h("h3", { class: "cwp-label" }, t("photo")),
			h(
				"button",
				{
					type: "button",
					class: "cwp-btn cwp-btn-plain",
					onclick: () => fileInput.click(),
				},
				t("take_photo")
			),
			fileInput,
			preview,
		],
		blob: () => photo,
		busy: () => busy,
	};
}

// ---------- data ----------

function listMethod() {
	return state.role === "supervisor" ? "supervisor_cards" : "my_cards";
}

async function refreshRows() {
	try {
		state.rows = await queue.items();
	} catch (e) {
		state.rows = [];
	}
	render();
}

async function loadCached() {
	try {
		const cached = await store.cacheGet(listMethod());
		if (cached && !state.data) {
			state.data = cached.data;
			state.fromCache = true;
		}
	} catch (e) {
		// no cache yet
	}
}

export async function load() {
	const startedAt = Date.now();
	try {
		const data = await queue.call(listMethod());
		state.data = data || {};
		state.fromCache = false;
		state.serverDown = false;
		state.loadError = null;
		queue.forgetSentBefore(startedAt);
		store.cacheSet(listMethod(), { data: state.data, at: Date.now() }).catch(() => null);
	} catch (error) {
		if (error.kind === "auth") state.needLogin = true;
		else if (error.kind === "network" || error.kind === "server") {
			// a server that is down or busy is shown like no network: the kept list stays
			state.serverDown = error.kind === "server";
			state.fromCache = Boolean(state.data);
			if (!state.data && error.kind === "server") state.loadError = t("load_failed");
		} else if (!state.data) state.loadError = error.message || t("load_failed");
	}
	render();
}

// The cards as the phone believes them now: the server list with the actions not yet in it
function workerCards() {
	const offset = queue.serverNow() - Date.now();
	const cards = ((state.data && state.data.cards) || []).map((card) => ({
		...card,
		since: card.running_since ? parseServerTime(card.running_since) : null,
		pending: false,
	}));
	const byName = new Map(cards.map((card) => [card.job_card, card]));
	const close = (card, when, pending) => {
		card.minutes_today += Math.max(0, Math.floor((when - card.since) / 60000));
		card.since = null;
		card.pending = card.pending || pending;
	};
	const rows = [
		...queue.sent(),
		...state.rows.filter((row) => row.status === "waiting" && row.method !== "attach_photo"),
	].sort((a, b) => a.seq - b.seq);
	for (const row of rows) {
		const card = byName.get(row.args.job_card);
		const when = Date.parse(row.args.at) + offset;
		const pending = row.status === "waiting";
		if (row.method === "start") {
			for (const other of cards) {
				if (other.since && other !== card) close(other, when, pending);
			}
			if (card) {
				if (!card.since) card.since = when;
				card.pending = card.pending || pending;
			}
		} else if (row.method === "stop" && card) {
			if (card.since) close(card, when, pending);
			card.pending = card.pending || pending;
		}
	}
	return cards;
}

// ---------- shared parts ----------

function header(title) {
	return h(
		"header",
		{ class: "cwp-header" },
		h("h1", { class: "cwp-title" }, title),
		h(
			"button",
			{ type: "button", class: "cwp-menu-btn", "aria-label": t("menu"), onclick: openMenu },
			"☰"
		)
	);
}

function banner() {
	const parts = [];
	if (!queue.isOnline() || state.serverDown)
		parts.push(
			h(
				"div",
				{ class: "cwp-banner cwp-banner-off" },
				// QC marks are not sent by themselves: they wait for Save
				t(state.tab === "qc" ? "no_network" : "offline")
			)
		);
	const waiting = state.rows.filter((row) => row.status === "waiting").length;
	if (waiting)
		parts.push(
			h("div", { class: "cwp-banner cwp-banner-wait" }, t("waiting", { n: waiting }))
		);
	for (const row of state.rows.filter((r) => r.status === "refused")) {
		parts.push(
			h(
				"div",
				{ class: "cwp-banner cwp-banner-refused", role: "alert" },
				h("strong", null, t("not_sent")),
				h("div", null, [actionName(row.method), row.label].filter(Boolean).join(" · ")),
				row.reason ? h("div", { class: "cwp-reason" }, reasonText(row.reason)) : null,
				h(
					"button",
					{
						type: "button",
						class: "cwp-btn cwp-btn-plain",
						onclick: () => queue.dismiss(row.seq),
					},
					t("dismiss")
				)
			)
		);
	}
	return h("div", { class: "cwp-banners", "aria-live": "polite" }, parts);
}

function listNotes() {
	return [
		state.fromCache && (!queue.isOnline() || state.serverDown)
			? h("p", { class: "cwp-note" }, t("offline_list"))
			: null,
		state.loadError ? h("p", { class: "cwp-note cwp-note-bad" }, state.loadError) : null,
		!state.data && !state.loadError && state.fromCache === false && !queue.isOnline()
			? h("p", { class: "cwp-note cwp-note-bad" }, t("load_failed"))
			: null,
	];
}

function timer(since) {
	if (!since) return null;
	return h(
		"span",
		{ class: "cwp-timer", "data-since": since },
		h("span", { class: "cwp-dot", "aria-hidden": "true" }),
		formatDuration(queue.serverNow() - since)
	);
}

function tick() {
	for (const el of document.querySelectorAll(".cwp-timer[data-since]")) {
		const since = Number(el.getAttribute("data-since"));
		el.lastChild.textContent = formatDuration(queue.serverNow() - since);
	}
}

// Why the server refused an action, as it is stored: maybe with markup
function reasonText(reason) {
	return queue.plainText(reason);
}

// Keep (or, if the phone cannot keep it, send at once) an action. Resolves with null when it is
// done, or with the text to show when nothing was saved, so the person can try again.
async function saveAction(method, args, extra) {
	let result;
	try {
		result = await queue.enqueue(method, args, extra);
	} catch (error) {
		if (error.kind === "auth") return t("login_again");
		if (error.kind === "refused") return error.reason || t("server_save_failed");
		if (error.kind === "server") return t("server_save_failed");
		return t("save_failed");
	}
	const answer = result.direct;
	if (answer) {
		// sent at once: show what the server said, as the queue banner would
		if (answer.refused) infoSheet(`${t("not_sent")} ${reasonText(answer.reason)}`.trim());
		else if (answer.photoFailed) {
			infoSheet(t(method === "log_for" ? "log_photo_not_sent" : "photo_not_sent"));
		}
	}
	return null;
}

// ---------- worker ----------

async function onStart(card, cards) {
	const other = cards.find((c) => c.since && c.job_card !== card.job_card);
	if (other) {
		const yes = await confirmSheet(
			t("confirm_switch"),
			t("confirm_switch_detail", { job: cardLabel(other) })
		);
		if (!yes) return;
	}
	const problem = await saveAction(
		"start",
		{ job_card: card.job_card },
		{ label: cardLabel(card) }
	);
	if (problem) infoSheet(problem);
}

function openStopSheet(card) {
	// the stop time is the moment Stop was pressed, not when the sheet is saved
	const at = new Date().toISOString();
	// every Save tap of this sheet is the same action (one client_id)
	const attempt = {};
	const options = card.work_done_options || [];
	let chosen = null;
	const { body, close } = openSheet(`${t("stop")} · ${cardLabel(card)}`);

	const error = h("p", { class: "cwp-error", role: "alert" });
	const save = h("button", { type: "button", class: "cwp-btn cwp-btn-stop" }, t("save_stop"));
	const remark = h("input", {
		type: "text",
		class: "cwp-input",
		maxlength: REMARK_MAX,
		autocomplete: "off",
	});

	const refresh = () => {
		save.disabled = photo.busy() || (options.length > 0 && !chosen);
	};
	const photo = photoPicker({
		onChange: refresh,
		onProblem: (text) => {
			error.textContent = text;
		},
	});

	save.addEventListener("click", async () => {
		if (options.length && !chosen) {
			error.textContent = t("choose_what_done");
			return;
		}
		save.disabled = true;
		error.textContent = "";
		// the sheet closes only once the Stop is kept, so nothing typed is lost
		const problem = await saveAction(
			"stop",
			{
				job_card: card.job_card,
				at,
				work_done: chosen || "",
				remark: remark.value.trim() || null,
			},
			{ label: cardLabel(card), photo: photo.blob(), attempt }
		);
		if (problem) {
			error.textContent = problem;
			refresh();
			return;
		}
		close();
	});

	append(body, [
		options.length
			? [
					h("h3", { class: "cwp-label" }, t("what_done")),
					choiceList("work_done", options, (value) => {
						chosen = value;
						error.textContent = "";
						refresh();
					}),
			  ]
			: null,
		photo.parts,
		h("label", { class: "cwp-label" }, t("remark"), remark),
		error,
		h(
			"div",
			{ class: "cwp-actions" },
			save,
			h(
				"button",
				{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: close },
				t("cancel")
			)
		),
	]);
	refresh();
}

// A rework card's badge and what to fix
function reworkPart(card) {
	if (!card.is_rework) return null;
	return [
		h("span", { class: "cwp-badge" }, t("rework")),
		h(
			"ul",
			{ class: "cwp-people" },
			(card.to_fix || []).map((line) => h("li", null, line))
		),
	];
}

function workerCard(card, cards) {
	const running = Boolean(card.since);
	const blocked = Boolean(card.blocked_by) && !running;
	const meta = [];
	if (running) meta.push(timer(card.since));
	else if (card.minutes_today > 0) {
		meta.push(
			h("span", null, t("today_time", { time: formatDuration(card.minutes_today * 60000) }))
		);
	}
	if (card.pending) meta.push(h("span", { class: "cwp-badge" }, t("will_send")));
	let classes = "cwp-card";
	if (running) classes += " cwp-card-running";
	if (blocked) classes += " cwp-card-blocked";
	return h(
		"article",
		{ class: classes },
		h("div", { class: "cwp-card-title" }, card.vehicle || card.job || card.job_card),
		card.operation ? h("div", { class: "cwp-card-op" }, card.operation) : null,
		card.workstation ? h("div", { class: "cwp-card-place" }, card.workstation) : null,
		reworkPart(card),
		running ? h("div", { class: "cwp-card-now" }, t("working_now")) : null,
		meta.length ? h("div", { class: "cwp-card-meta" }, meta) : null,
		blocked ? h("div", { class: "cwp-blocked" }, t("blocked", { op: card.blocked_by })) : null,
		running
			? h(
					"button",
					{
						type: "button",
						class: "cwp-btn cwp-btn-stop",
						onclick: () => openStopSheet(card),
					},
					t("stop")
			  )
			: h(
					"button",
					{
						type: "button",
						class: "cwp-btn cwp-btn-start",
						disabled: blocked,
						onclick: () => onStart(card, cards),
					},
					t("start")
			  ),
		card.is_rework && card.worked && !running && !card.pending
			? h(
					"button",
					{
						type: "button",
						class: "cwp-btn cwp-btn-primary",
						onclick: () => openReworkDoneSheet(card),
					},
					t("rework_done")
			  )
			: null
	);
}

function workerScreen() {
	const data = state.data || {};
	const name = data.name || state.boot.employee_name || "";
	const cards = workerCards();
	return [
		header(name ? t("hello", { name }) : "Coach Works"),
		banner(),
		h(
			"main",
			{ class: "cwp-main" },
			h("h2", { class: "cwp-h2" }, t("todays_work")),
			data.place ? h("p", { class: "cwp-place" }, t("place", { place: data.place })) : null,
			state.data && !data.place ? h("p", { class: "cwp-note" }, t("no_place")) : null,
			listNotes(),
			state.data && !cards.length ? h("p", { class: "cwp-empty" }, t("no_cards")) : null,
			h(
				"div",
				{ class: "cwp-cards" },
				cards.map((card) => workerCard(card, cards))
			)
		),
	];
}

// ---------- supervisor ----------

// "YYYY-MM-DD HH:MM:SS" of a moment on the site's clock (its time zone, not the phone's)
export function siteClock(ms, boot = state.boot) {
	if (boot.time_zone) {
		try {
			const parts = new Intl.DateTimeFormat("en-GB", {
				timeZone: boot.time_zone,
				year: "numeric",
				month: "2-digit",
				day: "2-digit",
				hour: "2-digit",
				minute: "2-digit",
				second: "2-digit",
				hourCycle: "h23",
			}).formatToParts(new Date(ms));
			const p = Object.fromEntries(parts.map((part) => [part.type, part.value]));
			return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${p.second}`;
		} catch (e) {
			// an unknown zone name: use the offset below
		}
	}
	const shifted = new Date(ms + (Number(boot.utc_offset_minutes) || 0) * 60000);
	return shifted.toISOString().slice(0, 19).replace("T", " ");
}

// A typed "HH:MM" as today's "YYYY-MM-DD HH:MM:00" on the site's clock
function timeInputValue(text) {
	const m = /^(\d{1,2}):(\d{2})$/.exec(text || "");
	if (!m) return null;
	const today = siteClock(queue.serverNow()).slice(0, 10);
	return `${today} ${m[1].padStart(2, "0")}:${m[2]}:00`;
}

function openLogSheet(card) {
	const workers = (state.data && state.data.workers) || [];
	const options = card.work_done_options || [];
	let chosen = null;
	// every Save tap of this sheet is the same action (one client_id)
	const attempt = {};
	const { body, close } = openSheet(`${t("log_work")} · ${cardLabel(card)}`);
	const worker = h(
		"select",
		{ class: "cwp-input" },
		h("option", { value: "" }, t("choose_worker")),
		workers.map((w) => h("option", { value: w.employee }, w.employee_name || w.employee))
	);
	const from = h("input", { type: "time", class: "cwp-input" });
	const to = h("input", { type: "time", class: "cwp-input" });
	const remark = h("input", {
		type: "text",
		class: "cwp-input",
		maxlength: REMARK_MAX,
		autocomplete: "off",
	});
	const error = h("p", { class: "cwp-error", role: "alert" });
	const save = h("button", { type: "button", class: "cwp-btn cwp-btn-primary" }, t("save"));
	const photo = photoPicker({
		onChange: () => {
			save.disabled = photo.busy();
		},
		onProblem: (text) => {
			error.textContent = text;
		},
	});

	save.addEventListener("click", async () => {
		const start = timeInputValue(from.value);
		const end = timeInputValue(to.value);
		if (!worker.value) {
			error.textContent = t("choose_worker");
			return;
		}
		if (!start || !end || end <= start) {
			error.textContent = t("times_needed");
			return;
		}
		// both are "YYYY-MM-DD HH:MM:SS" on the site's clock, so they compare as text
		if (end > siteClock(queue.serverNow() + FUTURE_SLACK_MS)) {
			error.textContent = t("time_future");
			return;
		}
		if (options.length && !chosen) {
			error.textContent = t("choose_what_done");
			return;
		}
		save.disabled = true;
		error.textContent = "";
		const problem = await saveAction(
			"log_for",
			{
				job_card: card.job_card,
				employee: worker.value,
				from_time: start,
				to_time: end,
				work_done: chosen || "",
				remark: remark.value.trim() || null,
			},
			{ label: cardLabel(card), photo: photo.blob(), attempt }
		);
		save.disabled = photo.busy();
		if (problem) {
			error.textContent = problem;
			return;
		}
		close();
	});

	append(body, [
		h("label", { class: "cwp-label" }, t("worker"), worker),
		h(
			"div",
			{ class: "cwp-row" },
			h("label", { class: "cwp-label" }, t("from_time"), from),
			h("label", { class: "cwp-label" }, t("to_time"), to)
		),
		options.length
			? [
					h("h3", { class: "cwp-label" }, t("what_done")),
					choiceList("log_work_done", options, (value) => {
						chosen = value;
						error.textContent = "";
					}),
			  ]
			: null,
		photo.parts,
		h("label", { class: "cwp-label" }, t("remark"), remark),
		error,
		h(
			"div",
			{ class: "cwp-actions" },
			save,
			h(
				"button",
				{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: close },
				t("cancel")
			)
		),
	]);
}

function supervisorCard(card, hasWorkers, waitingCards) {
	const running = card.running || [];
	const today = card.today || [];
	return h(
		"article",
		{ class: "cwp-card" + (card.blocked_by ? " cwp-card-blocked" : "") },
		h("div", { class: "cwp-card-title" }, card.vehicle || card.job || card.job_card),
		card.operation ? h("div", { class: "cwp-card-op" }, card.operation) : null,
		reworkPart(card),
		card.blocked_by
			? h("div", { class: "cwp-blocked" }, t("blocked", { op: card.blocked_by }))
			: null,
		waitingCards.has(card.job_card) ? h("span", { class: "cwp-badge" }, t("will_send")) : null,
		h(
			"ul",
			{ class: "cwp-people" },
			running.length
				? running.map((r) =>
						h(
							"li",
							{ class: "cwp-person-running" },
							timer(parseServerTime(r.since)),
							" ",
							r.employee_name || r.employee,
							" · ",
							t("since", { time: clock(parseServerTime(r.since)) })
						)
				  )
				: h("li", { class: "cwp-muted" }, t("nobody_working"))
		),
		today.length
			? h(
					"div",
					{ class: "cwp-today" },
					h("div", { class: "cwp-label" }, t("todays_work")),
					h(
						"ul",
						{ class: "cwp-people" },
						today.map((log) =>
							h(
								"li",
								null,
								`${log.employee_name || ""} ${clock(
									parseServerTime(log.from_time)
								)}–${clock(parseServerTime(log.to_time))}`,
								log.work_done ? ` · ${log.work_done}` : ""
							)
						)
					)
			  )
			: null,
		h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-primary",
				disabled: !hasWorkers || Boolean(card.blocked_by),
				onclick: () => openLogSheet(card),
			},
			t("log_work")
		),
		cardActions(card)
	);
}

function tabs() {
	const tab = (name, text) =>
		h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-plain" + (state.tab === name ? " cwp-on" : ""),
				"aria-pressed": String(state.tab === name),
				onclick: () => {
					state.tab = name;
					render();
					refreshTab();
				},
			},
			text
		);
	return h("nav", { class: "cwp-tabs" }, tab("cards", t("tab_cards")), tab("qc", t("tab_qc")));
}

function refreshTab() {
	return state.tab === "qc" ? loadQc() : load();
}

function supervisorScreen() {
	const data = state.data || {};
	const places = data.places || [];
	const refused = data.refused || [];
	const hasWorkers = Boolean((data.workers || []).length);
	const waitingCards = new Set(
		state.rows.filter((row) => row.status === "waiting").map((row) => row.args.job_card)
	);
	const name = state.boot.employee_name || "";
	const top = [header(name ? t("hello", { name }) : "Coach Works"), banner(), tabs()];
	if (state.tab === "qc") return [top, h("main", { class: "cwp-main" }, qcPanel())];
	return [
		top,
		h(
			"main",
			{ class: "cwp-main" },
			listNotes(),
			refused.length
				? h(
						"section",
						{ class: "cwp-refused-list" },
						h("h2", { class: "cwp-h2" }, t("refused_list")),
						h(
							"ul",
							{ class: "cwp-people" },
							refused.map((row) =>
								h(
									"li",
									null,
									h(
										"div",
										null,
										[row.employee_name, actionName(row.action), row.job_card]
											.filter(Boolean)
											.join(" · ")
									),
									row.reason
										? h("div", { class: "cwp-reason" }, reasonText(row.reason))
										: null
								)
							)
						)
				  )
				: null,
			h("h2", { class: "cwp-h2" }, t("jobs_by_place")),
			state.data && !hasWorkers ? h("p", { class: "cwp-note" }, t("no_workers")) : null,
			state.data && !places.length ? h("p", { class: "cwp-empty" }, t("no_cards")) : null,
			places.map((place) =>
				h(
					"section",
					{ class: "cwp-place-group" },
					h("h3", { class: "cwp-place-name" }, place.workstation || t("no_place_name")),
					h(
						"div",
						{ class: "cwp-cards" },
						(place.cards || []).map((card) =>
							supervisorCard(card, hasWorkers, waitingCards)
						)
					)
				)
			)
		),
	];
}

// ---------- login, not-staff, menu ----------

function redrawLogin() {
	state.loginDrawn = false;
	render();
}

// Logging in as another person removes the last person's unsent work: ask first
async function mayLogIn(phone10) {
	// a QC checklist with unsent marks or photos counts as one
	const unsentJobs =
		unsentChecklists() +
		state.rows.filter(
			(row) =>
				(row.status === "waiting" || row.status === "refused") &&
				row.method !== "attach_photo"
		).length;
	if (!unsentJobs || (await ownerPhone()) === phone10) return true;
	return confirmSheet(t("unsent_switch", { n: unsentJobs }));
}

async function loggedIn(phone10) {
	// whose phone number the work kept on this phone belongs to, from the next page on
	await store.cacheSet("login_phone", phone10).catch(() => null);
	// the new session's CSRF token comes with the page
	window.location.reload();
}

// A login form: `check(digits)` gives the text to show when something is missing, and
// `send(digits)` does the work.
function loginForm({ fields, phone, label, style, check, send }) {
	const error = h("p", { class: "cwp-error", role: "alert" });
	const submit = h("button", { type: "submit", class: `cwp-btn ${style}` }, label);
	const form = h("form", { class: "cwp-login", novalidate: true }, fields, error, submit);
	form.addEventListener("submit", async (event) => {
		event.preventDefault();
		const digits = phone.value.replace(/\D/g, "");
		error.textContent = check(digits) || "";
		if (error.textContent || !(await mayLogIn(digits.slice(-10)))) return;
		submit.disabled = true;
		submit.textContent = t("login_wait");
		try {
			await send(digits);
			return;
		} catch (e) {
			error.textContent =
				e.kind === "network" ? t("no_network") : e.text || t("server_error");
		}
		submit.disabled = false;
		submit.textContent = label;
	});
	return form;
}

function phoneInput() {
	return h("input", {
		type: "tel",
		inputmode: "numeric",
		autocomplete: "tel",
		class: "cwp-input cwp-input-big",
		maxlength: 16,
	});
}

function pinForm() {
	const phone = phoneInput();
	const pin = h("input", {
		type: "password",
		inputmode: "numeric",
		pattern: "[0-9]*",
		autocomplete: "current-password",
		class: "cwp-input cwp-input-big",
		maxlength: 4,
	});
	return loginForm({
		fields: [
			h("label", { class: "cwp-label" }, t("phone"), phone),
			h("label", { class: "cwp-label" }, t("pin"), pin),
		],
		phone,
		label: t("login"),
		style: "cwp-btn-primary",
		check: (digits) =>
			digits.length < 10 || !/^\d{4}$/.test(pin.value) ? t("need_phone_pin") : null,
		send: async (digits) => {
			await queue.login(digits, pin.value);
			await loggedIn(digits.slice(-10));
		},
	});
}

function whatsappForm() {
	const kept = keptRequest();
	if (kept) {
		return waitingPanel(kept, {
			onDone: () => loggedIn(kept.phone.slice(-10)),
			onAgain: redrawLogin,
		});
	}
	const phone = phoneInput();
	const form = loginForm({
		fields: h("label", { class: "cwp-label" }, t("phone"), phone),
		phone,
		label: t("wa_login"),
		style: "cwp-btn-whatsapp",
		check: (digits) => (digits.length < 10 ? t("wa_need_phone") : null),
		send: async (digits) => {
			const login = await startRequest(digits);
			form.replaceWith(
				waitingPanel(login, {
					onDone: () => loggedIn(digits.slice(-10)),
					onAgain: redrawLogin,
				})
			);
		},
	});
	return form;
}

function loginScreen() {
	const unsent =
		unsentChecklists() > 0 ||
		state.rows.some((row) => row.status === "waiting" || row.status === "refused");
	const whatsapp = Boolean(state.boot.whatsapp_login);
	return [
		h("header", { class: "cwp-header" }, h("h1", { class: "cwp-title" }, "Coach Works")),
		h(
			"main",
			{ class: "cwp-main" },
			state.needLogin ? h("p", { class: "cwp-note" }, t("login_again")) : null,
			unsent ? h("p", { class: "cwp-note cwp-note-bad" }, t("unsent_on_phone")) : null,
			whatsapp && !state.usePin ? whatsappForm() : pinForm(),
			whatsapp
				? h(
						"button",
						{
							type: "button",
							class: "cwp-btn cwp-btn-plain",
							onclick: () => {
								state.usePin = !state.usePin;
								redrawLogin();
							},
						},
						t(state.usePin ? "wa_use_whatsapp" : "wa_use_pin")
				  )
				: null,
			h("a", { class: "cwp-link", href: "/login?redirect-to=/cw" }, t("office_login"))
		),
	];
}

function notStaffScreen() {
	return [
		header("Coach Works"),
		h(
			"main",
			{ class: "cwp-main" },
			h("p", { class: "cwp-note cwp-note-bad" }, t("not_staff")),
			h(
				"button",
				{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: logout },
				t("logout")
			)
		),
	];
}

async function logout() {
	const waiting =
		unsentChecklists() + state.rows.filter((row) => row.status === "waiting").length;
	if (waiting && !(await confirmSheet(t("logout"), t("logout_waiting", { n: waiting })))) return;
	try {
		await queue.call("logout");
	} catch (e) {
		if (e.kind === "network") {
			infoSheet(t("no_network"));
			return;
		}
	}
	await store.clearAll().catch(() => null);
	await clearShellCaches();
	window.location.reload();
}

// The service worker's copies of the page: the next person starts from a fresh page
async function clearShellCaches() {
	if (!("caches" in window)) return;
	try {
		const keys = await window.caches.keys();
		await Promise.all(
			keys
				.filter((key) => key.startsWith("cw-shell-"))
				.map((key) => window.caches.delete(key))
		);
	} catch (e) {
		// nothing kept, or not allowed: the reload still works
	}
}

function openMenu() {
	const { body, close } = openSheet(t("menu"));
	append(body, [
		h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-plain",
				onclick: () => {
					close();
					queue.flush();
					refreshTab();
				},
			},
			t("refresh")
		),
		h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-plain",
				onclick: () => {
					close();
					logout();
				},
			},
			t("logout")
		),
		h(
			"button",
			{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: close },
			t("close")
		),
	]);
}

// ---------- drawing and start-up ----------

export function render() {
	if (!state.root) return;
	const loginNeeded = state.role === "guest" || state.needLogin;
	if (loginNeeded) {
		// drawn once, so typing is not lost when the network state changes
		if (state.loginDrawn) return;
		state.loginDrawn = true;
		state.root.replaceChildren(...loginScreen());
		return;
	}
	state.loginDrawn = false;
	let parts;
	if (state.role === "worker") parts = workerScreen();
	else if (state.role === "supervisor") parts = supervisorScreen();
	else parts = notStaffScreen();
	state.root.replaceChildren(...parts.flat(Infinity).filter(Boolean));
}

// The phone number of the person whose work is kept on this phone, when they logged in with a PIN
async function ownerPhone() {
	try {
		return await store.cacheGet("owner_phone");
	} catch (e) {
		return null;
	}
}

// The phone keeps one person's data: another person's queue and list are dropped
async function claimStore(user) {
	try {
		const owner = await store.cacheGet("owner");
		const loginPhone = await store.cacheGet("login_phone");
		if (owner && owner !== user) await store.clearAll();
		await store.cacheSet("owner", user);
		if (loginPhone) {
			await store.cacheSet("owner_phone", loginPhone);
			await store.cacheSet("login_phone", null);
		} else if (owner && owner !== user) {
			// a desk login: no phone number to go by
			await store.cacheSet("owner_phone", null);
		}
	} catch (e) {
		// IndexedDB not available: the page still works online
	}
}

function registerServiceWorker() {
	if (!("serviceWorker" in navigator)) return;
	navigator.serviceWorker.register("/cw-sw.js", { scope: "/cw" }).catch(() => null);
}

export async function startApp(root) {
	state.root = root;
	const bootEl = document.getElementById("cwp-boot");
	try {
		state.boot = JSON.parse((bootEl && bootEl.textContent) || "{}") || {};
	} catch (e) {
		state.boot = {};
	}
	state.role = state.boot.role || "guest";
	queue.configure({
		csrfToken: state.boot.csrf_token,
		text: t,
		onChange: refreshRows,
		onAuthLost: () => {
			state.needLogin = true;
			render();
		},
		onSent: load,
	});
	registerServiceWorker();

	if (state.role === "guest" || state.role === "none") {
		// a guest keeps the queue (the session may only have run out); it is sent after the login
		await startQc();
		await refreshRows();
		return;
	}
	await claimStore(state.boot.user);
	if (state.role === "supervisor") await startQc();
	await loadCached();
	await refreshRows();
	queue.watch();
	setInterval(tick, TICK_MS);
	await load();
	queue.flush();
}
