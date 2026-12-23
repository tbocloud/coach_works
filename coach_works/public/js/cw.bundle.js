// The Coach Works phone page (/cw) for workers and supervisors. Plain JavaScript: no desk code.
import { startApp } from "./worker_app/screens";

function boot() {
	const root = document.getElementById("cwp-app");
	if (root) startApp(root);
}

if (document.readyState === "loading") {
	document.addEventListener("DOMContentLoaded", boot);
} else {
	boot();
}
