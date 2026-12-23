// IndexedDB of the phone page: the queue of actions to send, and the last card list.
// "queue": one row per action, in the order it was made (seq).
// "cache": small values by key (the card lists, and whose data this is).
const DB_NAME = "coach_works_cw";
const DB_VERSION = 1;
const QUEUE = "queue";
const CACHE = "cache";

let opening = null;

function open() {
	if (!opening) {
		opening = new Promise((resolve, reject) => {
			const request = indexedDB.open(DB_NAME, DB_VERSION);
			request.onupgradeneeded = () => {
				const db = request.result;
				if (!db.objectStoreNames.contains(QUEUE)) {
					db.createObjectStore(QUEUE, { keyPath: "seq", autoIncrement: true });
				}
				if (!db.objectStoreNames.contains(CACHE)) {
					db.createObjectStore(CACHE, { keyPath: "key" });
				}
			};
			request.onsuccess = () => resolve(request.result);
			request.onerror = () => {
				opening = null;
				reject(request.error);
			};
		});
	}
	return opening;
}

// Run `work(stores)` in one transaction; resolves with work's value when the transaction commits
async function run(names, mode, work) {
	const db = await open();
	return new Promise((resolve, reject) => {
		const tx = db.transaction(names, mode);
		const stores = {};
		for (const name of names) stores[name] = tx.objectStore(name);
		let value;
		Promise.resolve(work(stores)).then((v) => {
			value = v;
		}, reject);
		tx.oncomplete = () => resolve(value);
		tx.onerror = () => reject(tx.error);
		tx.onabort = () => reject(tx.error);
	});
}

function result(request) {
	return new Promise((resolve, reject) => {
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});
}

// Add rows to the queue in one go (an action and its photo); returns them with their seq
export function queueAdd(items) {
	return run([QUEUE], "readwrite", async (s) => {
		const added = [];
		for (const item of items) {
			const seq = await result(s[QUEUE].add(item));
			added.push({ ...item, seq });
		}
		return added;
	});
}

export function queueAll() {
	return run([QUEUE], "readonly", (s) => result(s[QUEUE].getAll())).then((rows) =>
		rows.sort((a, b) => a.seq - b.seq)
	);
}

export function queuePut(item) {
	return run([QUEUE], "readwrite", (s) => result(s[QUEUE].put(item)));
}

export function queueDelete(seqs) {
	return run([QUEUE], "readwrite", (s) =>
		Promise.all(seqs.map((seq) => result(s[QUEUE].delete(seq))))
	);
}

export function cacheGet(key) {
	return run([CACHE], "readonly", (s) => result(s[CACHE].get(key))).then((row) =>
		row ? row.value : null
	);
}

export function cacheSet(key, value) {
	return run([CACHE], "readwrite", (s) => result(s[CACHE].put({ key, value })));
}

export function clearAll() {
	return run([QUEUE, CACHE], "readwrite", (s) =>
		Promise.all([result(s[QUEUE].clear()), result(s[CACHE].clear())])
	);
}
