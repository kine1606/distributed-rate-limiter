"use strict";

const byId = (id) => document.getElementById(id);
const checkoutId = /^\/sandbox\/checkout\/([a-f0-9]{32})$/.exec(location.pathname)?.[1];
const money = (order) => {
  const formatter = new Intl.NumberFormat(undefined, { style: "currency", currency: order.currency });
  return formatter.format(order.amount_minor / 10 ** formatter.resolvedOptions().maximumFractionDigits);
};
const numbers = new Intl.NumberFormat();
let signedIn = false;
let poll;
const quotes = new Map();
const messages = {
  signin_required: "Sign in to continue.",
  invalid_signin: "That workspace sign-in key was not accepted.",
  offer_changed: "The offer changed. Review the updated pack and confirm again.",
  offer_unavailable: "This pack is no longer available.",
  pack_purchase_limit: "This workspace has reached the purchase limit for this pack.",
  workspace_purchase_limit: "This workspace has reached its pilot purchase limit.",
  pilot_slots_full: "All pilot checkout slots are currently used.",
  sales_paused: "New checkout is temporarily paused.",
  pilot_funding_unavailable: "There is no capacity for another pack right now.",
  checkout_unavailable: "Checkout is temporarily unavailable. Try again.",
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function notify(message) {
  byId("notice").textContent = message || "";
  byId("notice").hidden = !message;
}

async function api(path, method = "GET", body = null, key = null) {
  const headers = { "X-Token-UI": "1" };
  if (body !== null) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  const response = await fetch(path, {
    method, headers, body: body === null ? null : JSON.stringify(body), cache: "no-store",
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(messages[data.error] || data.error || "Request failed.");
    error.code = data.error;
    throw error;
  }
  return data;
}

function action(button, callback) {
  button.addEventListener("click", async () => {
    button.disabled = true;
    notify("");
    try {
      await callback();
    } catch (error) {
      notify(error.message);
    } finally {
      button.disabled = false;
    }
  });
}

function rows(id, items, view, empty) {
  const container = byId(id);
  container.replaceChildren(...(items.length ? items.map(view) : [element("p", empty)]));
}

function row(...children) {
  const entry = element("div", undefined, "row");
  entry.append(...children);
  return entry;
}

async function renderDashboard(workspace) {
  const [pricing, balances, orders, keys, usage] = await Promise.all([
    api("/v1/pricing"), api("/v1/shop/balance"), api("/v1/shop/orders"),
    api("/v1/shop/keys"), api("/v1/shop/usage"),
  ]);
  byId("workspace").textContent = workspace;
  byId("wallet").textContent = numbers.format(balances.wallet_credits_available);
  byId("daily").textContent = numbers.format(balances.daily_credits_available);
  byId("held").textContent = numbers.format(balances.wallet_credits_held);
  const rates = pricing.credits_per_token;
  byId("rates").textContent = `${rates.uncached_input} credit per input token, ${rates.cached_input} when cached, ${rates.output} per output token.`;
  rows("packs", pricing.packs, (pack) => {
    const card = element("article", undefined, "card pack");
    const button = element("button", "Open checkout", "primary");
    const quote = `${pack.package_id}/${pack.version}`;
    card.append(element("h3", pack.package_id), element("strong", money(pack)),
      element("span", `${numbers.format(pack.credits)} credits`), button);
    action(button, async () => {
      if (!quotes.has(quote)) quotes.set(quote, crypto.randomUUID());
      try {
        const order = await api("/v1/shop/orders", "POST",
          { package_id: pack.package_id, version: pack.version }, quotes.get(quote));
        location.assign(order.checkout_url);
      } catch (error) {
        if (error.code === "offer_changed") await renderDashboard(workspace);
        throw error;
      }
    });
    return card;
  }, "No packs are published.");
  rows("orders", orders.orders, (order) => {
    const link = element("a", `${money(order)} · ${numbers.format(order.credits)} credits`);
    link.href = order.checkout_url;
    return row(link, element("small", order.state));
  }, "No orders yet.");
  rows("keys", keys.keys, (key) => {
    const label = element("code", key.key_id.slice(0, 12));
    if (key.revoked) return row(label, element("small", "Revoked"));
    const button = element("button", "Revoke");
    action(button, async () => {
      await api(`/v1/shop/keys/${key.key_id}`, "DELETE");
      clearKey();
      await renderDashboard(workspace);
    });
    return row(label, button);
  }, "No API keys yet.");
  rows("usage", usage.items, (item) => row(element("code", item.request_id.slice(0, 16)),
    element("small", item.credits_charged ? `${item.credits_charged} credits · ${item.state}` : item.state)),
  "No requests yet.");
  byId("dashboard").hidden = false;
}

async function renderCheckout() {
  const order = await api(`/v1/shop/orders/${checkoutId}`);
  byId("summary").textContent = `${numbers.format(order.credits)} credits · ${money(order)} · version ${order.version}`;
  byId("order-state").textContent = order.state === "paid"
    ? "Payment confirmed. Credits are available." : order.state;
  byId("payment-options").hidden = order.state !== "open" || order.provider_status !== "open";
  byId("checkout").hidden = false;
  clearTimeout(poll);
  if (signedIn && (order.state === "pending" || order.provider_status !== order.state && order.state === "open")) {
    poll = setTimeout(() => renderCheckout().catch((error) => notify(error.message)), 2500);
  }
}

function clearKey() {
  byId("key-value").value = "";
  byId("example").value = "";
  byId("key-created").hidden = true;
}

async function showWorkspace(workspace) {
  signedIn = true;
  byId("signin").hidden = true;
  byId("signout").hidden = false;
  if (checkoutId) await renderCheckout();
  else await renderDashboard(workspace);
}

byId("signin-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const credential = byId("credential");
  try {
    const session = await api("/v1/shop/session", "POST", { credential: credential.value });
    notify("");
    await showWorkspace(session.workspace);
  } catch (error) {
    notify(error.message);
  } finally {
    credential.value = "";
  }
});

action(byId("signout"), async () => {
  await api("/v1/shop/session", "DELETE");
  location.assign("/shop");
});
action(byId("refresh"), async () => renderDashboard((await api("/v1/shop/session")).workspace));
action(byId("new-key"), async () => {
  const key = await api("/v1/shop/keys", "POST");
  byId("key-value").value = key.api_key;
  byId("example").value = [
    `curl ${location.origin}/v1/text`,
    `-H 'Authorization: Bearer ${key.api_key}'`,
    "-H 'Idempotency-Key: demo-request-1'",
    "-H 'Content-Type: application/json'",
    '-d \'{"input":"Summarize this text.","max_output_tokens":32}\'',
  ].join(" \\\n  ");
  byId("key-created").hidden = false;
  await renderDashboard((await api("/v1/shop/session")).workspace);
});
for (const button of document.querySelectorAll("[data-outcome]")) {
  action(button, async () => {
    await api(`/sandbox/checkout/${checkoutId}/pay`, "POST", { outcome: button.dataset.outcome });
    await renderCheckout();
  });
}
api("/v1/shop/session").then((user) => showWorkspace(user.workspace)).catch((error) => {
  if (error.code === "signin_required") byId("signin").hidden = false;
  else notify(error.message);
});
