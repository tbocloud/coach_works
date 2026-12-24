// The QC checklists kept on this phone, and sending them.
//
// A checklist that was opened once stays here with the marks and photos not sent yet, so it can be
// marked with no network and after the app was closed. Every change goes to the phone's storage at
// once. One kept checklist is:
//   {inspection, job, vehicle, sections,    the server's answer; what was saved is noted in it
//    marks: {reading: {status, at}},        tapped here and not saved on the server yet
//    photos: {reading: Blob},               not sent yet
//    submit: {marks, result, id} | null,    a submit that has no answer yet
//    at}                                    when the server last sent it
import * as store from "./store";
import * as queue from "./queue";

export const OK = "OK";
export const NOT_OK = "NOT OK";

const kept = new Map();

export async function loadKept() {
	try {
		for (const checklist of await store.qcAll()) kept.set(checklist.inspection, checklist);
	} catch (e) {
		// this phone cannot keep anything: checklists still work while the page is open
	}
}

export function keptChecklists() {
	return [...kept.values()];
}

export function hasUnsent(checklist) {
	return Boolean(
		checklist.submit ||
			Object.keys(checklist.marks).length ||
			Object.keys(checklist.photos).length
	);
}

// How many checklists hold something that would be lost with this phone's data
export function unsentChecklists() {
	return keptChecklists().filter(hasUnsent).length;
}

// Resolves with false when the phone could not keep the change (it then lives only in this page).
// `photos` holds the changed ones: reading -> Blob, or null for a dropped one.
async function keep(checklist, photos = {}) {
	const { photos: _all, ...rest } = checklist;
	try {
		await store.qcPut(rest, photos);
		return true;
	} catch (e) {
		return false;
	}
}

export async function drop(checklist) {
	kept.delete(checklist.inspection);
	await store.qcDelete(checklist.inspection).catch(() => null);
}

// ---------- reading ----------

export function points(checklist) {
	return checklist.sections.flatMap((section) => section.points);
}

export function statusOf(checklist, point) {
	const mark = checklist.marks[point.reading];
	return mark ? mark.status : point.status;
}

export function count(checklist, list = points(checklist)) {
	const statuses = list.map((point) => statusOf(checklist, point));
	return {
		total: statuses.length,
		marked: statuses.filter(Boolean).length,
		notOk: statuses.filter((status) => status === NOT_OK).length,
	};
}

export function canPass(checklist) {
	const { total, marked, notOk } = count(checklist);
	return marked === total && !notOk;
}

export function firstBlank(checklist) {
	return points(checklist).find((point) => !statusOf(checklist, point)) || null;
}

// ---------- changing ----------

// Take in the server's answer of open_qc. What is not sent yet wins for its own points; a mark or
// photo that no longer has a place on the checklist goes.
export async function receive(answer) {
	const old = kept.get(answer.inspection);
	// it may be submitted by now: only the answer to that submit counts
	if (old && old.submit) return old;
	const checklist = {
		inspection: answer.inspection,
		job: answer.job,
		vehicle: answer.vehicle,
		sections: answer.sections || [],
		marks: {},
		photos: {},
		submit: null,
		at: Date.now(),
	};
	const dropped = {};
	if (old) {
		const byReading = new Map(points(checklist).map((point) => [point.reading, point]));
		for (const [reading, mark] of Object.entries(old.marks)) {
			if (byReading.has(reading)) checklist.marks[reading] = mark;
		}
		for (const [reading, photo] of Object.entries(old.photos)) {
			const point = byReading.get(reading);
			if (point && statusOf(checklist, point) === NOT_OK) checklist.photos[reading] = photo;
			else dropped[reading] = null;
		}
	}
	kept.set(checklist.inspection, checklist);
	await keep(checklist, dropped);
	return checklist;
}

// While a submit has no answer the checklist may be submitted already: nothing changes then
function isOpen(checklist) {
	return !checklist.submit && kept.get(checklist.inspection) === checklist;
}

