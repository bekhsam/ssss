"use strict";
const TOKEN = document.querySelector('meta[name="token"]').content;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "—").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const num = (v, d = 2) => (v === null || v === undefined ? "—" : Number(v).toFixed(d));
function hs(v) {
  if (v === null || v === undefined) return "—";
  const u = [["EH", 1e18], ["PH", 1e15], ["TH", 1e12], ["GH", 1e9], ["MH", 1e6], ["KH", 1e3]];
  for (const [n, f] of u) if (v >= f) return (v / f).toFixed(2) + " " + n + "/s";
  return v.toFixed(1) + " H/s";
}
function dur(s) { s = Math.max(0, Math.floor(s || 0)); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return (d ? d + "j " : "") + h + "h" + String(m).padStart(2, "0"); }
function when(ts) { return ts ? new Date(ts * 1000).toLocaleString("fr-FR") : "—"; }
function rows(el, head, data) { $(el).innerHTML = "<tr>" + head.map((h) => `<th>${h}</th>`).join("") + "</tr>" + data.join(""); }

async function act(a) {
  if (a === "stop" && !confirm("Arrêter le minage ? (reprise via le bouton Reprise)")) return;
  await fetch("/api/" + a, {method: "POST", headers: {"X-Token": TOKEN}});
  refresh();
}
document.querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", () => act(b.dataset.act)));

