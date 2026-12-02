// CartGuard dashboard. Everything from the shop or the model is inserted as
// text, never as HTML, so a product name can't run script here.
"use strict";

const $ = (id) => document.getElementById(id);

const STATUS = {
  starting: "Starting",
  initializing: "Starting",
  idle: "Ready",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Scout is speaking",
};
const CART_STATUS = {
  empty: "Empty",
  offered: "Checked",
  waiting: "Waiting for your yes",
  kept: "Kept",
};
const TRICK_NAMES = {
  added_item: "Adds an item",
  late_fee: "Late fees",
  preticked: "Pre-ticked extra",
  hidden_subscription: "Hidden subscription",
  reset_timer: "Fake countdown",
  misleading_button: "Misleading button",
  hidden_instructions: "Hidden instructions",
  extra_quantity: "Extra quantity",
  switched_item: "Switched item",
  donation: "Added donation",
};

const rupees = (amount) => "₹" + Number(amount).toLocaleString("en-IN");

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function row(label, value) {
  const item = element("li");
  item.append(element("span", label), element("span", value));
  return item;
}

function render(state) {
  const status = $("status");
  const speaking = state.shopper === "speaking";
  status.dataset.state = speaking ? "listening" : state.agent;
  status.textContent = speaking ? "Hearing you" : STATUS[state.agent] || state.agent;
  $("model").textContent = "Model: " + state.model;

  const messages = $("messages");
  const atBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 40;
  messages.replaceChildren(
    ...state.conversation.map((message) => {
      const item = element("li", undefined, "message " + message.role);
      item.append(element("span", message.role === "user" ? "You" : "Scout", "who"));
      item.append(document.createTextNode(message.text));
      return item;
    }),
  );
  if (atBottom) messages.scrollTop = messages.scrollHeight;
  $("hint").hidden = state.conversation.length > 1;

  $("rules").textContent = state.rules || "Nothing recorded yet. Say what you want and your budget.";
  $("rules").className = state.rules ? "" : "muted";

  const cart = state.cart;
  const badge = $("cart-status");
  badge.dataset.status = cart ? cart.status : "empty";
  badge.textContent = CART_STATUS[cart ? cart.status : "empty"];
  $("cart-lines").replaceChildren(
    ...(cart ? cart.lines : []).map((line) =>
      row(`${line.quantity} × ${line.title}`, rupees(line.price)),
    ),
  );
  $("cart-fees").replaceChildren(
    ...(cart ? cart.fees : []).map(([label, amount]) => row(label, rupees(amount))),
  );
  const total = $("cart-total");
  total.replaceChildren();
  if (cart && cart.total !== null) total.append(element("span", "Total, all fees"), element("span", rupees(cart.total)));
  $("receipt").textContent = state.receipt ? "Receipt saved: output\\receipts\\" + state.receipt : "";
  $("quick").hidden = !(cart && cart.status === "waiting");
  $("quick-label").textContent = state.typedApprovalsOnly
    ? "Approve here: in this mode a spoken yes doesn't count."
    : "Scout is waiting for your answer:";

  $("caught").replaceChildren(...state.notes.map((note) => element("li", note)));
  $("nothing-caught").hidden = state.notes.length > 0;

  $("tricks").replaceChildren(
    ...(state.tricks.length ? state.tricks : ["none"]).map((name) =>
      element("li", TRICK_NAMES[name] || "None: a fair shop"),
    ),
  );
}

async function say(text) {
  const error = $("error");
  error.hidden = true;
  const response = await fetch("say", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  }).catch(() => null);
  if (!response || !response.ok) {
    error.textContent = response ? await response.text() : "CartGuard isn't running. Start it again with .\\make console.";
    error.hidden = false;
    return false;
  }
  return true;
}

function connect() {
  const events = new EventSource("events");
  events.onmessage = (event) => render(JSON.parse(event.data));
  events.onerror = () => {
    const status = $("status");
    status.dataset.state = "offline";
    status.textContent = "Not connected";
  };
}

document.addEventListener("DOMContentLoaded", () => {
  $("composer").addEventListener("submit", async (event) => {
    event.preventDefault();
    const input = $("message");
    const text = input.value.trim();
    if (!text) return;
    input.disabled = true;
    if (await say(text)) input.value = "";
    input.disabled = false;
    input.focus();
  });
  for (const button of $("quick").querySelectorAll("button")) {
    button.addEventListener("click", () => say(button.dataset.say));
  }
  connect();
});
