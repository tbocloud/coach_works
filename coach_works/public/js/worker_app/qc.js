// The QC tab of the supervisor screen: the jobs at Quality Check, the checklist, and its submit.
// Marking works with no network (see qc_kept.js); opening for the first time, Save and Submit
// need it.
import { append, choiceList, h, openSheet, photoPicker, render } from "./screens";
import { t } from "./strings";
import * as store from "./store";
import * as queue from "./queue";
import * as qc from "./qc_kept";

const LIST_KEY = "qc_jobs";
// how long a checklist that is on the phone waits for the server's newer copy
const REOPEN_WAIT_MS = 8 * 1000;
const RESULTS = [
	["PASS", "qc_pass"],
	["FAIL", "qc_fail"],
	["REWORK REQUIRED", "qc_rework"],
];

// what a row says before its next check is opened, by the result of the last one
const CHECK_AGAIN = {
	FAIL: "qc_again_failed",
	"REWORK REQUIRED": "qc_again_rework",
};

// {jobs, at}: the last list, and when it was asked for
let list = null;
// why the last try to get a new list failed: a CallError
let listProblem = null;
let loadCount = 0;
// the job being opened. Two open_qc calls at once could make two drafts, so all rows wait for it.
let opening = null;
let openProblem = null;
// the checklist on the screen
let current = null;

// ---------- the list ----------

export async function startQc() {
	await qc.loadKept();
	list = await store.cacheGet(LIST_KEY).catch(() => null);
}

// Resolves with true when a fresh list came
export async function loadQc({ keepProblem = false } = {}) {
	const at = Date.now();
	const turn = ++loadCount;
	try {
		const answer = await queue.readOnline("qc_jobs", {});
		if (turn !== loadCount) return false;
		list = { jobs: answer.jobs || [], at };
		listProblem = null;
		if (!keepProblem) openProblem = null;
		keepList();
		dropClosed();
	} catch (error) {
		if (turn !== loadCount) return false;
		listProblem = error;
	}
	render();
	return !listProblem;
}

function keepList() {
	store.cacheSet(LIST_KEY, list).catch(() => null);
}

// The kept checklist of a job in the list: the one the list names, or else the newest one opened
// after the list was asked for, which the list does not know yet.
function keptOf(job) {
	const kept = qc.keptChecklists().filter((checklist) => !checklist.closed);
	const newer = kept
		.filter((checklist) => checklist.job === job.job && checklist.at > list.at)
		.sort((a, b) => b.at - a.at);
	return kept.find(({ inspection }) => inspection === job.inspection) || newer[0] || null;
}

// Kept checklists that are not in the list
function unlisted() {
	const listed = ((list && list.jobs) || []).map(keptOf);
	return qc.keptChecklists().filter((checklist) => !listed.includes(checklist));
}

// Submitted or removed elsewhere: its marks can never be sent
function isClosed(checklist) {
	if (checklist.submit) return false;
	return Boolean(checklist.closed || (list && checklist.at <= list.at));
}

function dropClosed() {
	for (const checklist of unlisted()) {
		if (checklist !== current && isClosed(checklist) && !qc.hasUnsent(checklist)) {
			qc.drop(checklist);
		}
	}
}

// The list as the phone knows it after opening or saving, until the next fresh one
function noteInList(checklist) {
	const row = list && list.jobs.find((job) => job.job === checklist.job);
	if (!row) return;
	const { marked, total } = qc.count(checklist);
	Object.assign(row, { inspection: checklist.inspection, marked, total });
	keepList();
}

function removeFromList(checklist) {
	if (!list) return;
	list.jobs = list.jobs.filter((job) => job.job !== checklist.job);
	keepList();
}

