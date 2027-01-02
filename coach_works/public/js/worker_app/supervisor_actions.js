// The supervisor's buttons on a card: Materials (issue and return), Place and Finish.
// They check live stock and the card's live state, so they need the network and are never queued.
// The worker's Rework done is the same sheet as Finish.
import { append, cardLabel, cardName, choiceList, h, load, openSheet } from "./screens";
import { t } from "./strings";
import * as queue from "./queue";

export function cardActions(card) {
	if (card.is_subcontracted) return null;
	const button = (text, open) =>
		h(
			"button",
			{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: () => open(card) },
			text
		);
	return h(
		"div",
		{ class: "cwp-card-actions" },
		card.skip_material_transfer ? null : button(t("materials"), openMaterialsSheet),
		card.materials_issued ? null : button(t("change_place"), openPlaceSheet),
		button(t("finish"), openFinishSheet)
	);
}

// A sheet whose every button and box is disabled while a call runs, so a running call cannot be
// tapped again or left behind.
function actionSheet(title) {
	const { body, close } = openSheet(title);
	const fields = h("fieldset", { class: "cwp-fields" });
	const wait = h("p", { class: "cwp-wait", role: "status" });
	append(body, [fields, wait]);

	const busy = (on) => {
		fields.disabled = on;
		wait.textContent = on ? t("please_wait") : "";
	};
	const draw = (...parts) => {
		fields.replaceChildren();
		append(fields, parts);
	};
	return {
		close,
		draw,
		closeButton: (text = t("close")) =>
			h("button", { type: "button", class: "cwp-btn cwp-btn-plain", onclick: close }, text),
		// The answer of a fresh read, or null with the reason and a Refresh button on the sheet.
		// `before` is shown meanwhile, and above the reason. A read changes nothing, so the sheet
		// can be closed while it runs.
		async read(method, args, retry, before = null) {
			draw(before, this.closeButton());
			wait.textContent = t("please_wait");
			try {
				return await queue.readOnline(method, args);
			} catch (error) {
				if (error.kind === "auth") close();
				draw(
					before,
					h("p", { class: "cwp-error", role: "alert" }, error.message),
					h(
						"button",
						{ type: "button", class: "cwp-btn cwp-btn-primary", onclick: retry },
						t("refresh")
					),
					this.closeButton()
				);
				return null;
			} finally {
				wait.textContent = "";
			}
		},
		// True once the server says it is done; otherwise its text goes to `problem`.
		// `hold` may resolve with a text that says why nothing can be sent now.
		async run(method, args, basis, problem, hold = async () => null) {
			busy(true);
			problem.textContent = "";
			try {
				const reason = await hold();
				if (reason) {
					problem.textContent = reason;
					return false;
				}
				await queue.callOnline(method, args, { basis });
			} catch (error) {
				if (error.kind === "auth") close();
				else problem.textContent = error.message;
				// the card may have changed, or may have been changed by a send with no answer
				if (error.kind !== "auth" && error.kind !== "offline") load();
				return false;
			} finally {
				busy(false);
			}
			// also when the sheet is gone by now
			load();
			return true;
		},
		// a long sheet may be scrolled away from the note
		showNote() {
			const note = fields.querySelector(".cwp-done");
			if (note) note.scrollIntoView({ block: "center" });
		},
		showDone() {
			draw(doneNote(), this.closeButton());
		},
	};
}

function doneNote() {
	return h("p", { class: "cwp-done", role: "status" }, t("done"));
}

function problemText() {
	return h("p", { class: "cwp-error", role: "alert" });
}

// ---------- materials ----------

function openMaterialsSheet(card) {
	const sheet = actionSheet(`${t("materials")} · ${cardLabel(card)}`);

	// `done` is the method that has just gone through, if any
	const reload = async (done = null) => {
		const lists = await sheet.read(
			"card_materials",
			{ job_card: card.job_card },
			() => reload(),
			done ? doneNote() : null
		);
		if (!lists) return;
		sheet.draw(
			materialList(sheet, card, {
				method: "issue",
				title: t("issue_title"),
				empty: t("nothing_to_issue"),
				rows: lists.issue || [],
				// what is still needed is usually all wanted
				ticked: true,
				done: done === "issue",
				reload,
			}),
			materialList(sheet, card, {
				method: "return_items",
				title: t("return_title"),
				empty: t("nothing_to_return"),
				rows: lists.return || [],
				// but only what the supervisor picks goes back, as on the desk
				ticked: false,
				done: done === "return_items",
				reload,
			}),
			sheet.closeButton()
		);
		if (done) sheet.showNote();
	};
	reload();
}