async function refresh() {
  let s;
  try { s = await (await fetch("/api/state", {cache: "no-store"})).json(); } catch (e) { $("reason").textContent = "Moteur injoignable"; return; }
  const m = s.mining, g = s.gpu || {};
  const b = $("badge");
  b.className = "badge " + (!s.authorized ? "obs" : m.profile ? "on" : "off");
  b.textContent = !s.authorized ? "MODE OBSERVATION" : m.profile ? "MINAGE" : (s.paused ? "PAUSE" : "ARRÊT");
  $("reason").textContent = s.reason + (s.thermal.blocked ? " — " + s.thermal.reasons.join("; ") : "");
  $("coin").textContent = m.coin ? `${m.coin} (${m.tag})` : "—";
  $("algo").textContent = m.algorithm || ""; $("pool").textContent = m.pool || "";
  $("hash").textContent = hs(m.hashrate_hs);
  $("shares").textContent = m.profile ? `${m.accepted ?? 0} acceptées · ${m.rejected ?? 0} rejetées · ${m.state}` : "";
  const L = s.thermal.limits;
  $("temps").innerHTML = `<span class="${g.core >= L.core_stop ? "hot" : ""}">${num(g.core, 0)}°</span> / <span class="${g.mem >= L.mem_stop ? "hot" : ""}">${num(g.mem, 0)}°</span> / ${num(g.hotspot, 0)}°`;
  $("tsrc").textContent = "GPU / VRAM / Hotspot — VRAM via " + ((g.sources || {}).mem || "aucune source") + (s.thermal.hwinfo_error ? " · HWiNFO : " + s.thermal.hwinfo_error : "");
  $("power").textContent = g.power ? num(g.power, 0) + " W" : "—";
  $("fan").textContent = `limite ${num(g.power_limit, 0)} W · ventilateur ${num(g.fan, 0)} % · charge ${num(g.util, 0)} %`;
  $("est").textContent = m.est_usd_day ? num(m.est_usd_day, 3) + " $/j" : "—";
  const p30 = s.stats["30d"].paid; const pk = Object.keys(p30);
  $("paid").textContent = pk.length ? pk.map((c) => num(p30[c].amount, 5) + " " + c).join(" · ") : "aucun";
  $("gaming").textContent = s.gaming.active ? "ACTIF" : "inactif";
  $("gamingr").textContent = s.gaming.active ? s.gaming.reasons.join(", ") + (s.gaming.resume_at ? " — reprise " + when(s.gaming.resume_at) : "") : "Surveillance des jeux active";
  $("uptime").textContent = dur(s.uptime_s);
  $("uptime2").textContent = m.since ? "Session actuelle : " + dur(Date.now() / 1000 - m.since) : "";
  rows("rank", ["Crypto", "Algo", "$/jour", "€/jour", "Natif/jour", "Statut"], s.ranking.map((e) =>
    `<tr class="${e.excluded ? "x" : ""}"><td>${esc(e.tag)}</td><td>${esc(e.algorithm)}</td><td>${e.excluded ? "—" : num(e.usd_day, 3)}</td><td>${e.excluded ? "—" : num(e.eur_day, 3)}</td><td>${e.excluded ? "—" : num(e.coins_day, 4)}</td><td>${esc(e.excluded || (e.profile === m.profile ? "en cours" : "éligible"))}</td></tr>`));
  $("qage").textContent = s.quotes_age_s == null ? "Aucune cotation reçue" : `Cotations mises à jour il y a ${Math.round(s.quotes_age_s)} s · BTC ${num((s.fiat || {}).USD, 0)} $ / ${num((s.fiat || {}).EUR, 0)} €`;
  rows("bal", ["Crypto", "Pool", "Solde", "Immature", "Total versé", "Seuil"], s.balances.map((x) =>
    `<tr><td>${esc(x.coin)}</td><td>${esc(x.pool)}</td><td>${num(x.balance, 6)}</td><td>${num(x.immature, 6)}</td><td>${num(x.paid_total, 6)}</td><td>${num(x.threshold, 4)}</td></tr>`));
  rows("pay", ["Date", "Crypto", "Montant", "Transaction"], s.payouts.map((x) =>
    `<tr><td>${when(x[3])}</td><td>${esc(x[0])}</td><td>${num(x[1], 6)}</td><td>${esc(String(x[2]).slice(0, 20))}…</td></tr>`));
  const qs = s.quotes_source || {};
  $("qage").textContent += ` · source ${qs.source || "?"}${qs.fallback ? " (" + qs.fallback + ")" : ""}${qs.quota ? " · quota API restant " + (qs.quota.remaining ?? "?") : ""}`;
  const cat = s.catalog || {operational: [], incomplete: [], detected: [], detected_total: 0};
  const bl = Object.entries(s.blocked || {});
  $("blocked").innerHTML = bl.length ? bl.map(([k, v]) => `<span class="hot">${esc(k)} bloqué ${v === "definitif" ? "DÉFINITIVEMENT (débloquer : /unblock)" : "jusqu'au " + when(v)}</span>`).join(" · ") : "Aucun profil bloqué";
  rows("profiles", ["Profil", "Crypto", "Algo", "Mineur", "Statut", "Manque", "$/jour (estimation)"], cat.operational.concat(cat.incomplete).map((p) =>
    `<tr class="${p.status === "operationnel" ? "" : "x"}"><td>${esc(p.id)}</td><td>${esc(p.tag)}</td><td>${esc(p.algorithm)}</td><td>${esc(p.miner)}</td><td>${esc(p.status)}</td><td>${esc(p.manque.join(", ") || "—")}</td><td>${p.usd_day == null ? "—" : num(p.usd_day, 3)}</td></tr>`));
  $("detsum").textContent = `${cat.detected.length} compatibles sur ${cat.detected_total} cryptos de la source. Les montants « indicatifs » reprennent le hashrate mesuré d'un profil du même algorithme : ils ne déclenchent jamais le minage.`;
  rows("detected", ["Crypto", "Algo", "Mineurs", "Profil", "Indicatif $/jour"], cat.detected.slice(0, 60).map((d) =>
    `<tr><td>${esc(d.name)} (${esc(d.tag)})</td><td>${esc(d.algorithm)}</td><td>${esc(d.miners.join(", "))}</td><td>${esc(d.profile || "aucun")}</td><td>${d.indicative_usd_day ? num(d.indicative_usd_day, 3) + " (indicatif)" : "—"}</td></tr>`));
  const n = s.network;
  $("netstate").innerHTML = `<span class="${n.online ? "ok" : "hot"}">${n.online ? "En ligne" : "HORS LIGNE"}</span> · DNS ${n.dns_ok ? "OK" : "échec"} · ${n.adapter && n.adapter.wifi_only ? "<span class=hot>Wi-Fi uniquement</span>" : n.adapter && n.adapter.ethernet ? "Ethernet" : ""}`;
  rows("net", ["Pool", "Latence", "Jitter", "Pertes"], Object.entries(n.targets).map(([u, t]) =>
    `<tr><td>${esc(u)}</td><td>${num(t.rtt_ms, 0)} ms</td><td>${num(t.jitter_ms, 1)} ms</td><td>${num(100 * (t.loss || 0), 0)} %</td></tr>`));
  rows("stats", ["Période", "Temps miné", "Estimation $", "kWh", "Bascules", "Interruptions"], Object.entries(s.stats).map(([k, v]) =>
    `<tr><td>${k}</td><td>${num(100 * v.uptime_ratio, 0)} %</td><td>${num(v.estimated_usd, 2)}</td><td>${num(v.energy_kwh, 2)}</td><td>${v.switches}</td><td>${v.interruptions}</td></tr>`));
  rows("hist", ["Date", "Événement", "Crypto", "Détail"], s.history.map((h) =>
    `<tr><td>${when(h[0])}</td><td>${esc(h[1])}</td><td>${esc(h[2])}</td><td>${esc(h[3])}</td></tr>`));
}
refresh();
setInterval(refresh, 3000);