export async function setMark(checklist, point, status) {
	if (!isOpen(checklist) || statusOf(checklist, point) === status) return true;
	checklist.marks[point.reading] = { status, at: Date.now() };
	if (status === NOT_OK) return keep(checklist);
	delete checklist.photos[point.reading];
	return keep(checklist, { [point.reading]: null });
}

// "All OK" fills only the blank points: a NOT OK and its photo stay
export async function fillBlanks(checklist, section) {
	const blanks = section.points.filter((point) => !statusOf(checklist, point));
	if (!isOpen(checklist) || !blanks.length) return true;
	const at = Date.now();
	for (const point of blanks) checklist.marks[point.reading] = { status: OK, at };
	return keep(checklist);
}

// `photo` is a Blob, or null to take the kept one away
export async function setPhoto(checklist, point, photo) {
	// the point may have been flipped to OK while its photo was made small
	if (!isOpen(checklist) || statusOf(checklist, point) !== NOT_OK) return true;
	if (photo) checklist.photos[point.reading] = photo;
	else delete checklist.photos[point.reading];
	return keep(checklist, { [point.reading]: photo });
}

// ---------- sending ----------

function asList(marks) {
	return Object.entries(marks).map(([reading, mark]) => ({ reading, status: mark.status }));
}

// Send the kept marks, then each kept photo (the server takes one only for a point it has as
// NOT OK). What went through is dropped at once, so another try sends only what is left. What was
// changed while a call ran stays for the next Save. Throws the CallError of the first failure.
export async function save(checklist) {
	const sent = { ...checklist.marks };
	const byReading = new Map(points(checklist).map((point) => [point.reading, point]));
	if (Object.keys(sent).length) {
		await queue.callOnline(
			"save_qc",
			{ inspection: checklist.inspection, marks: asList(sent) },
			// marked again since: a new action, even when the marks are the same as in an older try
			{ basis: Object.values(sent).map((mark) => mark.at) }
		);
		for (const [reading, mark] of Object.entries(sent)) {
			const point = byReading.get(reading);
			point.status = mark.status;
			if (mark.status === OK) point.photo = null;
			if (checklist.marks[reading] === mark) delete checklist.marks[reading];
		}
		await keep(checklist);
	}
	for (const [reading, photo] of Object.entries(checklist.photos)) {
		const point = byReading.get(reading);
		const current = () => checklist.photos[reading] === photo;
		if (!current() || checklist.marks[reading] || point.status !== NOT_OK) continue;
		let answer;
		try {
			answer = await queue.uploadOnline(
				"attach_qc_photo",
				{ inspection: checklist.inspection, reading },
				photo
			);
		} catch (error) {
			// which of the photos it was
			error.message = `${point.point}: ${error.message}`;
			throw error;
		}
		point.photo = answer.photo;
		if (current()) {
			delete checklist.photos[reading];
			await keep(checklist, { [reading]: null });
		} else {
			await keep(checklist);
		}
	}
}

// Save, then submit with the result. Resolves with the server's answer, and nothing of the
// checklist is kept any more. Throws a CallError otherwise.
//
// The submit is noted on the phone before it is sent. While it has no answer (also after the app
// was closed), calling this again sends the very same submit, with its id, and nothing else: the
// server may have submitted already, and would refuse a Save or a photo.
export async function submit(checklist, result) {
	const resend = Boolean(checklist.submit);
	if (!resend) {
		const marks = asList(checklist.marks);
		await save(checklist);
		checklist.submit = { marks, result, id: queue.newId() };
		await keep(checklist);
	}
	const { marks, result: picked, id } = checklist.submit;
	let answer;
	try {
		answer = await queue.callOnline(
			"submit_qc",
			{ inspection: checklist.inspection, marks, result: picked },
			{ id, resend }
		);
	} catch (error) {
		const notDone =
			error.kind === "refused" ||
			error.kind === "server" ||
			(error.kind === "offline" && !resend);
		if (notDone) {
			checklist.submit = null;
			await keep(checklist);
		}
		throw error;
	}
	await drop(checklist);
	return answer;
}
