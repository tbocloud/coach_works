// Talking to the server, and the queue of actions that waits for the network.
//
// Every action goes into the queue first (IndexedDB), with a client_id and the phone time `at`.
// flush() sends the waiting rows one at a time, in order, with `phone_now` taken at send time:
// - a network error leaves the row for the next try;
// - a server error (5xx) or "too many requests" (429) leaves the row too, tried again after
//   5 s, 15 s, 60 s, then every 2 minutes; after 10 tries it is marked "not sent". While a row
//   waits for its next try, the rows after it wait too, so the order is kept;
// - {ok: false, refused: true} marks the row "not sent" with the server's reason, until dismissed;
// - {ok: false, pending: true} (the same id is still running on the server, or someone else changed
//   the same card at that moment and nothing was done) is tried again later, with the same id;
// - HTTP 403, or a stale CSRF token, means the session is gone: the login screen shows, the queue stays;
// - a photo is sent only after its Stop or logged work went through; when that is refused, its
//   photo is dropped.
//
// Stock moves and other actions that need the server's answer at once never enter the queue:
// callOnline() sends them now, or not at all.
import * as store from "./store";

export const METHODS = {
	login: "coach_works.worker_app.auth.login",
	my_cards: "coach_works.worker_app.api.my_cards",
	start: "coach_works.worker_app.api.start",
	stop: "coach_works.worker_app.api.stop",
	attach_photo: "coach_works.worker_app.api.attach_photo",
	supervisor_cards: "coach_works.worker_app.supervisor.supervisor_cards",
	log_for: "coach_works.worker_app.supervisor.log_for",
	card_materials: "coach_works.worker_app.supervisor_actions.card_materials",
	issue: "coach_works.worker_app.supervisor_actions.issue",
	return_items: "coach_works.worker_app.supervisor_actions.return_items",
	places: "coach_works.worker_app.supervisor_actions.places",
	move: "coach_works.worker_app.supervisor_actions.move",
	finish: "coach_works.worker_app.supervisor_actions.finish",
	qc_jobs: "coach_works.worker_app.qc.qc_jobs",
	open_qc: "coach_works.worker_app.qc.open_qc",
	save_qc: "coach_works.worker_app.qc.save_qc",
	submit_qc: "coach_works.worker_app.qc.submit_qc",
	attach_qc_photo: "coach_works.worker_app.qc.attach_qc_photo",
	logged_user: "frappe.auth.get_logged_user",
	logout: "logout",
};

const RETRY_MS = 30 * 1000;
const PENDING_RETRY_MS = 5 * 1000;
const BACKOFF_MS = [5 * 1000, 15 * 1000, 60 * 1000, 2 * 60 * 1000];
export const MAX_SERVER_TRIES = 10;
const TOO_MANY_REQUESTS = 429;
const FORBIDDEN = 403;
// callOnline: the waits between its tries, and how long one try may take
const ONLINE_WAITS_MS = [1000, 3000, 6000];
const ONLINE_TRY_MS = 20 * 1000;
// how long one tap may take in all, with every try, wait and session check
const ONLINE_TOTAL_MS = 60 * 1000;
// a photo takes longer on a slow network
const UPLOAD_TOTAL_MS = 3 * 60 * 1000;
// asking whether the session is gone gets at least this long, also at the end of a tap: a wrong
// guess would tell the person that a lost session is a refusal
const SESSION_CHECK_MIN_MS = 5 * 1000;

const config = {
	csrfToken: null,
	onChange: () => {},
	onAuthLost: () => {},
	onSent: () => {},
	// the text for a key, in the current language
	text: (key) => key,
	// a text of the server, in the current language
	serverText: (text) => text,
};
let flushing = false;
let flushAgain = false;
let retryTimer = null;
// rows sent in this page's life, kept so the screen shows them until the next fresh list
let sentRows = [];
// server clock minus phone clock, in ms, from the Date header of the last answer
let clockOffset = 0;
let online = typeof navigator === "undefined" ? true : navigator.onLine;

export function configure(options) {
	Object.assign(config, options);
}

export function serverNow() {
	return Date.now() + clockOffset;
}

export function isOnline() {
	return online;
}

export function sent() {
	return sentRows.slice();
}

// Forget rows sent before `time`, once a list fetched after them has arrived
export function forgetSentBefore(time) {
	sentRows = sentRows.filter((row) => row.sentAt > time);
}

