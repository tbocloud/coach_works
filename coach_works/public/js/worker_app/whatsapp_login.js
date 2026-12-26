// Log in with WhatsApp: the person sends one ready-made message from their own WhatsApp, and this
// page asks the server until that message has arrived.
import { h } from "./screens";
import { t } from "./strings";
import * as queue from "./queue";

const CHECK_MS = 3 * 1000;
// the phone may close this page while WhatsApp is open, so the request is kept until it runs out
const KEPT_KEY = "cw_wa_login";

export function keptRequest() {
	try {
		const kept = JSON.parse(window.localStorage.getItem(KEPT_KEY));
		if (kept && kept.request && kept.until > Date.now()) return kept;
	} catch (e) {
		// nothing kept, or not allowed
	}
	return null;
}

function keep(login) {
	try {
		if (login) window.localStorage.setItem(KEPT_KEY, JSON.stringify(login));
		else window.localStorage.removeItem(KEPT_KEY);
	} catch (e) {
		// private mode: the request lasts as long as the page
	}
}

export async function startRequest(digits) {
	const answer = await queue.startWhatsapp(digits);
	const login = {
		request: answer.request,
		url: answer.url,
		phone: digits,
		until: Date.now() + answer.expires_in * 1000,
	};
	keep(login);
	return login;
}

function timeLeft(until) {
	const seconds = Math.max(0, Math.ceil((until - Date.now()) / 1000));
	return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// The panel shown while the message is awaited. onDone() runs after the login, onAgain() when the
// person starts again.
export function waitingPanel(login, { onDone, onAgain }) {
	const status = h("p", { class: "cwp-wait", role: "status" });
	const error = h("p", { class: "cwp-error", role: "alert" });
	const open = h(
		"a",
		{ class: "cwp-btn cwp-btn-whatsapp", href: login.url, target: "_blank", rel: "noopener" },
		t("wa_open")
	);
	const check = h(
		"button",
		{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: () => ask() },
		t("wa_check")
	);
	const again = h(
		"button",
		{
			type: "button",
			class: "cwp-btn cwp-btn-plain",
			onclick: () => {
				stop();
				keep(null);
				onAgain();
			},
		},
		t("wa_again")
	);
	const panel = h(
		"div",
		{ class: "cwp-login" },
		h("p", { class: "cwp-wa-step" }, t("wa_send")),
		h("p", { class: "cwp-note" }, t("wa_warning")),
		open,
		check,
		status,
		error,
		again
	);

	let asking = false;
	let over = false;
	let shown = false;
	const clock = setInterval(showTime, 1000);
	const poll = setInterval(ask, CHECK_MS);
	document.addEventListener("visibilitychange", onVisible);

	function stop() {
		over = true;
		clearInterval(clock);
		clearInterval(poll);
		document.removeEventListener("visibilitychange", onVisible);
	}

	function expire() {
		stop();
		keep(null);
		open.remove();
		check.remove();
		status.textContent = "";
		error.textContent = t("wa_expired");
	}

	function showTime() {
		// the login screen was replaced by another one
		if (panel.isConnected) shown = true;
		else if (shown) return stop();
		if (Date.now() >= login.until) return expire();
		status.textContent = t("wa_waiting", { time: timeLeft(login.until) });
	}

	function onVisible() {
		if (!document.hidden) ask();
	}

	async function ask() {
		if (asking || over || document.hidden) return;
		asking = true;
		try {
			const answer = await queue.finishWhatsapp(login.request);
			if (over) return;
			if (answer.ok) {
				stop();
				keep(null);
				await onDone();
			} else if (answer.status === "expired") {
				expire();
			} else if (answer.status === "wrong_number") {
				error.textContent = t("wa_wrong_number", { phone: login.phone });
			} else if (answer.status === "no_number") {
				error.textContent = t("wa_no_number");
			} else {
				error.textContent = "";
			}
		} catch (e) {
			if (over) return;
			if (e.kind === "network") {
				error.textContent = t("no_network");
			} else if (e.kind === "server") {
				error.textContent = e.message;
			} else {
				// refused: this number may not use the app
				expire();
				error.textContent = e.message;
			}
		} finally {
			asking = false;
		}
	}

	showTime();
	ask();
	return panel;
}
