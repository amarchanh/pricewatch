// PriceWatch - puente con Chrome.
// Cada minuto pregunta al panel local (127.0.0.1:8765) si hay artículos de
// tiendas que bloquean a Python. Para cada uno descarga la página con TU
// Chrome (mismas cookies y huella de navegador real, Cloudflare no la bloquea)
// y se la devuelve al panel, que extrae el precio y envía los avisos.
// No hace nada si el panel no está en marcha.

const API = "http://127.0.0.1:8765";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let busy = false;

function schedule() {
  chrome.alarms.create("pricewatch-poll", { delayInMinutes: 0.2, periodInMinutes: 1 });
}
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "pricewatch-poll") poll();
});

function looksBlocked(html) {
  return html.length < 2000 ||
    /<title>\s*(Just a moment|Attention Required|Un momento)/i.test(html.slice(0, 6000));
}

async function poll() {
  if (busy) return;
  busy = true;
  try {
    const r = await fetch(API + "/api/jobs", { cache: "no-store" });
    if (!r.ok) return;
    const { jobs } = await r.json();
    for (const job of jobs) {
      await doJob(job);
      await sleep(3000); // sin ráfagas contra la tienda
    }
  } catch (e) {
    /* panel apagado: nada que hacer */
  } finally {
    busy = false;
  }
}

async function doJob(job) {
  let html = null;
  try {
    const r = await fetch(job.url, { credentials: "include", cache: "no-store" });
    if (r.ok) {
      const t = await r.text();
      if (!looksBlocked(t)) html = t;
    }
  } catch (e) {}
  if (!html) html = await viaTab(job.url); // por si hay reto: lo resuelve el navegador
  if (!html) return;
  try {
    await fetch(API + "/api/page", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: job.id, html }),
    });
  } catch (e) {}
}

async function viaTab(url) {
  const tab = await chrome.tabs.create({ url, active: false });
  try {
    await waitComplete(tab.id, 30000);
    await sleep(4000);
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => document.documentElement.outerHTML,
    });
    const t = res && res.result;
    return t && !looksBlocked(t) ? t : null;
  } catch (e) {
    return null;
  } finally {
    chrome.tabs.remove(tab.id).catch(() => {});
  }
}

function waitComplete(tabId, ms) {
  return new Promise((resolve) => {
    const done = () => {
      chrome.tabs.onUpdated.removeListener(listener);
      clearTimeout(timer);
      resolve();
    };
    const listener = (id, info) => {
      if (id === tabId && info.status === "complete") done();
    };
    const timer = setTimeout(done, ms);
    chrome.tabs.onUpdated.addListener(listener);
  });
}