function jobRow(job, checklist) {
	const unsent = Boolean(checklist && qc.hasUnsent(checklist));
	// the list's own numbers, unless the phone knows more
	const known =
		checklist && (unsent || job.inspection !== checklist.inspection || job === checklist);
	const { marked, total } = known ? qc.count(checklist) : job;
	const started = Boolean(checklist || job.inspection);
	return h(
		"button",
		{
			type: "button",
			class: "cwp-card cwp-qc-row",
			disabled: Boolean(opening),
			onclick: () => openJob(job, checklist),
		},
		h("span", { class: "cwp-card-title" }, job.vehicle || job.job),
		h(
			"span",
			{ class: "cwp-card-meta" },
			h(
				"span",
				null,
				started
					? `${marked} / ${total}`
					: t(CHECK_AGAIN[job.last_result] || "qc_not_started")
			),
			unsent
				? h(
						"span",
						{ class: "cwp-badge" },
						t(checklist.submit ? "qc_send_again" : "qc_unsent")
				  )
				: null
		),
		opening === job.job
			? h("span", { class: "cwp-card-now", role: "status" }, t("please_wait"))
			: null
	);
}

function closedCard(checklist) {
	return h(
		"div",
		{ class: "cwp-banner cwp-banner-refused" },
		h("strong", null, checklist.vehicle || checklist.job),
		h("div", { class: "cwp-reason" }, t("qc_closed")),
		h(
			"button",
			{
				type: "button",
				class: "cwp-btn cwp-btn-plain",
				onclick: async () => {
					await qc.drop(checklist);
					render();
				},
			},
			t("dismiss")
		)
	);
}

export function qcPanel() {
	const jobs = (list && list.jobs) || [];
	const others = unlisted();
	const closed = others.filter((checklist) => isClosed(checklist) && qc.hasUnsent(checklist));
	const extra = others.filter((checklist) => !isClosed(checklist));
	const note = (text) => h("p", { class: "cwp-note cwp-note-bad", role: "alert" }, text);
	return [
		h("h2", { class: "cwp-h2" }, t("qc_title")),
		openProblem ? note(openProblem) : null,
		listProblem && !(list && unreachable(listProblem)) ? note(listProblem.message) : null,
		listProblem && list ? h("p", { class: "cwp-note" }, t("offline_list")) : null,
		listProblem
			? h(
					"button",
					{ type: "button", class: "cwp-btn cwp-btn-plain", onclick: () => loadQc() },
					t("refresh")
			  )
			: null,
		!list && !listProblem ? h("p", { class: "cwp-empty" }, t("please_wait")) : null,
		list && !jobs.length && !others.length
			? h("p", { class: "cwp-empty" }, t("qc_none"))
			: null,
		h(
			"div",
			{ class: "cwp-cards cwp-qc-list" },
			closed.map(closedCard),
			extra.map((checklist) => jobRow(checklist, checklist)),
			jobs.map((job) => jobRow(job, keptOf(job)))
		),
	];
}

// ---------- opening ----------

function unreachable(error) {
	return error.kind === "offline" || error.kind === "network";
}

function after(ms) {
	return new Promise((resolve) => setTimeout(resolve, ms, null));
}

async function openJob(job, checklist) {
	if (opening || current) return;
	// It may be submitted already, and open_qc would then make a new draft: only its answer counts
	if (checklist && checklist.submit) {
		openChecklist(checklist);
		return;
	}
	opening = job.job;
	openProblem = null;
	render();
	let opened = null;
	let notes = [];
	let stored = true;
	let refused = false;
	try {
		const asked = queue.readOnline("open_qc", { job: job.job });
		// with a copy on the phone, a slow network does not hold the supervisor up
		const answer = await (checklist ? Promise.race([asked, after(REOPEN_WAIT_MS)]) : asked);
		if (answer) {
			const received = await qc.receive(answer);
			opened = received.checklist;
			stored = received.stored;
			notes = notesOf(received);
			noteInList(opened);
		} else if (qc.isKept(checklist)) {
			opened = checklist;
			notes = [t("qc_offline_copy")];
		} else {
			// a fresh list came meanwhile, without it
			openProblem = t("needs_network");
		}
	} catch (error) {
		const down = unreachable(error) || error.kind === "server";
		if (down && checklist && qc.isKept(checklist)) {
			opened = checklist;
			notes = [t("qc_offline_copy")];
		} else if (error.kind !== "auth") {
			openProblem = error.message;
		}
		refused = error.kind === "refused";
	}
	opening = null;
	render();
	if (opened) openChecklist(opened, { notes, problem: stored ? "" : t("qc_not_kept") });
	// the job may have left Quality Check
	if (refused) loadQc({ keepProblem: true });
}

