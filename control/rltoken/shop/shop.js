"use strict";

const byId = (id) => document.getElementById(id);
const checkoutId = /^\/sandbox\/checkout\/([a-f0-9]{32})$/.exec(location.pathname)?.[1];
const claiming = location.pathname === "/shop/claim";
const money = (order) => {
  const formatter = new Intl.NumberFormat(undefined, { style: "currency", currency: order.currency });
  return formatter.format(order.amount_minor / 10 ** formatter.resolvedOptions().maximumFractionDigits);
};
const numbers = new Intl.NumberFormat();
let signedIn = false;
let pricing;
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
  gifts_unavailable: "Gift packs are not on sale right now.",
  gift_not_ready: "This gift can no longer get a new claim link.",
  gift_not_found: "That claim code was not accepted. Ask the sender for a new link.",
  gift_claimed: "This gift has already been claimed.",
  gift_unavailable: "This gift cannot be claimed right now. Contact the sender.",
  rate_limited: "Too many attempts. Wait a moment and try again.",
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
    if (error.code === "signin_required") showSignin();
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

function showSignin() {
  clearTimeout(poll);
  signedIn = false;
  for (const id of ["dashboard", "checkout", "claim", "signout"]) byId(id).hidden = true;
  byId("signin").hidden = false;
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
  const [prices, balances, orders, keys, usage, { bonus }] = await Promise.all([
    api("/v1/pricing"), api("/v1/shop/balance"), api("/v1/shop/orders"),
    api("/v1/shop/keys"), api("/v1/shop/usage"), api("/v1/shop/bonus"),
  ]);
  pricing = prices;
  byId("workspace").textContent = workspace;
  byId("wallet").textContent = numbers.format(balances.wallet_credits_available);
  byId("daily").textContent = numbers.format(balances.daily_credits_available);
  byId("held").textContent = numbers.format(balances.wallet_credits_held);
  byId("limit").value = Math.floor(balances.daily_credit_limit);
  byId("low-text").textContent = `${numbers.format(balances.wallet_credits_available)} credits left, 20% or less of your pack.`;
  byId("low-balance").hidden = !balances.low_balance;
  byId("step-key").className = keys.keys.some((key) => !key.revoked) ? "done" : "";
  byId("steps").hidden = Number(balances.wallet_credits_available) === 0 ||
    usage.items.some((item) => item.state === "settled");
  byId("month").value ||= new Date().toISOString().slice(0, 7);
  byId("model-limits").textContent = `Text requests to ${pricing.model}. Up to ${numbers.format(pricing.max_input_tokens)} input tokens ` +
    `and ${numbers.format(pricing.max_output_tokens)} output tokens in each request.`;
  const rates = pricing.credits_per_token;
  byId("rates").textContent = `${rates.uncached_input} credit per input token, ${rates.cached_input} when cached, ${rates.output} per output token.`;
  rows("packs", pricing.packs, (pack) => {
    const card = element("article", undefined, "card pack");
    card.append(element("h3", pack.package_id), element("strong", money(pack)),
      element("span", `${numbers.format(pack.credits)} credits`));
    if (bonus?.package_id === pack.package_id) {
      card.append(element("span", `+ ${numbers.format(bonus.bonus_credits)} bonus credits when you buy for yourself`, "bonus"));
    }
    const buy = (label, type, className) => {
      const button = element("button", label, className);
      const quote = `${type}/${pack.package_id}/${pack.version}`;
      action(button, async () => {
        if (!quotes.has(quote)) quotes.set(quote, crypto.randomUUID());
        try {
          const order = await api("/v1/shop/orders", "POST",
            { package_id: pack.package_id, version: pack.version, checkout_type: type }, quotes.get(quote));
          location.assign(order.checkout_url);
        } catch (error) {
          if (error.code === "offer_changed") await renderDashboard(workspace);
          throw error;
        }
      });
      card.append(button);
    };
    buy("Buy for myself", "self", "primary");
    if (pricing.gifts_enabled) buy("Buy as a gift", "gift");
    return card;
  }, "No packs are published.");
  calculate();
  rows("orders", orders.orders, (order) => {
    const link = element("a", `${money(order)} · ${numbers.format(order.credits)}${order.bonus_credits
      ? ` + ${numbers.format(order.bonus_credits)} bonus` : ""} credits`);
    link.href = order.checkout_url;
    return row(link, element("small", order.gift_status ? `gift · ${order.gift_status}` : order.state));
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
  const gift = order.checkout_type === "gift";
  byId("summary").textContent = `${numbers.format(order.credits)} credits · ${money(order)} · version ${order.version}`;
  byId("bonus").textContent = `Includes ${numbers.format(order.bonus_credits)} bonus credits, once per workspace. ` +
    "They have no cash value and cannot be moved. A refund of this order removes the unused bonus.";
  byId("bonus").hidden = !order.bonus_credits;
  byId("order-state").textContent = {
    paid: "Payment confirmed. Credits are available.",
    ready: "Payment confirmed. The gift is ready to claim.",
    claimed: "The recipient has claimed this gift.",
  }[order.gift_status || order.state] || order.state;
  if (gift && byId("gift").hidden) {
    const { model } = await api("/v1/pricing");
    byId("gift-model").textContent = `${numbers.format(order.credits)} credits for text requests to ${model} on this service.`;
  }
  byId("gift").hidden = !gift;
  byId("gift-delivery").hidden = order.gift_status !== "ready";
  byId("gift-link").textContent = order.gift_code_active ? "Replace claim link" : "Create claim link";
  byId("gift-hint").textContent = order.gift_code_active
    ? "A claim link is active. Replacing it stops the old link from working." : "";
  if (order.gift_status !== "ready") clearGift();
  byId("payment-options").hidden = order.state !== "open" || order.provider_status !== "open";
  byId("checkout").hidden = false;
  clearTimeout(poll);
  if (signedIn && (order.state === "pending" || order.provider_status !== order.state && order.state === "open")) {
    poll = setTimeout(() => renderCheckout().catch((error) => notify(error.message)), 2500);
  }
}

function calculate() {
  const [input, output] = ["calc-input", "calc-output"].map((id) => byId(id).valueAsNumber);
  if (!(input >= 1 && output >= 1)) {
    byId("calc-result").textContent = "Enter both token counts.";
    return;
  }
  const rates = pricing.credits_per_token;
  const cost = input * rates.uncached_input + output * rates.output;
  const packs = pricing.packs.map((pack) =>
    `${numbers.format(Math.floor(pack.credits / cost))} such requests from ${pack.package_id}`);
  byId("calc-result").textContent = [`${numbers.format(cost)} credits for each request`, ...packs].join(" · ");
}

function clearKey() {
  byId("key-value").value = "";
  byId("example").value = "";
  byId("key-created").hidden = true;
}

function clearGift() {
  byId("gift-url").value = "";
  byId("gift-created").hidden = true;
}

function readClaimLink() {
  // Keep the code out of the address bar and history. The server never receives the fragment.
  if (!claiming || !location.hash) return;
  byId("claim-code").value = location.hash.slice(1);
  history.replaceState(null, "", location.pathname);
}

async function showWorkspace(workspace) {
  signedIn = true;
  byId("signin").hidden = true;
  byId("signout").hidden = false;
  if (claiming) {
    byId("claim-target").textContent =
      `The credits will be added to workspace ${workspace}. A gift can be claimed once and cannot be moved afterwards.`;
    byId("claim").hidden = false;
  } else if (checkoutId) await renderCheckout();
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

byId("claim-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  notify("");
  try {
    const gift = await api("/v1/shop/gifts/claim", "POST", { code: byId("claim-code").value.trim() });
    byId("claim-form").hidden = true;
    byId("claim-code").value = "";
    byId("claim-target").textContent = `${numbers.format(gift.credits)} credits are now in workspace ${gift.workspace}.`;
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
});

byId("limit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const saved = await api("/v1/shop/daily-limit", "PUT", { credits: byId("limit").valueAsNumber });
    await renderDashboard(byId("workspace").textContent);
    notify(saved.effective_utc_day > new Date().toISOString().slice(0, 10)
      ? "You have already used more than that today. The new limit starts at midnight UTC." : "Daily limit saved.");
  } catch (error) {
    notify(error.message);
  }
});
byId("calculator").addEventListener("input", calculate);
byId("calculator").addEventListener("submit", (event) => event.preventDefault());

action(byId("gift-link"), async () => {
  const gift = await api(`/v1/shop/orders/${checkoutId}/gift-code`, "POST");
  byId("gift-url").value = location.origin + gift.claim_path;
  byId("gift-created").hidden = false;
  await renderCheckout();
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
api("/v1/pricing").then(({ support_contact: contact }) => {
  byId("support").textContent = `Help, refunds and abuse reports: ${contact}`;
  byId("support").hidden = !contact;
}).catch(() => {});
readClaimLink();
window.addEventListener("hashchange", readClaimLink);
api("/v1/shop/session").then((user) => showWorkspace(user.workspace)).catch((error) => {
  if (error.code !== "signin_required") notify(error.message);
});
