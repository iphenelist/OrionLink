// /vendor-dashboard: the 30-day sales chart and the live tile. Drawn as plain
// SVG, so the page needs nothing from outside this server.
(function () {
	"use strict";

	const { $, call } = window.Orion;
	const days = JSON.parse($("#days-data").textContent);
	const box = $("#sales-chart");
	const tip = $("#chart-tip");
	const money = (n) => "TZS " + Math.round(n).toLocaleString("en-US");
	const short = (n) => (n >= 1e6 ? n / 1e6 + "M" : n >= 1e3 ? n / 1e3 + "k" : String(n));
	const label = (iso, options) =>
		new Date(iso + "T12:00:00").toLocaleDateString(
			"en-GB",
			options || { day: "numeric", month: "short" }
		);

	function niceMax(value) {
		const step = Math.pow(10, Math.floor(Math.log10(value)));
		return [1, 2, 4, 5, 10].map((m) => m * step).find((m) => m >= value);
	}

	function node(name, attributes, parent) {
		const el = document.createElementNS("http://www.w3.org/2000/svg", name);
		for (const key in attributes) el.setAttribute(key, attributes[key]);
		if (parent) parent.append(el);
		return el;
	}

	// A bar segment with only its top corners rounded.
	function bar(x, y, width, height, radius) {
		const r = Math.min(radius, height, width / 2);
		return `M${x} ${y + height}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + width - r}Q${
			x + width
		} ${y} ${x + width} ${y + r}V${y + height}Z`;
	}

	function draw() {
		const peak = Math.max(...days.map((d) => d.mobile + d.voucher));
		if (!peak) return;
		const width = box.clientWidth;
		const height = 230;
		const pad = { top: 12, right: 4, bottom: 26, left: 44 };
		const max = niceMax(peak);
		const plot = height - pad.top - pad.bottom;
		const slot = (width - pad.left - pad.right) / days.length;
		const barWidth = Math.min(18, Math.max(3, slot * 0.62));
		const y = (value) => pad.top + plot * (1 - value / max);

		const svg = node("svg", {
			width,
			height,
			viewBox: `0 0 ${width} ${height}`,
			"aria-hidden": "true",
		});
		for (const part of [0, 0.5, 1]) {
			node(
				"line",
				{
					class: "grid",
					x1: pad.left,
					x2: width - pad.right,
					y1: y(max * part),
					y2: y(max * part),
				},
				svg
			);
			node(
				"text",
				{ class: "axis", x: pad.left - 8, y: y(max * part) + 4, "text-anchor": "end" },
				svg
			).textContent = short(max * part);
		}
		const every = width < 520 ? 8 : 5;
		days.forEach((day, i) => {
			const x = pad.left + slot * i + (slot - barWidth) / 2;
			const mobile = plot * (day.mobile / max);
			const voucher = plot * (day.voucher / max);
			const gap = mobile && voucher ? 2 : 0;
			const base = pad.top + plot;
			if (mobile)
				node(
					"path",
					{
						class: "s-mobile",
						d: bar(x, base - mobile, barWidth, mobile, voucher ? 0 : 4),
					},
					svg
				);
			if (voucher)
				node(
					"path",
					{
						class: "s-voucher",
						d: bar(
							x,
							base - mobile - gap - voucher,
							barWidth,
							Math.max(voucher, 1),
							4
						),
					},
					svg
				);
			if ((days.length - 1 - i) % every === 0)
				node(
					"text",
					{ class: "axis", x: x + barWidth / 2, y: height - 6, "text-anchor": "middle" },
					svg
				).textContent = label(day.date);
		});
		const cursor = node(
			"rect",
			{ class: "cursor", y: pad.top, width: slot, height: plot, rx: 4 },
			svg
		);

		svg.addEventListener("pointermove", (event) => {
			const i = Math.floor(
				(event.clientX - svg.getBoundingClientRect().left - pad.left) / slot
			);
			const day = days[i];
			if (!day) return hide();
			cursor.setAttribute("x", pad.left + slot * i);
			cursor.classList.add("on");
			tip.replaceChildren(
				...[
					[
						"strong",
						label(day.date, { weekday: "short", day: "numeric", month: "short" }),
					],
					["span", "Mobile money: " + money(day.mobile)],
					["span", "Vouchers: " + money(day.voucher)],
				].map(([tag, text]) =>
					Object.assign(document.createElement(tag), { textContent: text })
				)
			);
			tip.classList.add("on");
			const left = pad.left + slot * (i + 0.5) - tip.offsetWidth / 2;
			tip.style.left = Math.max(0, Math.min(left, width - tip.offsetWidth)) + "px";
		});
		svg.addEventListener("pointerleave", hide);
		function hide() {
			tip.classList.remove("on");
			cursor.classList.remove("on");
		}
		box.replaceChildren(svg);
	}

	draw();
	let timer;
	addEventListener("resize", () => {
		clearTimeout(timer);
		timer = setTimeout(draw, 150);
	});

	const live = $("#live");
	call("orionlink.api.get_live_status", { site: window.ORION.site })
		.then((status) => {
			if (!status.available)
				return (live.textContent = "Counted from sales on this hotspot");
			live.classList.add(status.connected ? "good" : "bad");
			live.textContent = status.connected
				? `Controller online, ${status.clients} device${
						status.clients === 1 ? "" : "s"
				  } on Wi-Fi`
				: "Controller can't be reached";
		})
		.catch(() => (live.textContent = "Controller status not available"));
})();