function materialList(sheet, card, { method, title, empty, rows, ticked, done, reload }) {
	const lines = rows.map((row) => materialLine(row, ticked));
	const problem = problemText();
	const send = async () => {
		const picked = lines.filter((line) => line.tick.checked);
		if (!picked.length) {
			problem.textContent = t("tick_items");
			return;
		}
		const blank = picked.find((line) => !(Number(line.qty.value) > 0));
		if (blank) {
			problem.textContent = t("enter_quantity", { item: itemName(blank.row) });
			return;
		}
		const args = {
			job_card: card.job_card,
			rows: picked.map((line) => ({
				item_code: line.row.item_code,
				qty: pickedQty(line.row, line.qty.value),
			})),
		};
		if (await sheet.run(method, args, rows, problem)) reload(method);
	};
	return h(
		"section",
		null,
		h("h3", { class: "cwp-label" }, title),
		done ? doneNote() : null,
		rows.length
			? [
					lines.map((line) => line.el),
					problem,
					h(
						"button",
						{ type: "button", class: "cwp-btn cwp-btn-primary", onclick: send },
						t(method)
					),
			  ]
			: h("p", { class: "cwp-muted" }, empty)
	);
}

function itemName(row) {
	return row.item_name || row.item_code;
}

// 0.3000000000000007 is shown as 0.3; a quantity too small for 3 decimals is shown as it is
export function shownQty(qty) {
	return Number(Number(qty).toFixed(3)) || Number(qty);
}

// What the box says. Left as it was shown, it means the server's exact quantity, so rounding never
// asks for more than there is and leaves no crumbs behind.
export function pickedQty(row, text) {
	const typed = Number(text);
	return typed === shownQty(row.qty) ? row.qty : typed;
}

function materialLine(row, ticked) {
	const name = itemName(row);
	const tick = h("input", { type: "checkbox", checked: ticked });
	const qty = h("input", {
		type: "number",
		class: "cwp-input",
		inputmode: "decimal",
		step: "any",
		min: 0,
		value: String(shownQty(row.qty)),
		"aria-label": `${t("quantity")}: ${name}`,
		// typing a quantity means this item is wanted
		oninput: () => {
			tick.checked = true;
		},
	});
	const el = h(
		"div",
		{ class: "cwp-material" },
		h(
			"label",
			{ class: "cwp-material-tick" },
			tick,
			h(
				"span",
				null,
				name,
				h("span", { class: "cwp-material-qty" }, `${shownQty(row.qty)} ${row.uom || ""}`)
			)
		),
		qty
	);
	return { row, tick, qty, el };
}

// ---------- place ----------

function openPlaceSheet(card) {
	const sheet = actionSheet(`${t("change_place_title")} · ${cardLabel(card)}`);

	const reload = async () => {
		const answer = await sheet.read("places", { job_card: card.job_card }, reload);
		if (!answer) return;
		const places = answer.places || [];
		if (!places.some((place) => place.name !== answer.current)) {
			sheet.draw(
				h("p", { class: "cwp-sheet-text" }, t("no_other_place")),
				sheet.closeButton()
			);
			return;
		}
		let chosen = null;
		const problem = problemText();
		const move = h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-primary",
				disabled: true,
				onclick: async () => {
					const args = { job_card: card.job_card, workstation: chosen };
					if (await sheet.run("move", args, answer.current, problem)) sheet.showDone();
				},
			},
			t("move")
		);
		sheet.draw(
			choiceList(
				"place",
				places.map((place) => ({
					value: place.name,
					label: place.workstation_name || place.name,
					note: place.name === answer.current ? t("here_now") : null,
				})),
				(value) => {
					chosen = value;
					problem.textContent = "";
					move.disabled = false;
				}
			),
			problem,
			move,
			sheet.closeButton(t("cancel"))
		);
	};
	reload();
}

// ---------- finish ----------

function openFinishSheet(card) {
	const text = t("finish_confirm", { operation: card.operation || "", vehicle: cardName(card) });
	finishSheet(card, "finish", t("finish"), text);
}

export function openReworkDoneSheet(card) {
	const text = t("rework_done_confirm", { vehicle: cardName(card) });
	finishSheet(card, "finish_rework", t("rework_done"), text);
}

function finishSheet(card, method, title, text) {
	const sheet = actionSheet(`${title} · ${cardLabel(card)}`);
	const problem = problemText();
	// the server takes no work for a finished card, so work still on this phone goes first
	const unsentWork = async () => {
		if (!(await queue.hasUnsent(card.job_card))) return null;
		queue.flush();
		return t("unsent_on_card");
	};
	sheet.draw(
		h("p", { class: "cwp-sheet-text" }, text),
		problem,
		h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-primary",
				onclick: async () => {
					const args = { job_card: card.job_card };
					if (await sheet.run(method, args, null, problem, unsentWork)) sheet.showDone();
				},
			},
			t("yes")
		),
		sheet.closeButton(t("no"))
	);
}