export function newId() {
	if (window.crypto && typeof window.crypto.randomUUID === "function") {
		return window.crypto.randomUUID();
	}
	// randomUUID needs https; this is the same version-4 UUID from random bytes
	const bytes = window.crypto.getRandomValues(new Uint8Array(16));
	bytes[6] = (bytes[6] & 0x0f) | 0x40;
	bytes[8] = (bytes[8] & 0x3f) | 0x80;
	const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
	return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(
		16,
		20
	)}-${hex.slice(20)}`;
}

// The message Frappe put in an error answer, as plain text
function serverMessage(body) {
	if (!body) return null;
	try {
		if (body._server_messages) {
			const messages = JSON.parse(body._server_messages);
			const last = messages.length ? messages[messages.length - 1] : null;
			if (last) {
				const parsed = typeof last === "string" ? JSON.parse(last) : last;
				const text = typeof parsed === "string" ? parsed : parsed.message;
				if (text) return plainText(String(text));
			}
		}
	} catch (e) {
		// fall through to the other fields
	}
	if (typeof body.message === "string") return plainText(body.message);
	if (typeof body.exception === "string")
		return plainText(body.exception.split(":").slice(1).join(":"));
	return null;
}

const ENTITIES = { lt: "<", gt: ">", quot: '"', "#39": "'", "#x27": "'", nbsp: " ", amp: "&" };

// A server message without the markup Frappe adds; its line breaks stay as new lines.
// The text is only ever shown with textContent.
export function plainText(text) {
	return String(text || "")
		.replace(/<br\s*\/?>|<\/(?:p|div|li)>/gi, "\n")
		.replace(/<\/?[a-z][^>]*>/gi, "")
		.replace(/&(lt|gt|quot|#39|#x27|nbsp|amp);/g, (whole, name) => ENTITIES[name])
		.trim();
}

export class CallError extends Error {
	constructor(kind, message, status, text = message) {
		super(message || kind);
		// "network" | "server" | "auth" | "refused", and from callOnline "offline" | "unknown"
		this.kind = kind;
		// the server's own words, when it sent any; `message` has them in the phone's language
		this.text = text || null;
		this.status = status;
	}
}

function noteClock(response) {
	const date = response.headers.get("Date");
	const parsed = date ? Date.parse(date) : NaN;
	if (!Number.isNaN(parsed)) clockOffset = parsed - Date.now();
}

function serverErrorText() {
	return config.text("server_error");
}

// The wait before try number `attempts + 1` of a row the server could not take
export function backoff(attempts) {
	return BACKOFF_MS[Math.min(Math.max(attempts, 1), BACKOFF_MS.length) - 1];
}

function setOnline(value) {
	if (online !== value) {
		online = value;
		config.onChange();
	}
}

async function post(method, body, headers, options = {}) {
	let response;
	try {
		response = await fetch(`/api/method/${method}`, {
			method: "POST",
			credentials: "same-origin",
			headers: {
				Accept: "application/json",
				"X-Requested-With": "XMLHttpRequest",
				...(config.csrfToken ? { "X-Frappe-CSRF-Token": config.csrfToken } : {}),
				...headers,
			},
			body,
			signal: options.signal,
		});
	} catch (e) {
		setOnline(false);
		throw new CallError("network");
	}
	setOnline(true);
	noteClock(response);
	let data = null;
	try {
		data = await response.json();
	} catch (e) {
		data = null;
	}
	if (response.ok) return data ? data.message : null;
	const text = serverMessage(data);
	const message = text && config.serverText(text);
	const excType = data && data.exc_type;
	if (response.status >= 500 || response.status === TOO_MANY_REQUESTS) {
		throw new CallError("server", message || serverErrorText(), response.status, text);
	}
	const sessionGone =
		response.status === FORBIDDEN ||
		excType === "CSRFTokenError" ||
		excType === "SessionExpired" ||
		(response.status === 401 && !options.isLogin);
	if (sessionGone) {
		throw new CallError("auth", message, response.status, text);
	}
	throw new CallError("refused", message || serverErrorText(), response.status, text);
}

// A direct call (not queued): resolves with `message`, or throws a CallError
export function call(method, args, options) {
	return post(
		METHODS[method] || method,
		JSON.stringify(args || {}),
		{ "Content-Type": "application/json" },
		options
	);
}

// The login answer's message is shown to the person as it is, even for a 401
export function login(phone, pin) {
	return call("login", { phone, pin }, { isLogin: true });
}

// ---------- online only: stock moves, place, finish, QC ----------

// The moment `ms` from now, on a clock that does not jump when the phone's time is set
function deadlineIn(ms) {
	return performance.now() + ms;
}

function timeLeft(deadline) {
	return Math.max(deadline - performance.now(), 0);
}

// send(options) makes the request; it is given up after `limit` ms
async function inTime(send, limit) {
	const abort = new AbortController();
	const timer = setTimeout(() => abort.abort(), limit);
	try {
		return await send({ signal: abort.signal });
	} finally {
		clearTimeout(timer);
	}
}

// Only a logged-in user may ask who they are, so this tells a lost session from a 403 that
// refuses the record ("This job is not yours.")
async function sessionIsGone(error, deadline) {
	if (error.status !== FORBIDDEN) return true;
	const limit = Math.min(ONLINE_TRY_MS, Math.max(timeLeft(deadline), SESSION_CHECK_MIN_MS));
	try {
		await inTime((options) => call("logged_user", null, options), limit);
		return false;
	} catch (e) {
		return e.kind === "auth";
	}
}

async function postOnline(send, deadline, tryLimit = Infinity) {
	try {
		return await inTime(send, Math.min(tryLimit, timeLeft(deadline)));
	} catch (error) {
		if (error.kind !== "auth") throw error;
		if (!(await sessionIsGone(error, deadline))) {
			const message = error.text && config.serverText(error.text);
			throw new CallError("refused", message || serverErrorText(), error.status, error.text);
		}
		config.onAuthLost();
		throw new CallError("auth", config.text("login_again"), error.status);
	}
}

function needsNetwork(kind) {
	return new CallError(kind, config.text("needs_network"));
}

function refuseOffline() {
	// the phone's own word, not `online`: that stays false after one failed call
	if (navigator.onLine === false) throw needsNetwork("offline");
}

// One try, for what may safely be done twice. Resolves with the answer, or throws a CallError
// whose message can be shown as it is.
async function sendOnline(send, totalMs) {
	refuseOffline();
	let answer;
	try {
		answer = await postOnline(send, deadlineIn(totalMs));
	} catch (error) {
		throw error.kind === "network" ? needsNetwork("network") : error;
	}
	// the answer was cut off on its way, or did not come from our server
	if (answer === null || answer === undefined) throw needsNetwork("network");
	return answer;
}

// Read something fresh from the server
export function readOnline(method, args) {
	return sendOnline((options) => call(method, args, options), ONLINE_TOTAL_MS);
}

// Send a photo now; it is never queued. Only for a method where a second send of the same photo
// just replaces the first. `fields` go with it in the form.
export function uploadOnline(method, fields, photo) {
	return sendOnline(
		(options) => post(METHODS[method], photoForm(fields, photo), {}, options),
		UPLOAD_TOTAL_MS
	);
}

// Is work on this card still waiting on this phone to be sent (Start, Stop, logged work, photos)?
export async function hasUnsent(jobCard) {
	let rows;
	try {
		rows = await store.queueAll();
	} catch (e) {
		// this phone cannot keep a queue, so nothing waits in it
		return false;
	}
	return rows.some(
		(row) =>
			row.status === "waiting" &&
			// a photo kept by an older version of the page does not say its card: it may be this one
			(row.method === "attach_photo"
				? !row.job_card || row.job_card === jobCard
				: row.args.job_card === jobCard)
	);
}

// The ids of taps with no answer yet: "action|card" -> (what was sent -> client_id)
const unanswered = new Map();
// Issue and return undo each other, so they share one place there: once either is done, the same
// quantities again are a new action.
const SCOPE_OF = { return_items: "issue" };

// Send a stock move or state change now; it is never queued.
//
// Resolves with the server's {ok: true, ...}. Anything else throws a CallError whose message can
// be shown as it is; its kind is:
// - "offline": no network, nothing was sent;
// - "refused" or "server": the server answered that it was not done (its own text);
// - "auth": the session is gone, the login screen is shown;
// - "unknown": no answer came after several tries or about a minute, so it may or may not be done.
//
// Every try of one tap carries the same client_id, so the server does it once. The id is kept
// until an answer comes: after "unknown", the next tap that sends the same thing reuses it. A
// refusal says nothing about other taps, so it ends its own id only. Once an action is done, the
// older ids of its card (or inspection) end too: what is sent after it is a new action.
// `basis` is what the person was looking at (the quantities, the current place). When that has
// changed since, the earlier tap did go through and the same args mean a new action.
// A caller that keeps a tap longer than this page lives gives its own `id`, and says with `resend`
// that it was sent before.
export async function callOnline(method, args, { basis = null, id = null, resend = false } = {}) {
	refuseOffline();
	const scope = `${SCOPE_OF[method] || method}|${args.job_card || args.inspection || ""}`;
	const payload = JSON.stringify([method, args, basis]);
	const ids = unanswered.get(scope) || new Map();
	unanswered.set(scope, ids);
	// an earlier send may have reached the server and still be running there
	let mayBeRunning = resend || ids.has(payload);
	const clientId = ids.get(payload) || id || newId();
	ids.set(payload, clientId);
	let serverText = "";
	const deadline = deadlineIn(ONLINE_TOTAL_MS);

	for (let tries = 0; ; tries++) {
		try {
			const answer = await postOnline(
				(options) => call(method, { ...args, client_id: clientId }, options),
				deadline,
				ONLINE_TRY_MS
			);
			if (answer && answer.ok) {
				unanswered.delete(scope);
				return answer;
			}
			if (answer && answer.refused) {
				const text = plainText(answer.reason);
				throw new CallError(
					"refused",
					config.serverText(text) || serverErrorText(),
					undefined,
					text
				);
			}
			// pending on the server, or the answer was cut off on its way
		} catch (error) {
			// a plain 500 was rolled back by the server; but a resend may get one only because it
			// waited too long for the first send, and a gateway's 502-504 says nothing about it
			const answered = error.kind === "refused" || (error.status === 500 && !mayBeRunning);
			if (answered) ids.delete(payload);
			if (answered || error.kind === "auth") throw error;
			serverText = error.status === 500 ? error.message : "";
		}
		mayBeRunning = true;
		const wait = ONLINE_WAITS_MS[tries];
		if (wait === undefined || wait >= timeLeft(deadline)) {
			const lines = [serverText, config.text("result_unknown")];
			throw new CallError("unknown", lines.filter(Boolean).join("\n"));
		}
		await new Promise((resolve) => setTimeout(resolve, wait));
	}
}

function photoForm(fields, photo) {
	const form = new FormData();
	for (const [name, value] of Object.entries(fields)) form.append(name, value);
	form.append("file", photo, "photo.jpg");
	return form;
}

// Nothing was saved. `kind` is "not kept" (offline and the phone could not keep it), or the
// CallError kind of the direct send: "network", "server", "auth" or "refused" (with the
// server's `reason`).
export class SaveError extends Error {
	constructor(kind, reason) {
		super(kind);
		this.kind = kind;
		this.reason = reason || null;
	}
}

// `extra.attempt` is an object the caller keeps for one sheet: every try from that sheet reuses
// the first try's client_id and `at`, so a send that reached the server is not done twice.
function makeRows(method, args, extra) {
	const first = extra.attempt && extra.attempt.rows ? extra.attempt.rows[0] : null;
	const row = {
		method,
		args: {
			client_id: first ? first.args.client_id : newId(),
			at: first && first.args.at ? first.args.at : new Date().toISOString(),
			...args,
		},
		label: extra.label || "",
		status: "waiting",
		reason: null,
		attempts: 0,
		nextTry: 0,
		created: Date.now(),
	};
	if (method === "log_for") delete row.args.at;
	const rows = [row];
	if (extra.photo) {
		rows.push({
			method: "attach_photo",
			args: { stop_client_id: row.args.client_id },
			photo: extra.photo,
			job_card: row.args.job_card,
			label: row.label,
			status: "waiting",
			reason: null,
			attempts: 0,
			nextTry: 0,
			created: Date.now(),
		});
	}
	if (extra.attempt) extra.attempt.rows = rows;
	return rows;
}

// When the phone cannot keep the action (IndexedDB failed) but the network is there:
// send it now. Resolves with the server's answer; throws a CallError when it was not taken.
async function sendNow(rows) {
	const [row, photoRow] = rows;
	const answer = await send(row);
	// not done yet, and nothing here would send it again: the person has to
	if (answer && answer.pending) throw new CallError("server", serverErrorText());
	if (answer && answer.ok) {
		sentRows.push({ ...row, seq: Date.now(), photo: null, sentAt: Date.now() });
		if (photoRow) {
			try {
				const photoAnswer = await send(photoRow);
				if (!photoAnswer || !photoAnswer.ok) return { ...answer, photoFailed: true };
			} catch (e) {
				return { ...answer, photoFailed: true };
			}
		}
	}
	return answer || { ok: false, refused: true, reason: serverErrorText() };
}

// Put an action in the queue and start sending. `extra.label` names the card for the banner;
// `extra.photo` is a Blob sent after the Stop or the logged work.
// Resolves with {queued: row}, or {direct: answer} when the phone could not keep it but sent it
// at once. Throws a SaveError when it could neither keep nor send it: nothing was done.
export async function enqueue(method, args, extra = {}) {
	const rows = makeRows(method, args, extra);
	let added;
	try {
		added = await store.queueAdd(rows);
	} catch (storeError) {
		if (!online) throw new SaveError("not kept");
		let answer;
		try {
			answer = await sendNow(rows);
		} catch (callError) {
			throw new SaveError(callError.kind || "not sent", callError.message);
		}
		config.onChange();
		if (answer.ok) config.onSent();
		return { direct: answer };
	}
	config.onChange();
	flush();
	return { queued: added[0] };
}

export function items() {
	return store.queueAll();
}

export async function dismiss(seq) {
	const rows = await store.queueAll();
	const row = rows.find((r) => r.seq === seq);
	if (!row) return;
	// a dismissed Stop or log takes its photo with it
	const photos = rows.filter(
		(r) => r.method === "attach_photo" && r.args.stop_client_id === row.args.client_id
	);
	await store.queueDelete([seq, ...photos.map((p) => p.seq)]);
	config.onChange();
}

async function send(row) {
	if (row.method === "attach_photo") {
		return post(METHODS.attach_photo, photoForm(row.args, row.photo), {});
	}
	return call(row.method, { ...row.args, phone_now: new Date().toISOString() });
}

function scheduleRetry(ms) {
	clearTimeout(retryTimer);
	retryTimer = setTimeout(flush, ms);
}

// Send the waiting rows one at a time, in order
export async function flush() {
	if (flushing) {
		flushAgain = true;
		return;
	}
	flushing = true;
	let anySent = false;
	try {
		const rows = await store.queueAll();
		for (const row of rows) {
			if (row.status !== "waiting") continue;
			const wait = (row.nextTry || 0) - Date.now();
			if (wait > 0) {
				// backing off after a server error; later rows keep their place behind it
				scheduleRetry(wait);
				break;
			}
			if (row.method === "attach_photo") {
				const stopRow = rows.find(
					(r) => r.args.client_id === row.args.stop_client_id && r.seq < row.seq
				);
				if (stopRow && stopRow.status !== "done") {
					// its Stop or log was refused (a waiting one would have ended this loop)
					await store.queueDelete([row.seq]);
					continue;
				}
			}
			let answer;
			try {
				answer = await send(row);
			} catch (error) {
				if (error.kind === "network") {
					scheduleRetry(RETRY_MS);
					break;
				}
				if (error.kind === "auth") {
					config.onAuthLost();
					break;
				}
				if (error.kind === "server") {
					row.attempts = (row.attempts || 0) + 1;
					if (row.attempts < MAX_SERVER_TRIES) {
						row.nextTry = Date.now() + backoff(row.attempts);
						await store.queuePut(row);
						scheduleRetry(backoff(row.attempts));
						config.onChange();
						break;
					}
					// given up: it shows as "not sent" and the rows after it go on
					answer = { ok: false, refused: true, reason: config.text("server_gave_up") };
				} else {
					answer = { ok: false, refused: true, reason: error.text };
				}
			}
			if (answer && answer.ok) {
				row.status = "done";
				await store.queueDelete([row.seq]);
				sentRows.push({ ...row, photo: null, sentAt: Date.now() });
				anySent = true;
			} else if (answer && answer.pending) {
				scheduleRetry(PENDING_RETRY_MS);
				break;
			} else {
				row.status = "refused";
				row.reason = (answer && answer.reason) || serverErrorText();
				await store.queuePut(row);
			}
			config.onChange();
		}
	} catch (e) {
		// IndexedDB trouble: try again later
		scheduleRetry(RETRY_MS);
	} finally {
		flushing = false;
	}
	if (anySent) config.onSent();
	if (flushAgain) {
		flushAgain = false;
		flush();
	}
}

// Try again when the network comes back, when the page is shown again, and every 30 seconds
export function watch() {
	window.addEventListener("online", () => {
		setOnline(true);
		flush();
	});
	window.addEventListener("offline", () => setOnline(false));
	document.addEventListener("visibilitychange", () => {
		if (document.visibilityState === "visible") flush();
	});
	setInterval(flush, RETRY_MS);
}
