// The Devices page: choosing a device type, the MikroTik command, and
// waiting for the router to connect.
(function () {
	"use strict";
	const { $, $$, call, toast, busy } = window.Orion;
	const { site, device } = window.ORION;
	const api = (method, args) => call("orionlink.device_setup." + method, { site, ...args });
	const failed = (error) => toast(error.message, true);

	$("#device-type").addEventListener("change", async (event) => {
		const name = event.target.value;
		const back = () => {
			const current = $(`#device-type [value="${device.type}"]`);
			if (current) current.checked = true;
			else event.target.checked = false;
		};
		if (
			device.connected &&
			!confirm(
				`Change this hotspot to ${name}? Customers can't connect until the new device is set up.`
			)
		)
			return back();
		try {
			await api("set_device_type", { controller_type: name });
			location.reload();
		} catch (error) {
			back();
			failed(error);
		}
	});

	document.addEventListener("click", async (event) => {
		const button = event.target.closest("[data-copy]");
		if (!button) return;
		const source = document.getElementById(button.dataset.copy);
		try {
			await navigator.clipboard.writeText(source.textContent);
			toast("Copied.");
		} catch (e) {
			// Browsers allow copying on https only: select it for the vendor.
			getSelection().selectAllChildren(source);
			toast("Selected. Now press Ctrl+C or tap Copy.");
		}
	});

	function onClick(id, work) {
		const button = $(id);
		if (!button) return;
		button.addEventListener("click", () => {
			if (button.dataset.confirm && !confirm(button.dataset.confirm)) return;
			busy(button, () => work(button).catch(failed));
		});
	}
	onClick("#get-command", async (button) => {
		const { command, days } = await api("get_router_command");
		$("#command").textContent = command;
		$("#command-days").textContent = days;
		$("#command-box").hidden = false;
		button.hidden = true;
	});
	onClick("#get-secret", async () => {
		$("#secret").textContent = (await api("get_radius_secret")).secret;
	});
	onClick("#set-up-omada", async () => {
		const result = await api("set_up_omada");
		if (result.ok) location.reload();
		else toast(result.message, true);
	});

	const connection = $("#connection");
	if (connection && !device.connected) {
		const timer = setInterval(async () => {
			if (document.hidden) return;
			const result = await api("get_connection").catch(() => null);
			if (!result || !result.connected) return;
			clearInterval(timer);
			connection.classList.add("good");
			connection.textContent = "Connected";
			toast("Your device is connected.");
		}, 5000);
	}

	const pills = $$("[data-status]").filter((pill) => pill.textContent !== "Switched off");
	if (!pills.length) return;
	const words = {
		online: ["Online", "good"],
		connected: ["Online", "good"],
		offline: ["Offline", "bad"],
		disconnected: ["Offline", "bad"],
	};
	const show = (pill, status) => {
		const [text, tone] = words[String(status || "").toLowerCase()] || [
			"Status not available",
			"",
		];
		pill.textContent = text;
		pill.className = "pill " + tone;
	};
	call("orionlink.mobile_api.get_site_devices", { site })
		.then((devices) => {
			const byMac = new Map(devices.map((row) => [row.ap_mac, row.status]));
			pills.forEach((pill) => show(pill, byMac.get(pill.dataset.status)));
		})
		.catch(() => pills.forEach((pill) => show(pill)));
})();
