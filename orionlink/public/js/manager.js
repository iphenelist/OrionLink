// Shared behaviour of the vendor pages and the public site: API calls, forms,
// dialogs, menu and theme. Page scripts use window.Orion.
(function () {
	"use strict";

	const $ = (selector, root) => (root || document).querySelector(selector);
	const $$ = (selector, root) => [...(root || document).querySelectorAll(selector)];

	function serverMessage(data) {
		try {
			const text = JSON.parse(data._server_messages || "[]")
				.map((raw) => JSON.parse(raw).message || "")
				.join(" ");
			// Frappe messages may hold markup; keep only their text.
			return new DOMParser().parseFromString(text, "text/html").body.textContent.trim();
		} catch (e) {
			return "";
		}
	}

	// Resolves to the method's return value, or rejects with a readable Error.
	async function call(method, args) {
		let response;
		try {
			response = await fetch("/api/method/" + method, {
				method: "POST",
				credentials: "same-origin",
				headers: {
					"Content-Type": "application/json",
					Accept: "application/json",
					"X-Frappe-CSRF-Token": window.ORION.csrf,
				},
				body: JSON.stringify(args || {}),
			});
		} catch (e) {
			throw new Error("No connection. Check your internet and try again.");
		}
		const data = await response.json().catch(() => ({}));
		if (response.ok && !data.exc) return data.message;
		const session = response.status === 403 || data.exc_type === "CSRFTokenError";
		throw new Error(
			serverMessage(data) ||
				(session
					? "Your session has ended. Reload the page and sign in again."
					: "Something went wrong. Please try again.")
		);
	}

	let toastTimer;
	function toast(message, bad) {
		const el = $("#toast");
		el.textContent = message;
		el.className = "toast show" + (bad ? " bad" : "");
		clearTimeout(toastTimer);
		toastTimer = setTimeout(() => (el.className = "toast"), bad ? 6000 : 3500);
	}

	// Runs `work` with the button disabled, so a double tap can't send twice.
	async function busy(button, work) {
		if (button.disabled) return;
		button.disabled = true;
		button.classList.add("busy");
		try {
			return await work();
		} finally {
			button.disabled = false;
			button.classList.remove("busy");
		}
	}

	// <form data-api="orionlink.api.x" data-done="Saved."> posts its named fields.
	// Checkboxes send 1 or 0. Without data-stay the page reloads afterwards.
	function bindForm(form) {
		form.addEventListener("submit", (event) => {
			event.preventDefault();
			const error = $(".form-error", form);
			error.textContent = "";
			const args = window.ORION.site ? { site: window.ORION.site } : {};
			for (const field of form.elements) {
				if (!field.name || (field.type === "radio" && !field.checked)) continue;
				args[field.name] =
					field.type === "checkbox"
						? field.checked
							? 1
							: 0
						: field.type === "password"
						? field.value
						: field.value.trim();
			}
			busy(event.submitter || $("[type=submit]", form), async () => {
				try {
					const result = await call(form.dataset.api, args);
					form.dispatchEvent(new CustomEvent("done", { detail: result }));
					if (form.dataset.stay === undefined) {
						if (form.dataset.done) sessionStorage.setItem("toast", form.dataset.done);
						if (result && result.redirect) location.href = result.redirect;
						else location.reload();
					} else if (form.dataset.done) toast(form.dataset.done);
				} catch (e) {
					error.textContent = e.message;
				}
			});
		});
	}

	function setTheme(theme) {
		document.documentElement.dataset.theme = theme;
		try {
			localStorage.setItem("dashTheme", theme);
		} catch (e) {
			// storage blocked: the choice lasts for this page only
		}
		document.dispatchEvent(new Event("themechange"));
	}

	document.addEventListener("click", (event) => {
		const on = (selector) => event.target.closest(selector);
		let el;
		if ((el = on("[data-open]"))) document.getElementById(el.dataset.open).showModal();
		else if ((el = on("[data-close]"))) el.closest("dialog").close();
		else if (event.target.matches("dialog")) event.target.close();
		else if (on("[data-nav-toggle]")) document.body.classList.toggle("nav-is-open");
		else if (on("[data-theme-toggle]"))
			setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
		else if ((el = on("[data-logout]")))
			busy(el, () =>
				call("logout")
					.then(() => (location.href = "/login"))
					.catch((e) => toast(e.message, true))
			);
		else if ((el = on("[data-call]"))) {
			// <button data-call="method" data-args='{…}' data-confirm="…?">
			if (el.dataset.confirm && !confirm(el.dataset.confirm)) return;
			busy(el, () =>
				call(el.dataset.call, {
					site: window.ORION.site,
					...JSON.parse(el.dataset.args || "{}"),
				})
					.then(() => location.reload())
					.catch((e) => toast(e.message, true))
			);
		}
	});
	document.addEventListener("keydown", (event) => {
		if (event.key === "Escape") document.body.classList.remove("nav-is-open");
	});

	$$("form[data-api]").forEach(bindForm);
	$$("[data-show-password]").forEach((button) =>
		button.addEventListener("click", () => {
			const input = document.getElementById(button.dataset.showPassword);
			input.type = input.type === "password" ? "text" : "password";
			button.textContent = input.type === "password" ? "Show" : "Hide";
		})
	);
	try {
		const message = sessionStorage.getItem("toast");
		if (message) toast(message);
		sessionStorage.removeItem("toast");
	} catch (e) {
		// storage blocked: no message after the reload
	}

	window.Orion = { $, $$, call, toast, busy };
})();