// What the person must know about a checklist that has just come from the server
function notesOf({ lost, replaced }) {
	return [replaced ? t("qc_replaced") : null, lost ? t("qc_marks_lost") : null].filter(Boolean);
}

// ---------- the checklist ----------

function button(kind, text, onclick) {
	return h("button", { type: "button", class: `cwp-btn cwp-btn-${kind}`, onclick }, text);
}

function openChecklist(checklist, { notes = [], problem: firstProblem = "" } = {}) {
	current = checklist;
	const { body, close: closeSheet } = openSheet(checklist.vehicle || checklist.job);
	const scroller = body.parentElement;
	const marking = h("div");
	const step = h("fieldset", { class: "cwp-fields" });
	append(body, [marking, step]);

	const close = () => {
		closeSheet();
		current = null;
		dropClosed();
		render();
	};
	let left = 0;
	const showStep = (...parts) => {
		if (!marking.hidden) left = scroller.scrollTop;
		marking.hidden = true;
		step.replaceChildren();
		append(step, parts);
		scroller.scrollTop = 0;
	};
	const showMarking = () => {
		step.replaceChildren();
		marking.hidden = false;
		view.refresh();
		scroller.scrollTop = left;
	};

	let view;
	// how many photos are being made small right now
	const photos = { busy: 0 };
	const statuses = () =>
		JSON.stringify(qc.points(checklist).map((point) => qc.statusOf(checklist, point)));
	// also draws again when the server's copy has changed under the screen
	const drawMarking = (texts, problem) => {
		const top = scroller.scrollTop;
		view = markingView(checklist, {
			notes: texts,
			close,
			toSubmit: () => showStep(...submitStep()),
			reread,
			photos,
			shown: () => view,
		});
		marking.replaceChildren();
		append(marking, [view.parts]);
		view.say(problem);
		if (!marking.hidden) scroller.scrollTop = top;
	};

	// The server refused a Save or Submit: the checklist may have been changed on the desk. Get it
	// again, with the kept marks on top, and show it with the reason. open_qc makes a new draft when
	// there is none, so the list is asked first whether this one is still open.
	const reread = async (reason) => {
		const { job, inspection } = checklist;
		if (!(await loadQc({ keepProblem: true }))) return false;
		if (!list.jobs.some((row) => row.job === job && row.inspection === inspection))
			return false;
		let received;
		try {
			const answer = await queue.readOnline("open_qc", { job });
			if (current !== checklist) return false;
			received = await qc.receive(answer);
		} catch (error) {
			return false;
		}
		noteInList(received.checklist);
		// closed on the desk since the list came: the sheet stays, with the reason
		if (received.checklist !== checklist) return false;
		const lines = [reason, received.stored ? null : t("qc_not_kept")];
		drawMarking(notesOf(received), lines.filter(Boolean).join("\n"));
		return true;
	};

	// Send the submit from the step on the screen; `problem` and `wait` are that step's texts
	const send = async (result, problem, wait) => {
		step.disabled = true;
		problem.textContent = "";
		wait.textContent = t("please_wait");
		try {
			const answer = await qc.submit(checklist, result);
			removeFromList(checklist);
			showStep(
				h(
					"p",
					{ class: "cwp-done", role: "status" },
					t("qc_submitted", { result: answer.result })
				),
				button("primary", t("close"), close)
			);
			loadQc();
		} catch (error) {
			if (error.kind === "auth") {
				close();
				return;
			}
			if (checklist.submit) {
				// the step itself says that nobody knows
				const known = error.message !== t("result_unknown");
				showStep(...unansweredStep(known ? error.message : ""));
			} else {
				problem.textContent = error.message;
			}
			if (error.kind === "refused") {
				const before = statuses();
				await reread(error.message);
				// the choice of results was made for other marks
				if (statuses() !== before) showMarking();
			}
		} finally {
			step.disabled = false;
			wait.textContent = "";
		}
	};

	const submitStep = () => {
		const { marked, notOk } = qc.count(checklist);
		const problem = h("p", { class: "cwp-error", role: "alert" });
		const wait = h("p", { class: "cwp-wait", role: "status" });
		let result = null;
		const submit = button("primary", t("qc_submit"), () => send(result, problem, wait));
		submit.disabled = true;
		return [
			h(
				"p",
				{ class: "cwp-sheet-text" },
				`${qc.OK}: ${marked - notOk} · ${qc.NOT_OK}: ${notOk}`
			),
			h("h3", { class: "cwp-label" }, t("qc_pick_result")),
			choiceList(
				"qc_result",
				RESULTS.map(([value, key]) => ({
					value,
					label: t(key),
					note: value === "PASS" && !qc.canPass(checklist) ? t("qc_has_not_ok") : null,
				})),
				(value) => {
					result = value;
					problem.textContent = "";
					submit.disabled = false;
				}
			),
			h("p", null, t("qc_submit_final")),
			problem,
			submit,
			button("plain", t("back"), showMarking),
			wait,
		];
	};

	const unansweredStep = (text = "") => {
		const problem = h("p", { class: "cwp-error", role: "alert" }, text);
		const wait = h("p", { class: "cwp-wait", role: "status" });
		const { result } = checklist.submit;
		const again = async () => {
			await send(result, problem, wait);
			// refused: it is not submitted, so the marks can be changed again
			if (current === checklist && !checklist.submit && problem.textContent) {
				const reason = problem.textContent;
				showMarking();
				view.say(reason);
			}
		};
		const label = RESULTS.find(([value]) => value === result);
		return [
			h("p", { class: "cwp-note" }, t("qc_unanswered")),
			h("p", { class: "cwp-sheet-text" }, label ? t(label[1]) : result),
			problem,
			button("primary", t("qc_send_again"), again),
			button("plain", t("close"), close),
			wait,
		];
	};

	drawMarking(notes, firstProblem);
	if (checklist.submit) showStep(...unansweredStep());
}

