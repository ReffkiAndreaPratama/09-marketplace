"use strict";

const $ = (id) => document.getElementById(id);
const money = (cents) => "$" + (cents / 100).toFixed(2);

async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = res.status === 204 ? null : await res.json();
  if (!res.ok) throw new Error(data && data.error ? data.error : `HTTP ${res.status}`);
  return data;
}

function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 2600);
}

async function loadStats() {
  try {
    const s = await api("GET", "/api/stats");
    $("stats-line").textContent =
      `${s.listings} listings · ${s.in_stock} in stock · ${s.orders} orders · ${money(s.revenue_cents)} revenue`;
  } catch (e) { /* keep last known */ }
}

async function loadOrders() {
  try {
    const data = await api("GET", "/api/orders");
    $("order-list").innerHTML = data.orders.slice(0, 8).map((o) =>
      `<li><span>${o.quantity} × ${escapeHtml(o.title)}</span><span class="meta">${money(o.total_cents)} · ${escapeHtml(o.buyer)}</span></li>`
    ).join("") || "<li>No orders yet.</li>";
  } catch (e) { /* ignore */ }
}

function escapeHtml(s) {
  const div = document.createElement("div");
  div.textContent = s;
  return div.innerHTML;
}

async function loadProducts() {
  const params = new URLSearchParams();
  if ($("q").value.trim()) params.set("q", $("q").value.trim());
  if ($("category").value) params.set("category", $("category").value);
  if ($("in-stock").checked) params.set("in_stock", "1");
  params.set("sort", $("sort").value);
  let data;
  try {
    data = await api("GET", `/api/products?${params}`);
  } catch (e) {
    toast("Could not load listings: " + e.message);
    return;
  }
  const grid = $("grid");
  grid.innerHTML = "";
  for (const p of data.products) {
    const card = document.createElement("article");
    card.className = "card";
    const soldOut = p.stock <= 0;
    card.innerHTML = `
      <h3>${escapeHtml(p.title)}</h3>
      <div class="badges">
        <span class="badge cat">${escapeHtml(p.category)}</span>
        <span class="badge">${escapeHtml(p.condition)}</span>
      </div>
      <p class="desc">${escapeHtml(p.description || "")}</p>
      <div class="row">
        <span class="price">${money(p.price_cents)}</span>
        <span class="stock">${soldOut ? "sold out" : `${p.stock} in stock`}</span>
      </div>
      <div class="row">
        <span class="seller">by ${escapeHtml(p.seller)}</span>
        <button class="buy" ${soldOut ? "disabled" : ""}>Buy</button>
      </div>`;
    card.querySelector(".buy").addEventListener("click", async () => {
      try {
        await api("POST", `/api/products/${p.id}/buy`, { quantity: 1, buyer: "web-buyer" });
        toast(`Bought: ${p.title}`);
        loadProducts(); loadStats(); loadOrders();
      } catch (e) {
        toast("Purchase failed: " + e.message);
      }
    });
    grid.appendChild(card);
  }
  $("empty").classList.toggle("hidden", data.products.length > 0);
}

for (const id of ["q", "category", "sort", "in-stock"]) {
  $(id).addEventListener("input", loadProducts);
  $(id).addEventListener("change", loadProducts);
}

$("toggle-sell").addEventListener("click", () => $("sell-form").classList.toggle("hidden"));

$("sell-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("sell-error").textContent = "";
  try {
    await api("POST", "/api/products", {
      title: $("s-title").value,
      price_cents: Number($("s-price").value),
      category: $("s-category").value,
      condition: $("s-condition").value,
      seller: $("s-seller").value,
      stock: Number($("s-stock").value || 1),
      description: $("s-desc").value,
    });
    toast("Listing published");
    ev.target.reset();
    $("sell-form").classList.add("hidden");
    loadProducts(); loadStats();
  } catch (e) {
    $("sell-error").textContent = e.message;
  }
});

loadProducts(); loadStats(); loadOrders();