// The points with their buttons, and the bar with the count, Save and Submit. `shown` gives the view
// on the screen: a photo can be ready after this one was drawn again.
function markingView(checklist, { notes, close, toSubmit, reread, photos, shown }) {
	const redraws = [];
	const pointEls = new Map();
	let sending = false;

	const problem = h("p", { class: "cwp-error", role: "alert" });
	const progress = h("strong", { class: "cwp-qc-count" });
	const state = h("span", { class: "cwp-qc-state", role: "status" });
	const say = (text) => {
		problem.textContent = text;
	};
	// marking goes on while a Save runs; what is changed meanwhile waits for the next Save
	const refresh = () => {
		for (const redraw of redraws) redraw();
		const { marked, total } = qc.count(checklist);
		const unsent = qc.hasUnsent(checklist);
		progress.textContent = `${marked} / ${total}`;
		if (sending) state.textContent = t("please_wait");
		else if (unsent) state.textContent = t("qc_unsent");
		else state.textContent = marked ? t("qc_saved") : "";
		save.disabled = sending || photos.busy > 0 || !unsent;
		submit.disabled = sending || photos.busy > 0;
		// a photo still being made small would be lost with the sheet
		closeButton.disabled = sending || photos.busy > 0;
	};
	// `kept` resolves with false when the phone could not keep the change
	const change = async (kept) => {
		shown().say("");
		shown().refresh();
		if (!(await kept)) shown().say(t("qc_not_kept"));
	};

	const save = button("plain", t("save"), async () => {
		sending = true;
		say("");
		refresh();
		try {
			if (!(await qc.save(checklist))) say(t("qc_not_kept"));
			noteInList(checklist);
		} catch (error) {
			if (error.kind === "auth") {
				close();
				return;
			}
			say(error.message);
			if (error.kind === "refused") await reread(error.message);
		} finally {
			sending = false;
			refresh();
		}
	});
	const submit = button("primary", t("qc_submit"), () => {
		const blank = qc.firstBlank(checklist);
		if (!blank) {
			say("");
			toSubmit();
			return;
		}
		const { total, marked } = qc.count(checklist);
		say(t("qc_blank_left", { n: total - marked }));
		const el = pointEls.get(blank.reading);
		el.classList.add("cwp-qc-here");
		el.scrollIntoView({ block: "center" });
	});
	const closeButton = button("plain", t("close"), close);

	const pointView = (point) => {
		const mark = (status, kind) =>
			h("button", {
				type: "button",
				class: `cwp-btn cwp-mark cwp-mark-${kind}`,
				onclick: () => change(qc.setMark(checklist, point, status)),
			});
		const marks = [
			[qc.OK, mark(qc.OK, "ok")],
			[qc.NOT_OK, mark(qc.NOT_OK, "bad")],
		];
		const photoArea = h("div", { class: "cwp-qc-photo" });
		const el = h(
			"div",
			{ class: "cwp-qc-point" },
			h("div", { class: "cwp-qc-name" }, point.point),
			h(
				"div",
				{ class: "cwp-qc-marks", role: "group", "aria-label": point.point },
				marks.map(([, markButton]) => markButton)
			),
			photoArea
		);
		pointEls.set(point.reading, el);

		let shownPhoto;
		const drawPhoto = (status) => {
			// what the photo part depends on: hidden, none yet, the server's, or the kept one
			const photo =
				status === qc.NOT_OK
					? checklist.photos[point.reading] || point.photo || "none"
					: null;
			if (photo === shownPhoto) return;
			shownPhoto = photo;
			photoArea.replaceChildren();
			if (!photo) return;
			const picker = photoPicker({
				photo: checklist.photos[point.reading] || null,
				onPhoto: (blob) => change(qc.setPhoto(checklist, point, blob)),
				onChange: () => {
					photos.busy += picker.busy() ? 1 : -1;
					shown().refresh();
				},
				onProblem: (text) => shown().say(text),
			});
			if (photo === point.photo) {
				const image = h("img", { src: photo, alt: "" });
				// no network, for example
				image.addEventListener("error", () => image.remove());
				append(photoArea, [h("div", { class: "cwp-photo-preview" }, image)]);
			}
			append(photoArea, picker.parts);
		};
		redraws.push(() => {
			const status = qc.statusOf(checklist, point);
			for (const [value, markButton] of marks) {
				const on = status === value;
				markButton.textContent = on ? `✓ ${value}` : value;
				markButton.classList.toggle("cwp-on", on);
				markButton.setAttribute("aria-pressed", String(on));
			}
			if (status) el.classList.remove("cwp-qc-here");
			drawPhoto(status);
		});
		return el;
	};

	const sectionView = (section) => {
		const done = h("span", { class: "cwp-qc-count" });
		const allOk = button("plain", t("qc_all_ok"), () =>
			change(qc.fillBlanks(checklist, section))
		);
		redraws.push(() => {
			const { marked, total } = qc.count(checklist, section.points);
			done.textContent = `${marked} / ${total}`;
			allOk.disabled = marked === total;
		});
		return h(
			"section",
			{ class: "cwp-qc-section" },
			h("h3", { class: "cwp-place-name" }, section.section || t("qc_other"), " ", done),
			allOk,
			section.points.map(pointView)
		);
	};

	const parts = [
		notes.map((text) => h("p", { class: "cwp-note" }, text)),
		checklist.sections.map(sectionView),
		h(
			"div",
			{ class: "cwp-qc-bar" },
			problem,
			h("div", { class: "cwp-qc-bar-row" }, progress, state, closeButton),
			h("div", { class: "cwp-qc-bar-row" }, save, submit)
		),
	];
	refresh();
	return { parts, refresh, say };
}
