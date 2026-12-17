/* Punto Libre — local-first point of sale. No dependencies, no external requests. */
"use strict";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

const state = {
  settings: null,
  categories: [],
  products: [],
  cart: new Map(),
  discountCents: 0,
  payment: "cash",
  posQuery: "",
  posCategoryId: null,
  inventory: { query: "", categoryId: "", low: false, inactive: false },
  activeView: "pos",
  currentSale: null,
  saleFromCheckout: false,
  submittingSale: false,
  historySales: [],
  report: null,
  currentFiscalDraft: null,
  customers: [],
  customerQuery: "",
  customerIncludeInactive: false,
  posCustomerId: "",
  currentCustomerAccount: null,
  accountCustomerId: null,
  shift: null,
  shiftHistory: [],
};

const VIEW_META = {
  pos: { title: "Caja", eyebrow: "Punto de venta" },
  shifts: { title: "Turnos", eyebrow: "Control de efectivo" },
  inventory: { title: "Inventario", eyebrow: "Productos y existencias" },
  history: { title: "Historial", eyebrow: "Ventas y tickets" },
  customers: { title: "Clientes", eyebrow: "Cuentas por cobrar" },
  reports: { title: "Reportes", eyebrow: "Números del negocio" },
  settings: { title: "Ajustes", eyebrow: "Configuración local" },
};

const LOCALE = "es-PA";
const PAYMENT_LABELS = {
  cash: "Efectivo",
  yappy: "Yappy",
  clave: "Clave",
  card: "Tarjeta",
  ach: "ACH Directo",
  transfer: "Transferencia",
  credit: "Crédito",
  mixed: "Pago mixto",
};
const PAYMENT_ORDER = ["cash", "yappy", "clave", "card", "ach", "transfer", "credit"];
const TAX_LABELS = { "00": "Exento", "01": "7%", "02": "10%", "03": "15%" };
const PAYMENT_REFERENCE_HINTS = {
  card: {
    label: "Código de aprobación o referencia de tarjeta",
    placeholder: "Ej. 123456",
    hint: "Cobra en la terminal y registra el código de aprobación del voucher.",
  },
  clave: {
    label: "Referencia o autorización de Clave",
    placeholder: "Ej. AUTH-123456",
    hint: "Clave es la red de débito panameña. Cobra en tu terminal o adquirente y registra la autorización.",
  },
  yappy: {
    label: "Número de confirmación de Yappy",
    placeholder: "Ej. 87654321",
    hint: "Recibe el pago en la app de Yappy del comercio y registra la referencia antes de cerrar el ticket.",
  },
  ach: {
    label: "Referencia ACH Directo",
    placeholder: "Ej. 202612170001",
    hint: "Confirma la transferencia en tu banca en línea y registra el número de referencia u operación.",
  },
  transfer: {
    label: "Referencia de transferencia",
    placeholder: "Ej. 987654321",
    hint: "Verifica el abono en tu cuenta y registra la referencia de la transferencia.",
  },
};

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  const append = (child) => {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) child.forEach(append);
    else if (child instanceof Node) node.appendChild(child);
    else node.appendChild(document.createTextNode(String(child)));
  };
  children.forEach(append);
  return node;
}

function setChildren(parent, ...children) {
  parent.replaceChildren();
  const append = (child) => {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) child.forEach(append);
    else if (child instanceof Node) parent.appendChild(child);
    else parent.appendChild(document.createTextNode(String(child)));
  };
  children.forEach(append);
}

function makeId(prefix) {
  return `${prefix}-${Math.random().toString(36).slice(2, 9)}`;
}

async function api(path, options = {}) {
  const method = options.method || "GET";
  const init = { method, headers: { Accept: "application/json" } };
  if (options.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch {
    const error = new Error("No se pudo conectar con el servidor local.");
    error.code = "network_error";
    throw error;
  }
  let payload = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const info = payload && payload.error ? payload.error : {};
    const error = new Error(info.message || `La operación falló (HTTP ${response.status}).`);
    error.code = info.code || "request_failed";
    error.details = info.details;
    error.status = response.status;
    throw error;
  }
  return payload;
}

// ---------------------------------------------------------------- formatting
const amountFormatter = new Intl.NumberFormat(LOCALE, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function money(cents, withSymbol = true) {
  const value = Number(cents) || 0;
  const symbol = (state.settings && state.settings.currency_symbol) || "$";
  const amount = amountFormatter.format(Math.abs(value) / 100);
  if (!withSymbol) return `${value < 0 ? "-" : ""}${amount}`;
  return `${value < 0 ? "-" : ""}${symbol}${amount}`;
}

function parseAmount(value) {
  const raw = String(value ?? "").trim().replace(/\s/g, "");
  if (raw === "") return null;
  let cleaned = raw.replace(/\$/g, "").replace(/^(MXN|USD|PAB|B\/\.)/i, "");
  if (cleaned.includes(",")) {
    cleaned = cleaned.includes(".") ? cleaned.replace(/,/g, "") : cleaned.replace(",", ".");
  }
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) {
    throw new Error("Escribe un importe válido con máximo dos decimales.");
  }
  return Math.round(Number(cleaned) * 100);
}

function parseIntegerInput(value) {
  const raw = String(value ?? "").trim();
  if (!/^-?\d+$/.test(raw)) throw new Error("Escribe un número entero.");
  return Number(raw);
}

function normalizeSearch(value) {
  return String(value ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

function localDateString(dateObj) {
  const year = dateObj.getFullYear();
  const month = String(dateObj.getMonth() + 1).padStart(2, "0");
  const day = String(dateObj.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function todayLocal() {
  return localDateString(new Date());
}

function addDays(dateString, days) {
  const [year, month, day] = dateString.split("-").map(Number);
  return localDateString(new Date(year, month - 1, day + days));
}

function formatDateTime(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso || "";
  return date.toLocaleString(LOCALE, {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatLongDate(iso) {
  return iso.toLocaleDateString(LOCALE, {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
}

function stockStatus(product) {
  if (!product.active) return { label: "Archivado", cls: "is-neutral" };
  if (product.stock <= 0) return { label: "Sin stock", cls: "is-out" };
  if (product.stock <= product.min_stock) return { label: "Stock bajo", cls: "is-low" };
  return { label: "Disponible", cls: "" };
}

function toast(message, type = "info") {
  const node = h("div", { class: `toast${type === "error" ? " is-error" : ""}`, text: message });
  $("#toasts").appendChild(node);
  window.setTimeout(() => {
    node.classList.add("is-leaving");
    window.setTimeout(() => node.remove(), 220);
  }, 3400);
}

function showGlobalError(message) {
  const box = $("#global-alert");
  box.textContent = message;
  box.hidden = !message;
}

function setFormError(id, message) {
  const box = $(`#${id}`);
  if (!box) return;
  box.replaceChildren();
  if (!message) {
    box.hidden = true;
    return;
  }
  if (typeof message === "string") box.textContent = message;
  else box.appendChild(message);
  box.hidden = false;
}

function openDialog(id) {
  const dialog = $(`#${id}`);
  if (!dialog.open) dialog.showModal();
}

function closeDialog(id) {
  const dialog = $(`#${id}`);
  if (dialog.open) dialog.close();
}

// --------------------------------------------------------------- bootstrap
async function init() {
  bindEvents();
  const today = todayLocal();
  $("#current-date").textContent = formatLongDate(new Date());
  $("#history-from").value = addDays(today, -6);
  $("#history-to").value = today;
  $("#report-from").value = today;
  $("#report-to").value = today;
  try {
    const bootstrap = await api("/api/bootstrap");
    state.settings = bootstrap.settings;
    state.categories = bootstrap.categories;
    syncSettingsUi();
    await loadProducts();
    await loadCustomers();
    await refreshShiftStatus();
    renderSettingsForm();
    $("#app-loading").hidden = true;
    $("#app-content").hidden = false;
    showView("pos");
  } catch (error) {
    $("#app-loading").hidden = true;
    $("#app-content").hidden = true;
    showGlobalError(`No se pudo abrir la caja: ${error.message}`);
  }
}

function syncSettingsUi() {
  const name = (state.settings && state.settings.store_name) || "Mi tienda";
  $("#store-name-top").textContent = name;
  document.title = `${name} · Punto Libre`;
}

async function refreshCategories() {
  const data = await api("/api/categories");
  state.categories = data.categories;
  renderCategoryChips();
  syncCategorySelects();
}

async function loadProducts() {
  const data = await api("/api/products?include_inactive=1");
  state.products = data.products;
  const byId = new Map(state.products.map((product) => [product.id, product]));
  for (const [productId, quantity] of Array.from(state.cart.entries())) {
    const product = byId.get(productId);
    if (!product || !product.active) {
      state.cart.delete(productId);
      continue;
    }
    if (!state.settings.allow_negative_stock && quantity > product.stock) {
      if (product.stock > 0) state.cart.set(productId, product.stock);
      else state.cart.delete(productId);
    }
  }
  renderLowStockBadge();
  renderProducts();
  renderCart();
  renderInventory();
}

function renderLowStockBadge() {
  const low = state.products.filter((product) => product.active && product.low_stock).length;
  const badge = $("#nav-low-count");
  badge.textContent = String(low);
  badge.hidden = low === 0;
}

// -------------------------------------------------------------- navigation
function showView(view) {
  if (!VIEW_META[view]) return;
  state.activeView = view;
  $$(".nav-item").forEach((button) => {
    const active = button.dataset.view === view;
    button.classList.toggle("is-active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  $$(".view").forEach((section) => {
    section.hidden = section.id !== `view-${view}`;
  });
  $("#page-title").textContent = VIEW_META[view].title;
  $("#page-eyebrow").textContent = VIEW_META[view].eyebrow;
  const main = $(".main-content");
  if (main) main.scrollTo({ top: 0, behavior: "instant" });
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "pos") {
    renderProducts();
    window.setTimeout(() => {
      if (state.activeView === "pos") $("#product-search").focus();
    }, 50);
  } else if (view === "shifts") {
    loadShifts();
  } else if (view === "inventory") {
    renderInventory();
  } else if (view === "history") {
    loadHistory();
  } else if (view === "customers") {
    loadCustomers();
  } else if (view === "reports") {
    loadReport();
  } else if (view === "settings") {
    renderSettingsForm();
    refreshFiscalReadiness();
  }
}

// ----------------------------------------------------------------- POS view
function renderCategoryChips() {
  const container = $("#category-chips");
  container.replaceChildren();
  if (state.posCategoryId && !state.categories.some((cat) => cat.id === state.posCategoryId)) {
    state.posCategoryId = null;
  }
  container.appendChild(
    h(
      "button",
      {
        type: "button",
        class: `chip${state.posCategoryId === null ? " is-active" : ""}`,
        "aria-pressed": state.posCategoryId === null ? "true" : "false",
        onclick: () => {
          state.posCategoryId = null;
          renderCategoryChips();
          renderProducts();
        },
      },
      "Todos"
    )
  );
  for (const category of state.categories) {
    container.appendChild(
      h(
        "button",
        {
          type: "button",
          class: `chip${state.posCategoryId === category.id ? " is-active" : ""}`,
          "aria-pressed": state.posCategoryId === category.id ? "true" : "false",
          onclick: () => {
            state.posCategoryId = category.id;
            renderCategoryChips();
            renderProducts();
          },
        },
        category.name
      )
    );
  }
}

function visiblePosProducts() {
  const query = normalizeSearch(state.posQuery);
  return state.products.filter((product) => {
    if (!product.active) return false;
    if (state.posCategoryId !== null && product.category_id !== state.posCategoryId) return false;
    if (!query) return true;
    return normalizeSearch(product.name).includes(query) || normalizeSearch(product.sku).includes(query);
  });
}

function renderProducts() {
  const grid = $("#product-grid");
  const products = visiblePosProducts();
  const shown = products.slice(0, 120);
  grid.replaceChildren();
  for (const product of shown) {
    const out = product.stock <= 0 && !state.settings.allow_negative_stock;
    const stockText =
      product.stock <= 0
        ? "Sin stock"
        : product.stock <= product.min_stock
          ? `${product.stock} disp. · bajo`
          : `${product.stock} disp.`;
    const stockClass =
      product.stock <= 0 ? " is-out" : product.stock <= product.min_stock ? " is-low" : "";
    const card = h(
      "button",
      {
        type: "button",
        class: "product-card",
        disabled: out,
        "aria-label": `${product.name}. ${money(product.price_cents)}. ${stockText}`,
        onclick: () => addToCart(product.id),
      },
      h(
        "div",
        { class: "product-topline" },
        h("span", { class: "product-tag", text: product.category_name || "Sin categoría" }),
        h("span", { class: `stock-dot${stockClass}`, text: stockText })
      ),
      h("h3", { text: product.name }),
      h(
        "div",
        { class: "product-card-bottom" },
        h(
          "div",
          {},
          h("div", { class: "product-price", text: money(product.price_cents) }),
          h("div", { class: "product-sku", text: product.sku })
        ),
        out ? null : h("span", { class: "add-bubble", "aria-hidden": "true", text: "+" })
      )
    );
    grid.appendChild(card);
  }
  const total = products.length;
  let label = total === 1 ? "1 producto" : `${total} productos`;
  if (total > shown.length) label += ` · mostrando ${shown.length}, afina tu búsqueda`;
  if (!state.settings.allow_negative_stock) label += " · toca para agregar";
  $("#product-count-label").textContent = label;
  $("#product-empty").hidden = total > 0;
  grid.hidden = total === 0;
}

function cartEntries() {
  const byId = new Map(state.products.map((product) => [product.id, product]));
  const entries = [];
  for (const [productId, quantity] of state.cart.entries()) {
    const product = byId.get(productId);
    if (product) entries.push({ product, quantity });
  }
  return entries;
}

function addToCart(productId) {
  const product = state.products.find((item) => item.id === productId);
  if (!product || !product.active) return false;
  const current = state.cart.get(productId) || 0;
  const next = current + 1;
  if (!state.settings.allow_negative_stock && next > product.stock) {
    toast(`Solo hay ${product.stock} pieza(s) de “${product.name}”.`, "error");
    return false;
  }
  state.cart.set(productId, next);
  renderCart();
  return true;
}

function changeQuantity(productId, delta) {
  const product = state.products.find((item) => item.id === productId);
  if (!product) return;
  const current = state.cart.get(productId) || 0;
  const next = current + delta;
  if (next <= 0) {
    state.cart.delete(productId);
  } else {
    if (!state.settings.allow_negative_stock && next > product.stock) {
      toast(`Solo hay ${product.stock} pieza(s) de “${product.name}”.`, "error");
      return;
    }
    state.cart.set(productId, next);
  }
  renderCart();
}

function clearCart() {
  state.cart.clear();
  state.discountCents = 0;
  state.payment = "cash";
  state.posCustomerId = "";
  $("#discount-input").value = "0";
  $("#cash-received").value = "";
  $("#payment-reference").value = "";
  $("#sale-customer").value = "";
  resetMixedPaymentFields();
  renderCart();
  renderPaymentSelection();
}

function selectedPosCustomer() {
  if (!state.posCustomerId) return null;
  return state.customers.find((customer) => String(customer.id) === String(state.posCustomerId)) || null;
}

const MIXED_PAYMENT_METHODS = ["cash", "yappy", "clave", "card", "ach", "transfer", "credit"];

function resetMixedPaymentFields() {
  for (const method of MIXED_PAYMENT_METHODS) {
    $(`#mixed-${method}-amount`).value = "";
    const reference = $(`#mixed-${method}-ref`);
    if (reference) reference.value = "";
  }
  $("#mixed-cash-tendered").value = "";
}

function collectMixedPayments() {
  const entries = [];
  let applied = 0;
  for (const method of MIXED_PAYMENT_METHODS) {
    const raw = $(`#mixed-${method}-amount`).value.trim();
    if (!raw) continue;
    const amount = parseAmount(raw);
    if (!amount || amount <= 0) throw new Error(`El importe de ${PAYMENT_LABELS[method]} debe ser mayor que cero.`);
    let tendered = amount;
    let reference;
    if (method === "cash") {
      const rawTendered = $("#mixed-cash-tendered").value.trim();
      tendered = rawTendered ? parseAmount(rawTendered) : amount;
      if (tendered === null || tendered < amount) {
        throw new Error(`El efectivo recibido debe cubrir los ${money(amount)} aplicados en efectivo.`);
      }
    } else if (method !== "credit") {
      reference = $(`#mixed-${method}-ref`).value.trim();
      if (!reference) {
        throw new Error(`Registra la referencia de ${PAYMENT_LABELS[method]} para el monto asignado.`);
      }
    }
    entries.push({ method, amount_cents: amount, tendered_cents: tendered, reference });
    applied += amount;
  }
  return { entries, applied };
}

function updateMixedSummary() {
  if (!$("#mixed-panel")) return;
  let applied = 0;
  for (const method of MIXED_PAYMENT_METHODS) {
    const raw = $(`#mixed-${method}-amount`).value.trim();
    if (!raw) continue;
    try {
      const value = parseAmount(raw);
      if (value && value > 0) applied += value;
    } catch {
      // Keep the running total informative while the cashier types.
    }
  }
  const entries = cartEntries();
  const subtotal = entries.reduce((sum, entry) => sum + entry.product.price_cents * entry.quantity, 0);
  const total = Math.max(0, subtotal - Math.min(state.discountCents, subtotal));
  $("#mixed-applied").textContent = money(applied);
  const remaining = total - applied;
  $("#mixed-remaining").textContent = remaining >= 0 ? money(remaining) : `Excede por ${money(-remaining)}`;
}

function renderPosCustomerSelect() {
  const select = $("#sale-customer");
  if (!select) return;
  const previous = state.posCustomerId;
  select.replaceChildren(h("option", { value: "" }, "Público general"));
  for (const customer of state.customers.filter((item) => item.active)) {
    select.appendChild(
      h(
        "option",
        { value: String(customer.id) },
        `${customer.code} · ${customer.name}${customer.balance_cents > 0 ? ` — saldo ${money(customer.balance_cents)}` : ""}`
      )
    );
  }
  const stillExists = state.customers.some(
    (customer) => customer.active && String(customer.id) === String(previous)
  );
  state.posCustomerId = stillExists ? String(previous) : "";
  select.value = state.posCustomerId;
}

function renderPaymentSelection() {
  $$(".payment-option").forEach((button) => {
    const active = button.dataset.payment === state.payment;
    button.classList.toggle("is-selected", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const isCash = state.payment === "cash";
  const isCredit = state.payment === "credit";
  const isMixed = state.payment === "mixed";
  $("#cash-panel").hidden = !isCash;
  $("#electronic-payment-panel").hidden = isCash || isCredit || isMixed;
  $("#credit-panel").hidden = !isCredit;
  $("#mixed-panel").hidden = !isMixed;
  if (!isCash && !isCredit && !isMixed) {
    const copy = PAYMENT_REFERENCE_HINTS[state.payment] || {
      label: "Referencia de pago",
      placeholder: "Código de confirmación",
      hint: "Confirma el cobro y registra su referencia.",
    };
    $("#payment-reference-label").textContent = copy.label;
    $("#payment-reference").placeholder = copy.placeholder;
    $("#payment-reference-hint").textContent = copy.hint;
  }
  if (isCredit) {
    const customer = selectedPosCustomer();
    const entries = cartEntries();
    const subtotal = entries.reduce((sum, entry) => sum + entry.product.price_cents * entry.quantity, 0);
    const total = Math.max(0, subtotal - Math.min(state.discountCents, subtotal));
    if (!customer) {
      $("#credit-hint").textContent =
        "Selecciona un cliente con línea de crédito para cobrar a crédito.";
      $("#credit-current-balance").textContent = "—";
      $("#credit-available").textContent = "—";
    } else {
      const available = customer.available_credit_cents;
      const enough = total > 0 && total <= available;
      $("#credit-hint").textContent = enough
        ? `Se cargarán ${money(total)} a la cuenta de ${customer.name}.`
        : customer.credit_limit_cents <= 0
          ? `${customer.name} no tiene una línea de crédito configurada.`
          : `Crédito insuficiente: esta venta necesita ${money(total)} y solo hay ${money(available)} disponible.`;
      $("#credit-current-balance").textContent = money(customer.balance_cents);
      $("#credit-available").textContent = money(available);
    }
  }
  if (isMixed) updateMixedSummary();
}

function renderCart() {
  const entries = cartEntries();
  const lines = $("#cart-lines");
  lines.replaceChildren();
  for (const { product, quantity } of entries) {
    const lineTotal = product.price_cents * quantity;
    lines.appendChild(
      h(
        "div",
        { class: "cart-line" },
        h(
          "div",
          {},
          h("div", { class: "cart-line-name", text: product.name, title: product.name }),
          h("div", { class: "cart-line-meta", text: `${money(product.price_cents)} c/u · ${product.sku}` })
        ),
        h(
          "div",
          { class: "cart-line-side" },
          h(
            "div",
            { class: "qty-control", "aria-label": `Cantidad de ${product.name}` },
            h(
              "button",
              {
                type: "button",
                "aria-label": `Quitar una pieza de ${product.name}`,
                onclick: () => changeQuantity(product.id, -1),
              },
              "−"
            ),
            h("span", { text: String(quantity) }),
            h(
              "button",
              {
                type: "button",
                "aria-label": `Agregar una pieza de ${product.name}`,
                onclick: () => changeQuantity(product.id, 1),
              },
              "+"
            )
          ),
          h("div", { class: "cart-line-total", text: money(lineTotal) }),
          h(
            "button",
            {
              type: "button",
              class: "remove-line",
              onclick: () => {
                state.cart.delete(product.id);
                renderCart();
              },
            },
            "Quitar"
          )
        )
      )
    );
  }
  $("#cart-empty").hidden = entries.length > 0;
  $("#clear-cart").hidden = entries.length === 0;
  renderPaymentSelection();
  updateCartTotals();
}

function updateCartTotals() {
  const entries = cartEntries();
  const subtotal = entries.reduce((sum, entry) => sum + entry.product.price_cents * entry.quantity, 0);
  const discount = Math.min(state.discountCents, subtotal);
  const total = Math.max(0, subtotal - discount);
  $("#cart-subtotal").textContent = money(subtotal);
  $("#cart-total").textContent = money(total);
  const checkout = $("#checkout-button");
  checkout.disabled = entries.length === 0 || state.submittingSale;
  $("#checkout-label").textContent = state.submittingSale
    ? "Procesando…"
    : entries.length
      ? `Cobrar ${money(total)}`
      : "Cobrar";
  const changeEl = $("#cash-change");
  if (state.payment === "cash") {
    let paid = null;
    try {
      paid = parseAmount($("#cash-received").value);
    } catch {
      paid = null;
    }
    if (paid === null) {
      changeEl.textContent = money(0);
    } else if (paid >= total) {
      changeEl.textContent = money(paid - total);
    } else {
      changeEl.textContent = `Faltan ${money(total - paid)}`;
    }
  }
  if (state.payment === "credit") renderPaymentSelection();
  if (state.payment === "mixed") updateMixedSummary();
}

function handleSearchEnter() {
  const raw = $("#product-search").value.trim();
  if (!raw) return;
  const exact = state.products.find(
    (product) => product.active && product.sku.toLowerCase() === raw.toLowerCase()
  );
  if (exact) {
    if (addToCart(exact.id)) {
      state.posQuery = "";
      $("#product-search").value = "";
      renderProducts();
    }
    return;
  }
  const visible = visiblePosProducts();
  if (visible.length === 1) {
    if (addToCart(visible[0].id)) {
      state.posQuery = "";
      $("#product-search").value = "";
      renderProducts();
    }
  } else if (visible.length === 0) {
    toast("No hay productos que coincidan con la búsqueda.", "error");
  } else {
    toast("Varios productos coinciden. Elige uno de las tarjetas.");
  }
}

async function checkout() {
  if (state.submittingSale) return;
  const entries = cartEntries();
  if (!entries.length) return;
  const subtotal = entries.reduce((sum, entry) => sum + entry.product.price_cents * entry.quantity, 0);
  if (state.discountCents < 0) {
    toast("El descuento no puede ser negativo.", "error");
    return;
  }
  if (state.discountCents > subtotal) {
    toast("El descuento no puede ser mayor que el subtotal.", "error");
    return;
  }
  const total = subtotal - state.discountCents;
  let paidCents = total;
  let paymentReference = "";
  let mixedEntries = null;
  const customer = selectedPosCustomer();
  const customerId = customer ? customer.id : undefined;
  if (state.payment === "cash") {
    try {
      paidCents = parseAmount($("#cash-received").value);
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    if (paidCents === null) {
      toast("Escribe el efectivo recibido del cliente.", "error");
      $("#cash-received").focus();
      return;
    }
    if (paidCents < total) {
      toast(`Faltan ${money(total - paidCents)} para cubrir el total.`, "error");
      return;
    }
  } else if (state.payment === "credit") {
    if (!customer) {
      toast("Selecciona un cliente para cobrar a crédito.", "error");
      $("#sale-customer").focus();
      return;
    }
    if (total > customer.available_credit_cents) {
      toast(
        customer.credit_limit_cents <= 0
          ? `${customer.name} no tiene línea de crédito configurada.`
          : `Crédito insuficiente. Disponible: ${money(customer.available_credit_cents)}; total: ${money(total)}.`,
        "error"
      );
      return;
    }
  } else if (state.payment === "mixed") {
    try {
      const mixed = collectMixedPayments();
      if (!mixed.entries.length) throw new Error("Asigna al menos una forma de pago al ticket.");
      if (mixed.applied !== total) {
        throw new Error(
          `Las formas de pago suman ${money(mixed.applied)} y el total es ${money(total)}. Ajusta la diferencia.`
        );
      }
      const creditLine = mixed.entries.find((entry) => entry.method === "credit");
      if (creditLine) {
        if (!customer) throw new Error("Selecciona un cliente para la porción a crédito.");
        if (creditLine.amount_cents > customer.available_credit_cents) {
          throw new Error(
            `Crédito insuficiente. Disponible: ${money(customer.available_credit_cents)}; asignado: ${money(creditLine.amount_cents)}.`
          );
        }
      }
      mixedEntries = mixed.entries;
    } catch (error) {
      toast(error.message, "error");
      return;
    }
  } else {
    paymentReference = $("#payment-reference").value.trim();
    if (!paymentReference) {
      toast(`Registra la referencia de confirmación de ${PAYMENT_LABELS[state.payment]}.`, "error");
      $("#payment-reference").focus();
      return;
    }
    if (paymentReference.length > 80) {
      toast("La referencia de pago no puede exceder 80 caracteres.", "error");
      return;
    }
  }
  state.submittingSale = true;
  updateCartTotals();
  try {
    const salePayload = mixedEntries
      ? { items: entries.map((entry) => ({ product_id: entry.product.id, quantity: entry.quantity })), discount_cents: state.discountCents, payments: mixedEntries, customer_id: customerId }
      : {
          items: entries.map((entry) => ({ product_id: entry.product.id, quantity: entry.quantity })),
          discount_cents: state.discountCents,
          payment_method: state.payment,
          paid_cents: state.payment === "cash" ? paidCents : undefined,
          payment_reference: ["cash", "credit"].includes(state.payment) ? undefined : paymentReference,
          customer_id: customerId,
        };
    const sale = await api("/api/sales", {
      method: "POST",
      body: salePayload,
    });
    state.cart.clear();
    state.discountCents = 0;
    state.payment = "cash";
    state.posCustomerId = "";
    $("#discount-input").value = "0";
    $("#cash-received").value = "";
    $("#payment-reference").value = "";
    $("#sale-customer").value = "";
    resetMixedPaymentFields();
    state.submittingSale = false;
    renderCart();
    await Promise.all([loadProducts(), loadCustomers(), refreshShiftStatus()]);
    openSaleDialog(sale, true);
    toast(`Venta ${sale.folio} cobrada correctamente.`);
  } catch (error) {
    state.submittingSale = false;
    updateCartTotals();
    toast(error.message, "error");
    if (
      [
        "insufficient_stock",
        "product_inactive",
        "product_not_found",
        "network_error",
        "credit_limit_exceeded",
        "customer_inactive",
        "customer_not_found",
      ].includes(error.code)
    ) {
      try {
        await Promise.all([loadProducts(), loadCustomers()]);
      } catch {
        // The original error already explains what happened.
      }
    }
  }
}

// --------------------------------------------------------------- inventory
function syncCategorySelects() {
  const filter = $("#inventory-category");
  const selected = filter.value;
  filter.replaceChildren(h("option", { value: "" }, "Todas las categorías"));
  for (const category of state.categories) {
    filter.appendChild(
      h(
        "option",
        { value: String(category.id), selected: String(category.id) === selected ? true : null },
        category.name
      )
    );
  }
  if (selected && state.categories.some((category) => String(category.id) === selected)) {
    filter.value = selected;
  } else {
    filter.value = "";
  }
}

function fillProductCategorySelect(selectedId) {
  const select = $("#product-category");
  select.replaceChildren(h("option", { value: "" }, "Sin categoría"));
  for (const category of state.categories) {
    select.appendChild(h("option", { value: String(category.id) }, category.name));
  }
  select.value = selectedId === null || selectedId === undefined ? "" : String(selectedId);
}

function visibleInventoryProducts() {
  const query = normalizeSearch(state.inventory.query);
  const categoryFilter = state.inventory.categoryId ? Number(state.inventory.categoryId) : null;
  return state.products.filter((product) => {
    if (!state.inventory.inactive && !product.active) return false;
    if (state.inventory.low && !(product.active && product.low_stock)) return false;
    if (categoryFilter !== null && product.category_id !== categoryFilter) return false;
    if (!query) return true;
    return normalizeSearch(product.name).includes(query) || normalizeSearch(product.sku).includes(query);
  });
}

function renderInventory() {
  if (!state.settings) return;
  $("#inventory-search").value = state.inventory.query;
  $("#inventory-low").checked = state.inventory.low;
  $("#inventory-inactive").checked = state.inventory.inactive;
  if (
    state.inventory.categoryId &&
    !state.categories.some((category) => String(category.id) === String(state.inventory.categoryId))
  ) {
    state.inventory.categoryId = "";
  }
  syncCategorySelects();
  $("#inventory-category").value = state.inventory.categoryId || "";
  const products = visibleInventoryProducts();
  const shown = products.slice(0, 400);
  const body = $("#inventory-body");
  body.replaceChildren();
  for (const product of shown) {
    const status = stockStatus(product);
    body.appendChild(
      h(
        "tr",
        {},
        h("td", { class: "sku-cell", text: product.sku }),
        h(
          "td",
          { class: "product-cell" },
          h("strong", { text: product.name }),
          h("small", { text: product.min_stock > 0 ? `Mínimo ${product.min_stock}` : "Sin mínimo" })
        ),
        h("td", { text: product.category_name || "Sin categoría" }),
        h(
          "td",
          {},
          h("span", {
            class: `badge ${product.tax_assumed ? "is-low" : "is-neutral"}`,
            text: product.tax_assumed ? "Por revisar" : TAX_LABELS[product.tax_code] || product.tax_code,
          })
        ),
        h("td", { class: "num", text: money(product.price_cents) }),
        h("td", { class: "num", text: money(product.cost_cents) }),
        h(
          "td",
          { class: "num", "data-field": "stock" },
          h("strong", { text: String(product.stock) }),
          h("span", { class: "muted", text: product.stock <= product.min_stock ? " ↓" : "" })
        ),
        h(
          "td",
          { "data-field": "status" },
          h("span", { class: `badge ${status.cls}`, text: status.label })
        ),
        h(
          "td",
          { class: "actions-col" },
          h(
            "span",
            { class: "row-actions" },
            h(
              "button",
              { type: "button", class: "link-button", onclick: () => openEditProduct(product.id) },
              "Editar"
            ),
            product.active
              ? h(
                  "button",
                  { type: "button", class: "link-button", onclick: () => openStockDialog(product.id) },
                  "Ajustar"
                )
              : null
          )
        )
      )
    );
  }
  $("#inventory-empty").hidden = products.length > 0;
  const tableScroll = body.closest(".table-scroll");
  if (tableScroll) tableScroll.hidden = products.length === 0;
  const units = products.reduce((sum, product) => sum + product.stock, 0);
  const lowCount = products.filter((product) => product.active && product.low_stock).length;
  let summary = `${products.length} producto(s) · ${units} pieza(s) en existencia`;
  if (products.length > shown.length) summary += ` · mostrando ${shown.length}`;
  if (lowCount) summary += ` · ${lowCount} con stock bajo`;
  $("#inventory-summary").textContent = summary;
}

function resetProductFormErrors() {
  setFormError("product-form-error", "");
}

function openNewProduct() {
  resetProductFormErrors();
  $("#product-modal-title").textContent = "Nuevo producto";
  $("#product-id").value = "";
  $("#product-sku").value = "";
  $("#product-name").value = "";
  $("#product-price").value = "";
  $("#product-cost").value = "0";
  $("#product-tax-code").value = "01";
  $("#product-tax-review-note").hidden = true;
  $("#product-stock").value = "0";
  $("#product-min-stock").value = String(state.settings.low_stock_default);
  $("#product-active").checked = true;
  $("#product-stock-field").hidden = false;
  $("#product-active-field").hidden = true;
  $("#product-stock-note").hidden = true;
  $("#product-submit").textContent = "Agregar producto";
  fillProductCategorySelect(null);
  openDialog("product-dialog");
  window.setTimeout(() => $("#product-sku").focus(), 40);
}

function openEditProduct(productId) {
  const product = state.products.find((item) => item.id === productId);
  if (!product) return;
  resetProductFormErrors();
  $("#product-modal-title").textContent = "Editar producto";
  $("#product-id").value = String(product.id);
  $("#product-sku").value = product.sku;
  $("#product-name").value = product.name;
  $("#product-price").value = (product.price_cents / 100).toFixed(2);
  $("#product-cost").value = (product.cost_cents / 100).toFixed(2);
  $("#product-tax-code").value = product.tax_code || "01";
  $("#product-tax-review-note").hidden = !product.tax_assumed;
  $("#product-stock").value = String(product.stock);
  $("#product-min-stock").value = String(product.min_stock);
  $("#product-active").checked = product.active;
  $("#product-stock-field").hidden = true;
  $("#product-active-field").hidden = false;
  $("#product-stock-note").hidden = false;
  $("#product-submit").textContent = "Guardar cambios";
  fillProductCategorySelect(product.category_id);
  openDialog("product-dialog");
  window.setTimeout(() => $("#product-name").focus(), 40);
}

async function submitProductForm(event) {
  event.preventDefault();
  resetProductFormErrors();
  const id = $("#product-id").value;
  const editing = Boolean(id);
  try {
    const sku = $("#product-sku").value.trim();
    const name = $("#product-name").value.trim();
    if (!sku) throw new Error("El código/SKU es obligatorio.");
    if (!name) throw new Error("El nombre del producto es obligatorio.");
    const price = parseAmount($("#product-price").value);
    if (price === null) throw new Error("Escribe el precio de venta.");
    const cost = parseAmount($("#product-cost").value) ?? 0;
    const minimum = parseIntegerInput($("#product-min-stock").value || "0");
    if (minimum < 0) throw new Error("El stock mínimo no puede ser negativo.");
    const categoryValue = $("#product-category").value;
    const payload = {
      sku,
      name,
      category_id: categoryValue ? Number(categoryValue) : null,
      price_cents: price,
      cost_cents: cost,
      min_stock: minimum,
      tax_code: $("#product-tax-code").value,
    };
    if (editing) {
      payload.active = $("#product-active").checked;
    } else {
      const initial = parseIntegerInput($("#product-stock").value || "0");
      if (initial < 0) throw new Error("La existencia inicial no puede ser negativa.");
      payload.stock = initial;
    }
    const button = $("#product-submit");
    button.disabled = true;
    try {
      if (editing) {
        await api(`/api/products/${id}`, { method: "PUT", body: payload });
        toast("Producto actualizado.");
      } else {
        await api("/api/products", { method: "POST", body: payload });
        toast("Producto agregado al inventario.");
      }
    } finally {
      button.disabled = false;
    }
    closeDialog("product-dialog");
    await Promise.all([loadProducts(), refreshCategories()]);
  } catch (error) {
    setFormError("product-form-error", error.message);
  }
}

async function createCategoryFromModal() {
  const name = window.prompt("Nombre de la nueva categoría:");
  if (name === null) return;
  const clean = name.trim();
  if (!clean) return;
  try {
    const category = await api("/api/categories", { method: "POST", body: { name: clean } });
    await refreshCategories();
    fillProductCategorySelect(category.id);
    toast("Categoría creada.");
  } catch (error) {
    setFormError("product-form-error", error.message);
  }
}

function openStockDialog(productId) {
  const product = state.products.find((item) => item.id === productId);
  if (!product) return;
  setFormError("stock-form-error", "");
  $("#stock-product-id").value = String(product.id);
  $("#stock-product-name").textContent = product.name;
  $("#stock-product-sku").textContent = `${product.sku} · ${product.category_name || "Sin categoría"}`;
  $("#stock-current").textContent = String(product.stock);
  $("#stock-target").value = String(product.stock);
  $("#stock-target").min = "0";
  $("#stock-reason").value = "adjustment";
  $("#stock-note").value = "";
  openDialog("stock-dialog");
  window.setTimeout(() => {
    $("#stock-target").focus();
    $("#stock-target").select();
  }, 40);
}

async function submitStockForm(event) {
  event.preventDefault();
  setFormError("stock-form-error", "");
  const productId = Number($("#stock-product-id").value);
  const product = state.products.find((item) => item.id === productId);
  if (!product) return;
  try {
    const target = parseIntegerInput($("#stock-target").value);
    if (target < 0) throw new Error("La nueva existencia no puede ser negativa.");
    const button = $("#stock-submit");
    button.disabled = true;
    let updated;
    try {
      updated = await api(`/api/products/${productId}/stock`, {
        method: "POST",
        body: {
          target_stock: target,
          reason: $("#stock-reason").value,
          note: $("#stock-note").value.trim(),
        },
      });
    } finally {
      button.disabled = false;
    }
    closeDialog("stock-dialog");
    await loadProducts();
    toast(`Existencia actualizada a ${updated.stock} pieza(s).`);
  } catch (error) {
    setFormError("stock-form-error", error.message);
  }
}

function openImportDialog() {
  setFormError("import-errors", "");
  const success = $("#import-success");
  success.hidden = true;
  success.textContent = "";
  $("#import-form").reset();
  $("#import-file-name").textContent = "Hasta 20,000 filas y 5 MB";
  const submit = $("#import-submit");
  submit.hidden = false;
  submit.disabled = false;
  submit.textContent = "Importar archivo";
  openDialog("import-dialog");
}

function renderImportErrors(title, details) {
  const list = h("ul");
  for (const detail of details.slice(0, 50)) {
    const line = detail && detail.line ? `Línea ${detail.line}: ` : "";
    list.appendChild(h("li", { text: `${line}${detail.message || String(detail)}` }));
  }
  setFormError("import-errors", [h("strong", { text: title }), list]);
}

async function submitImportForm(event) {
  event.preventDefault();
  setFormError("import-errors", "");
  const success = $("#import-success");
  success.hidden = true;
  const file = $("#import-file").files[0];
  if (!file) {
    setFormError("import-errors", "Selecciona un archivo CSV.");
    return;
  }
  if (file.size > 5 * 1024 * 1024) {
    setFormError("import-errors", "El archivo excede el máximo de 5 MB.");
    return;
  }
  const submit = $("#import-submit");
  submit.disabled = true;
  submit.textContent = "Importando…";
  try {
    const csv = await file.text();
    const result = await api("/api/products/import", { method: "POST", body: { csv } });
    success.textContent = `Listo: ${result.inserted} nuevo(s), ${result.updated} actualizado(s), ${result.unchanged} sin cambios. Total ${result.total} fila(s).`;
    success.hidden = false;
    submit.hidden = true;
    toast("Inventario importado correctamente.");
    await Promise.all([loadProducts(), refreshCategories()]);
  } catch (error) {
    if (Array.isArray(error.details)) renderImportErrors(error.message, error.details);
    else setFormError("import-errors", error.message);
    submit.disabled = false;
    submit.textContent = "Importar archivo";
  }
}

function exportProductsCsv() {
  const anchor = h("a", { href: "/api/products/export.csv", download: "productos-punto-libre.csv" });
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  toast("Descargando inventario en CSV…");
}

// --------------------------------------------------------------- sale dialog
async function viewSale(saleId) {
  try {
    const sale = await api(`/api/sales/${saleId}`);
    openSaleDialog(sale, false);
  } catch (error) {
    toast(error.message, "error");
  }
}

function openSaleDialog(sale, fromCheckout) {
  state.currentSale = sale;
  state.saleFromCheckout = Boolean(fromCheckout);
  $("#sale-success-banner").hidden = !fromCheckout;
  setFormError("sale-error", "");
  $("#void-reason").value = "";
  renderSaleDialog();
  openDialog("sale-dialog");
}

function renderSaleDialog() {
  const sale = state.currentSale;
  if (!sale) return;
  const fromCheckout = state.saleFromCheckout && sale.status === "completed";
  $("#sale-modal-eyebrow").textContent =
    sale.status === "voided" ? "Venta cancelada" : fromCheckout ? "Venta completada" : "Detalle de venta";
  $("#sale-modal-title").textContent = sale.folio;
  const container = $("#sale-detail-body");
  container.replaceChildren(buildReceipt(sale));
  $("#void-box").hidden = sale.status === "voided";
  // DGI drafting belongs to the operator's separate billing program; keep the
  // legacy endpoint dormant and out of the sales workflow.
  $("#fiscal-draft-button").hidden = true;
  $("#print-sale-button").textContent = "Imprimir ticket";
}

function paymentDescription(sale) {
  const payments = Array.isArray(sale.payments) ? sale.payments : [];
  if (sale.payment_method === "mixed" && payments.length) {
    return payments
      .map(
        (payment) =>
          `${PAYMENT_LABELS[payment.method] || payment.method} ${money(payment.amount_cents)}${payment.reference ? ` · Ref. ${payment.reference}` : ""}`
      )
      .join(" + ");
  }
  const label = PAYMENT_LABELS[sale.payment_method] || sale.payment_method;
  return `${label}${sale.payment_reference ? ` · Ref. ${sale.payment_reference}` : ""}`;
}

function buildReceipt(sale) {
  const settings = state.settings;
  const top = h(
    "div",
    { class: "receipt-top" },
    h("h3", { text: settings.store_name }),
    settings.store_address ? h("p", { text: settings.store_address }) : null,
    settings.store_phone ? h("p", { text: `Tel. ${settings.store_phone}` }) : null,
    settings.store_tax_id
      ? h("p", { text: `RUC: ${settings.store_tax_id}${settings.ruc_dv ? `-${settings.ruc_dv}` : ""}` })
      : null
  );
  const meta = h(
    "div",
    { class: "receipt-meta" },
    h("span", { text: formatDateTime(sale.created_at) }),
    sale.customer_name ? h("span", { text: `Cliente: ${sale.customer_name}` }) : null,
    h("span", { text: `Pago: ${paymentDescription(sale)}` })
  );
  const table = h("table", { class: "receipt-items" });
  table.appendChild(
    h("thead", {}, h("tr", {}, h("th", {}, "Producto"), h("th", { class: "num" }, "Cant."), h("th", { class: "num" }, "Importe")))
  );
  const tbody = h("tbody");
  for (const item of sale.items) {
    tbody.appendChild(
      h(
        "tr",
        {},
        h(
          "td",
          {},
          h("span", { class: "item-name", text: item.name }),
          h("span", { class: "item-meta", text: `${item.sku} · ${money(item.unit_price_cents)} c/u` })
        ),
        h("td", { class: "num", text: String(item.quantity) }),
        h("td", { class: "num", text: money(item.line_total_cents) })
      )
    );
  }
  table.appendChild(tbody);

  const totals = h("div", { class: "receipt-totals" });
  totals.appendChild(
    h("div", { class: "receipt-total-row" }, h("span", {}, "Subtotal"), h("span", { text: money(sale.subtotal_cents) }))
  );
  if (sale.discount_cents) {
    totals.appendChild(
      h("div", { class: "receipt-total-row" }, h("span", {}, "Descuento"), h("span", { text: `− ${money(sale.discount_cents)}` }))
    );
  }
  totals.appendChild(
    h("div", { class: "receipt-total-row is-grand" }, h("span", {}, "Total"), h("span", { text: money(sale.total_cents) }))
  );
  if (sale.payment_method === "cash" || sale.change_cents > 0) {
    totals.appendChild(
      h("div", { class: "receipt-total-row" }, h("span", {}, "Recibido"), h("span", { text: money(sale.paid_cents) }))
    );
    totals.appendChild(
      h("div", { class: "receipt-total-row" }, h("span", {}, "Cambio"), h("span", { text: money(sale.change_cents) }))
    );
  }
  const receipt = h(
    "div",
    { class: `receipt${sale.status === "voided" ? " is-voided" : ""}` },
    top,
    meta,
    table,
    totals,
    settings.receipt_footer ? h("p", { class: "receipt-note", text: settings.receipt_footer }) : null
  );
  if (sale.status === "voided") {
    receipt.appendChild(
      h(
        "div",
        { class: "void-notice" },
        `Venta cancelada el ${formatDateTime(sale.voided_at)}. Motivo: ${sale.void_reason || "sin especificar"}.`
      )
    );
  }
  return receipt;
}

async function voidCurrentSale() {
  const sale = state.currentSale;
  if (!sale) return;
  const reason = $("#void-reason").value.trim();
  if (reason.length < 3) {
    setFormError("sale-error", "Explica el motivo de cancelación (mínimo 3 caracteres).");
    return;
  }
  setFormError("sale-error", "");
  const button = $("#void-button");
  button.disabled = true;
  button.textContent = "Cancelando…";
  try {
    const updated = await api(`/api/sales/${sale.id}/void`, {
      method: "POST",
      body: { reason },
    });
    state.currentSale = updated;
    state.saleFromCheckout = false;
    $("#sale-success-banner").hidden = true;
    renderSaleDialog();
    await loadProducts();
    await refreshShiftStatus();
    if (state.activeView === "history") await loadHistory();
    if (state.activeView === "reports") await loadReport();
    toast(`Venta ${updated.folio} cancelada; existencias restauradas.`);
  } catch (error) {
    setFormError("sale-error", error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Cancelar venta";
  }
}

function buildPrintableReceipt(sale) {
  const root = h("div", {});
  const center = (tag, text, attrs = {}) => h(tag, { ...attrs, class: "print-center", text });
  root.appendChild(center("h1", state.settings.store_name));
  if (state.settings.store_address) root.appendChild(center("p", state.settings.store_address));
  if (state.settings.store_phone) root.appendChild(center("p", `Tel. ${state.settings.store_phone}`));
  if (state.settings.store_tax_id) {
    root.appendChild(
      center(
        "p",
        `RUC: ${state.settings.store_tax_id}${state.settings.ruc_dv ? `-${state.settings.ruc_dv}` : ""}`
      )
    );
  }
  root.appendChild(h("hr"));
  root.appendChild(h("p", { text: `Folio: ${sale.folio}` }));
  root.appendChild(h("p", { text: `Fecha: ${formatDateTime(sale.created_at)}` }));
  if (sale.customer_name) root.appendChild(h("p", { text: `Cliente: ${sale.customer_name}` }));
  root.appendChild(h("p", { text: `Pago: ${paymentDescription(sale)}` }));
  root.appendChild(h("hr"));
  const table = h("table");
  table.appendChild(
    h("thead", {}, h("tr", {}, h("th", {}, "Descripción"), h("th", { class: "print-num" }, "Importe")))
  );
  const tbody = h("tbody");
  for (const item of sale.items) {
    tbody.appendChild(
      h(
        "tr",
        {},
        h(
          "td",
          {},
          h("span", { class: "print-item-name", text: item.name }),
          `${item.quantity} x ${money(item.unit_price_cents)}`
        ),
        h("td", { class: "print-num", text: money(item.line_total_cents) })
      )
    );
  }
  table.appendChild(tbody);
  root.appendChild(table);
  root.appendChild(h("hr"));
  const totalRow = (label, value, cls = "") =>
    h("p", { class: `print-row ${cls}` }, h("span", { text: label }), h("span", { text: value }));
  root.appendChild(totalRow("Subtotal", money(sale.subtotal_cents)));
  if (sale.discount_cents) root.appendChild(totalRow("Descuento", `-${money(sale.discount_cents)}`));
  root.appendChild(totalRow("TOTAL", money(sale.total_cents), "print-total"));
  if (sale.payment_method === "cash" || sale.change_cents > 0) {
    root.appendChild(totalRow("Recibido", money(sale.paid_cents)));
    root.appendChild(totalRow("Cambio", money(sale.change_cents)));
  }
  if (sale.status === "voided") {
    root.appendChild(h("hr"));
    root.appendChild(center("p", "*** VENTA CANCELADA ***"));
    root.appendChild(h("p", { text: `Motivo: ${sale.void_reason || "sin especificar"}` }));
  }
  root.appendChild(h("hr"));
  if (state.settings.receipt_footer) root.appendChild(center("p", state.settings.receipt_footer));
  return root;
}

function printCurrentSale() {
  if (!state.currentSale) return;
  const root = $("#receipt-print");
  root.replaceChildren(buildPrintableReceipt(state.currentSale));
  window.print();
}

// ------------------------------------------------------------- fiscal (DGI)
async function openFiscalDraft() {
  const sale = state.currentSale;
  if (!sale) return;
  const button = $("#fiscal-draft-button");
  button.disabled = true;
  button.textContent = "Preparando…";
  try {
    const draft = await api(`/api/sales/${sale.id}/fiscal-draft`);
    state.currentFiscalDraft = draft;
    const status = $("#fiscal-draft-status");
    status.replaceChildren();
    const ready = draft.adapter && draft.adapter.ready;
    status.appendChild(
      h("span", {
        class: `fiscal-summary-badge${ready ? " is-ready" : ""}`,
        text: ready
          ? "Datos mínimos completos para el adaptador PAC"
          : `Faltan ${draft.adapter ? draft.adapter.missing.length : "varios"} requisito(s) de configuración`,
      })
    );
    $("#fiscal-draft-output").textContent = JSON.stringify(draft, null, 2);
    $("#fiscal-dialog-title").textContent = `Borrador PAC · ${draft.sale.folio}`;
    openDialog("fiscal-dialog");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "Ver borrador DGI";
  }
}

function downloadFiscalDraft() {
  if (!state.currentFiscalDraft) return;
  const draft = state.currentFiscalDraft;
  const blob = new Blob([JSON.stringify(draft, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = h("a", {
    href: url,
    download: `borrador-pac-${draft.sale.folio}.json`,
  });
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
  toast("Borrador JSON descargado. No es una factura electrónica.");
}

function renderFiscalReadiness(readiness) {
  const container = $("#fiscal-readiness");
  container.replaceChildren();
  container.appendChild(
    h("span", {
      class: `fiscal-summary-badge${readiness.ready ? " is-ready" : ""}`,
      text: readiness.ready ? "Datos mínimos completos" : `Faltan ${readiness.missing.length} requisito(s)`,
    })
  );
  for (const check of readiness.checks) {
    container.appendChild(
      h(
        "div",
        { class: `fiscal-check ${check.ok ? "is-ok" : "is-missing"}` },
        h("span", { class: "check-dot", "aria-hidden": "true", text: check.ok ? "✓" : "!" }),
        h(
          "div",
          {},
          h("strong", { text: check.label }),
          h("small", { text: check.ok ? check.detail : `Pendiente: ${check.detail}` })
        )
      )
    );
  }
}

async function refreshFiscalReadiness() {
  const container = $("#fiscal-readiness");
  container.replaceChildren(h("p", { class: "muted small", text: "Revisando configuración fiscal…" }));
  try {
    renderFiscalReadiness(await api("/api/fiscal/readiness"));
  } catch (error) {
    container.replaceChildren(h("p", { class: "form-error", text: error.message }));
  }
}

// ------------------------------------------------------------- cash shifts
const CASH_MOVEMENT_LABELS = {
  sale_cash: "Venta en efectivo",
  sale_void_cash: "Cancelación de venta",
  credit_payment_cash: "Abono en efectivo",
  cash_in: "Ingreso manual",
  cash_out: "Egreso manual",
};

function renderShiftPill() {
  const pill = $("#shift-pill");
  if (!pill) return;
  const open = Boolean(state.shift);
  pill.textContent = open ? `Caja abierta · Turno #${state.shift.id}` : "Caja cerrada";
  pill.classList.toggle("is-shift-open", open);
}

async function refreshShiftStatus() {
  try {
    const data = await api("/api/shifts/current");
    state.shift = data.shift;
    renderShiftPill();
  } catch (error) {
    // The POS can still operate without a shift; report only if the user is
    // already inspecting the shift view.
    if (state.activeView === "shifts") toast(error.message, "error");
  }
}

async function loadShifts() {
  try {
    const [current, history] = await Promise.all([
      api("/api/shifts/current"),
      api("/api/shifts?limit=50"),
    ]);
    state.shift = current.shift;
    state.shiftHistory = history.shifts;
    renderShiftPill();
    renderShifts();
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderShifts() {
  const shift = state.shift;
  $("#shift-open-card").hidden = Boolean(shift);
  $("#shift-active-card").hidden = !shift;
  if (shift) {
    $("#shift-active-title").textContent = `Turno #${shift.id} · ${shift.register_name}`;
    const summary = shift.cash_summary;
    $("#shift-metric-opening").textContent = money(summary.opening_cash_cents);
    $("#shift-metric-sales").textContent = money(summary.sale_cash_cents);
    $("#shift-metric-tickets").textContent = `${summary.tickets_with_cash} ticket(s) con efectivo`;
    $("#shift-metric-credit").textContent = money(summary.credit_payment_cash_cents);
    $("#shift-metric-inout").textContent = money(summary.cash_in_cents + summary.cash_out_cents);
    $("#shift-metric-inout-detail").textContent =
      `Ingresos ${money(summary.cash_in_cents)} · Egresos ${money(Math.abs(summary.cash_out_cents))}`;
    $("#shift-metric-expected").textContent = money(shift.expected_cash_cents);
    const body = $("#shift-movement-body");
    body.replaceChildren();
    for (const movement of shift.cash_movements) {
      const sign = movement.amount_cents >= 0 ? "+" : "−";
      body.appendChild(
        h(
          "tr",
          {},
          h("td", { text: formatDateTime(movement.created_at) }),
          h("td", { text: CASH_MOVEMENT_LABELS[movement.kind] || movement.kind }),
          h("td", { text: movement.note || "—" }),
          h("td", { class: "num", text: `${sign} ${money(Math.abs(movement.amount_cents))}` })
        )
      );
    }
    $("#shift-movement-empty").hidden = shift.cash_movements.length > 0;
    const movementScroll = body.closest(".table-scroll");
    if (movementScroll) movementScroll.hidden = shift.cash_movements.length === 0;
  }

  const historyBody = $("#shift-history-body");
  historyBody.replaceChildren();
  for (const row of state.shiftHistory) {
    const isOpen = row.status === "open";
    let difference = "—";
    if (!isOpen && row.difference_cents !== null && row.difference_cents !== undefined) {
      if (row.difference_cents === 0) difference = "Cuadra";
      else difference = `${row.difference_cents > 0 ? "+" : "−"} ${money(Math.abs(row.difference_cents))}`;
    }
    historyBody.appendChild(
      h(
        "tr",
        {},
        h("td", { class: "sku-cell", text: `#${row.id}` }),
        h("td", { text: formatDateTime(row.opened_at) }),
        h("td", { text: row.closed_at ? formatDateTime(row.closed_at) : "—" }),
        h("td", { class: "num", text: money(row.opening_cash_cents) }),
        h("td", { class: "num", text: money(row.expected_cash_cents) }),
        h("td", { class: "num", text: row.counted_cash_cents === null || row.counted_cash_cents === undefined ? "—" : money(row.counted_cash_cents) }),
        h("td", { class: "num", text: difference }),
        h("td", {}, h("span", { class: `badge ${isOpen ? "" : "is-neutral"}`, text: isOpen ? "Abierto" : "Cerrado" }))
      )
    );
  }
  $("#shift-history-empty").hidden = state.shiftHistory.length > 0;
  const historyScroll = historyBody.closest(".table-scroll");
  if (historyScroll) historyScroll.hidden = state.shiftHistory.length === 0;
}

async function submitShiftOpen(event) {
  event.preventDefault();
  let opening;
  try {
    opening = parseAmount($("#shift-opening-cash").value || "0");
    if (opening === null || opening < 0) throw new Error("El fondo inicial no puede ser negativo.");
  } catch (error) {
    setFormError("shift-open-error", error.message);
    return;
  }
  const button = $("#shift-open-submit");
  button.disabled = true;
  setFormError("shift-open-error", "");
  try {
    await api("/api/shifts/open", {
      method: "POST",
      body: {
        register_name: $("#shift-register-name").value.trim() || "Caja 1",
        opening_cash_cents: opening,
        opening_note: $("#shift-opening-note").value.trim(),
      },
    });
    $("#shift-opening-cash").value = "0";
    $("#shift-opening-note").value = "";
    await loadShifts();
    toast("Turno de caja abierto.");
  } catch (error) {
    setFormError("shift-open-error", error.message);
  } finally {
    button.disabled = false;
  }
}

function openCashMovementDialog(kind) {
  if (!state.shift) {
    toast("Abre un turno de caja primero.", "error");
    return;
  }
  const isIncome = kind === "cash_in";
  $("#cash-movement-kind").value = kind;
  $("#cash-movement-title").textContent = isIncome ? "Registrar ingreso de efectivo" : "Registrar egreso de efectivo";
  $("#cash-movement-submit").textContent = isIncome ? "Registrar ingreso" : "Registrar egreso";
  $("#cash-movement-amount").value = "";
  $("#cash-movement-note").value = "";
  setFormError("cash-movement-error", "");
  openDialog("cash-movement-dialog");
  window.setTimeout(() => $("#cash-movement-amount").focus(), 50);
}

async function submitCashMovement(event) {
  event.preventDefault();
  let amount;
  try {
    amount = parseAmount($("#cash-movement-amount").value);
    if (!amount || amount <= 0) throw new Error("El importe debe ser mayor que cero.");
  } catch (error) {
    setFormError("cash-movement-error", error.message);
    return;
  }
  const note = $("#cash-movement-note").value.trim();
  if (note.length < 3) {
    setFormError("cash-movement-error", "Explica el motivo del movimiento (mínimo 3 caracteres).");
    return;
  }
  const button = $("#cash-movement-submit");
  button.disabled = true;
  setFormError("cash-movement-error", "");
  try {
    await api("/api/cash-movements", {
      method: "POST",
      body: { kind: $("#cash-movement-kind").value, amount_cents: amount, note },
    });
    closeDialog("cash-movement-dialog");
    await loadShifts();
    toast("Movimiento de caja registrado.");
  } catch (error) {
    setFormError("cash-movement-error", error.message);
  } finally {
    button.disabled = false;
  }
}

function openShiftCloseDialog() {
  if (!state.shift) {
    toast("No hay un turno abierto.", "error");
    return;
  }
  $("#shift-close-expected").textContent = money(state.shift.expected_cash_cents);
  $("#shift-close-counted").value = "";
  $("#shift-close-note").value = "";
  setFormError("shift-close-error", "");
  openDialog("shift-close-dialog");
  window.setTimeout(() => $("#shift-close-counted").focus(), 50);
}

async function submitShiftCloseForm(event) {
  event.preventDefault();
  let counted;
  try {
    counted = parseAmount($("#shift-close-counted").value);
    if (counted === null || counted < 0) throw new Error("El efectivo contado no puede ser negativo.");
  } catch (error) {
    setFormError("shift-close-error", error.message);
    return;
  }
  const button = $("#shift-close-submit");
  button.disabled = true;
  setFormError("shift-close-error", "");
  try {
    const closed = await api("/api/shifts/close", {
      method: "POST",
      body: {
        counted_cash_cents: counted,
        closing_note: $("#shift-close-note").value.trim(),
      },
    });
    closeDialog("shift-close-dialog");
    await loadShifts();
    const difference = closed.difference_cents;
    toast(
      difference === 0
        ? "Turno cerrado. La caja cuadra."
        : `Turno cerrado. Diferencia: ${money(difference)}.`
    );
  } catch (error) {
    setFormError("shift-close-error", error.message);
  } finally {
    button.disabled = false;
  }
}

// --------------------------------------------------------------- customers
const CUSTOMER_MOVEMENT_LABELS = {
  charge: "Cargo por venta",
  payment: "Abono recibido",
  charge_reversal: "Reverso por cancelación",
  adjustment: "Ajuste de cuenta",
};

async function loadCustomers() {
  const params = new URLSearchParams();
  if (state.customerQuery) params.set("q", state.customerQuery);
  if (state.customerIncludeInactive) params.set("include_inactive", "1");
  try {
    const data = await api(`/api/customers?${params.toString()}`);
    state.customers = data.customers;
    renderPosCustomerSelect();
    renderCustomers();
    renderPaymentSelection();
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderCustomers() {
  const body = $("#customer-body");
  if (!body) return;
  body.replaceChildren();
  const customers = state.customers;
  for (const customer of customers) {
    const inactive = !customer.active;
    const actions = h("td", { class: "actions-col" });
    actions.appendChild(
      h(
        "button",
        { type: "button", class: "link-button", onclick: () => openCustomerAccount(customer.id) },
        "Estado"
      )
    );
    if (customer.balance_cents > 0) {
      actions.appendChild(
        h(
          "button",
          { type: "button", class: "link-button", onclick: () => openCreditPaymentDialog(customer.id) },
          "Abonar"
        )
      );
    }
    actions.appendChild(
      h(
        "button",
        { type: "button", class: "link-button", onclick: () => openCustomerDialog(customer) },
        "Editar"
      )
    );
    body.appendChild(
      h(
        "tr",
        {},
        h("td", { class: "sku-cell", text: customer.code }),
        h(
          "td",
          {},
          h("strong", { text: customer.name }),
          customer.notes ? h("span", { class: "item-meta", text: customer.notes }) : null
        ),
        h("td", { text: customer.phone || "—" }),
        h("td", { class: "num", text: money(customer.credit_limit_cents) }),
        h(
          "td",
          { class: "num" },
          h("strong", { text: money(customer.balance_cents) })
        ),
        h("td", { class: "num", text: money(customer.available_credit_cents) }),
        h(
          "td",
          {},
          h("span", {
            class: `badge ${inactive ? "is-neutral" : customer.balance_cents > customer.credit_limit_cents ? "is-out" : ""}`,
            text: inactive
              ? "Inactivo"
              : customer.balance_cents > customer.credit_limit_cents
                ? "Sobre límite"
                : "Activo",
          })
        ),
        actions
      )
    );
  }
  $("#customer-empty").hidden = customers.length > 0;
  const tableScroll = body.closest(".table-scroll");
  if (tableScroll) tableScroll.hidden = customers.length === 0;
  const active = customers.filter((customer) => customer.active);
  const receivable = customers.reduce((sum, customer) => sum + Math.max(customer.balance_cents, 0), 0);
  const available = active.reduce((sum, customer) => sum + customer.available_credit_cents, 0);
  $("#customer-count").textContent = String(active.length);
  $("#customer-receivable").textContent = money(receivable);
  $("#customer-available").textContent = money(available);
  $("#customer-summary").textContent = `${customers.length} cliente(s) en pantalla`;
}

function openCustomerDialog(customer = null) {
  const editing = Boolean(customer);
  $("#customer-modal-title").textContent = editing ? "Editar cliente" : "Nuevo cliente";
  $("#customer-id").value = editing ? String(customer.id) : "";
  $("#customer-code").value = editing ? customer.code : "";
  $("#customer-name").value = editing ? customer.name : "";
  $("#customer-phone").value = editing ? customer.phone : "";
  $("#customer-address").value = editing ? customer.address : "";
  $("#customer-limit").value = editing ? (customer.credit_limit_cents / 100).toFixed(2) : "0";
  $("#customer-notes").value = editing ? customer.notes : "";
  $("#customer-active").checked = editing ? customer.active : true;
  $("#customer-active-field").hidden = !editing;
  $("#customer-code").placeholder = editing ? "" : "Automático si lo dejas vacío";
  setFormError("customer-form-error", "");
  openDialog("customer-dialog");
  window.setTimeout(() => $("#customer-name").focus(), 50);
}

async function submitCustomerForm(event) {
  event.preventDefault();
  const id = $("#customer-id").value;
  const name = $("#customer-name").value.trim();
  if (!name) {
    setFormError("customer-form-error", "El nombre del cliente es obligatorio.");
    return;
  }
  let limit;
  try {
    limit = parseAmount($("#customer-limit").value || "0");
    if (limit === null || limit < 0) throw new Error("El límite de crédito no puede ser negativo.");
  } catch (error) {
    setFormError("customer-form-error", error.message);
    return;
  }
  const payload = {
    name,
    phone: $("#customer-phone").value.trim(),
    address: $("#customer-address").value.trim(),
    credit_limit_cents: limit,
    notes: $("#customer-notes").value.trim(),
  };
  const code = $("#customer-code").value.trim();
  if (id || code) payload.code = code;
  if (id) payload.active = $("#customer-active").checked;
  const button = $("#customer-submit");
  button.disabled = true;
  setFormError("customer-form-error", "");
  try {
    await api(id ? `/api/customers/${id}` : "/api/customers", {
      method: id ? "PUT" : "POST",
      body: payload,
    });
    closeDialog("customer-dialog");
    await loadCustomers();
    toast(id ? "Cliente actualizado." : "Cliente creado.");
  } catch (error) {
    setFormError("customer-form-error", error.message);
  } finally {
    button.disabled = false;
  }
}

function syncCreditPaymentReference() {
  const method = $("#credit-payment-method").value;
  const needsReference = !["cash"].includes(method);
  $("#credit-payment-reference-field").hidden = !needsReference;
  $("#credit-payment-reference").required = needsReference;
}

function openCreditPaymentDialog(customerId) {
  const customer = state.customers.find((item) => item.id === customerId);
  if (!customer) {
    toast("El cliente ya no está disponible.", "error");
    return;
  }
  if (customer.balance_cents <= 0) {
    toast(`${customer.name} no tiene saldo pendiente.`);
    return;
  }
  $("#credit-payment-customer-id").value = String(customer.id);
  $("#credit-payment-customer-name").textContent = `${customer.code} · ${customer.name}`;
  $("#credit-payment-balance").textContent = money(customer.balance_cents);
  $("#credit-payment-amount").value = "";
  $("#credit-payment-amount").max = (customer.balance_cents / 100).toFixed(2);
  $("#credit-payment-method").value = "cash";
  $("#credit-payment-reference").value = "";
  $("#credit-payment-note").value = "";
  syncCreditPaymentReference();
  setFormError("credit-payment-error", "");
  openDialog("credit-payment-dialog");
  window.setTimeout(() => $("#credit-payment-amount").focus(), 50);
}

async function submitCreditPaymentForm(event) {
  event.preventDefault();
  const customerId = Number($("#credit-payment-customer-id").value);
  let amount;
  try {
    amount = parseAmount($("#credit-payment-amount").value);
    if (!amount || amount <= 0) throw new Error("El abono debe ser mayor que cero.");
  } catch (error) {
    setFormError("credit-payment-error", error.message);
    return;
  }
  const method = $("#credit-payment-method").value;
  const reference = $("#credit-payment-reference").value.trim();
  if (method !== "cash" && !reference) {
    setFormError(
      "credit-payment-error",
      `Registra la referencia de confirmación de ${PAYMENT_LABELS[method] || method}.`
    );
    return;
  }
  const button = $("#credit-payment-submit");
  button.disabled = true;
  setFormError("credit-payment-error", "");
  try {
    await api(`/api/customers/${customerId}/payments`, {
      method: "POST",
      body: {
        amount_cents: amount,
        method,
        reference: method === "cash" ? undefined : reference,
        note: $("#credit-payment-note").value.trim(),
      },
    });
    closeDialog("credit-payment-dialog");
    await loadCustomers();
    await refreshShiftStatus();
    if ($("#customer-account-dialog").open) await refreshCustomerAccount(customerId);
    toast("Abono registrado y saldo actualizado.");
  } catch (error) {
    setFormError("credit-payment-error", error.message);
    if (["duplicate_payment_reference", "customer_not_found"].includes(error.code)) {
      await loadCustomers();
    }
  } finally {
    button.disabled = false;
  }
}

function renderCustomerAccount() {
  const account = state.currentCustomerAccount;
  if (!account) return;
  const customer = account.customer;
  $("#customer-account-title").textContent = `Estado de cuenta · ${customer.name}`;
  const summary = h(
    "div",
    { class: "metric-grid customer-metrics" },
    h(
      "article",
      { class: "metric-card" },
      h("span", { class: "metric-label", text: "Saldo pendiente" }),
      h("strong", { text: money(customer.balance_cents) }),
      h("span", { class: "metric-note", text: `${customer.code} · ${customer.phone || "sin teléfono"}` })
    ),
    h(
      "article",
      { class: "metric-card" },
      h("span", { class: "metric-label", text: "Límite de crédito" }),
      h("strong", { text: money(customer.credit_limit_cents) }),
      h("span", { class: "metric-note", text: customer.address || "Sin dirección registrada" })
    ),
    h(
      "article",
      { class: "metric-card" },
      h("span", { class: "metric-label", text: "Crédito disponible" }),
      h("strong", { text: money(customer.available_credit_cents) }),
      h("span", { class: "metric-note", text: customer.active ? "Cliente activo" : "Cliente inactivo" })
    )
  );
  const table = h("table", {});
  table.appendChild(
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        h("th", {}, "Fecha"),
        h("th", {}, "Movimiento"),
        h("th", {}, "Nota"),
        h("th", { class: "num" }, "Importe"),
        h("th", { class: "num" }, "Saldo después")
      )
    )
  );
  const tbody = h("tbody");
  for (const movement of account.movements) {
    const signed = movement.amount_cents >= 0 ? `+ ${money(movement.amount_cents)}` : `− ${money(Math.abs(movement.amount_cents))}`;
    tbody.appendChild(
      h(
        "tr",
        {},
        h("td", { text: formatDateTime(movement.created_at) }),
        h("td", { text: CUSTOMER_MOVEMENT_LABELS[movement.kind] || movement.kind }),
        h("td", { text: movement.note || "—" }),
        h("td", { class: "num", text: signed }),
        h("td", { class: "num", text: money(movement.balance_after_cents) })
      )
    );
  }
  table.appendChild(tbody);
  const empty = h("p", {
    class: "muted small",
    text: "Todavía no hay movimientos para este cliente.",
    hidden: account.movements.length > 0,
  });
  const scroll = h("div", { class: "table-scroll", hidden: account.movements.length === 0 }, table);
  const body = $("#customer-account-body");
  body.replaceChildren(summary, scroll, empty);
}

async function refreshCustomerAccount(customerId) {
  try {
    state.currentCustomerAccount = await api(`/api/customers/${customerId}/account`);
    state.accountCustomerId = customerId;
    renderCustomerAccount();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function openCustomerAccount(customerId) {
  state.accountCustomerId = customerId;
  await refreshCustomerAccount(customerId);
  if (state.currentCustomerAccount) openDialog("customer-account-dialog");
}

// ----------------------------------------------------------------- history
async function loadHistory() {
  const params = new URLSearchParams();
  if ($("#history-from").value) params.set("from", $("#history-from").value);
  if ($("#history-to").value) params.set("to", $("#history-to").value);
  if ($("#history-status").value) params.set("status", $("#history-status").value);
  $("#history-summary").textContent = "Cargando…";
  try {
    const data = await api(`/api/sales?${params.toString()}`);
    state.historySales = data.sales;
    renderHistory();
  } catch (error) {
    $("#history-summary").textContent = "";
    toast(error.message, "error");
  }
}

function renderHistory() {
  const sales = state.historySales;
  const body = $("#history-body");
  body.replaceChildren();
  for (const sale of sales) {
    const status = sale.status === "voided" ? { label: "Cancelada", cls: "is-out" } : { label: "Completada", cls: "" };
    body.appendChild(
      h(
        "tr",
        {},
        h("td", { class: "sku-cell", text: sale.folio }),
        h("td", { text: formatDateTime(sale.created_at) }),
        h("td", { text: PAYMENT_LABELS[sale.payment_method] || sale.payment_method }),
        h("td", { class: "num", text: String(sale.units_count) }),
        h("td", { class: "num" }, h("strong", { text: money(sale.total_cents) })),
        h("td", {}, h("span", { class: `badge ${status.cls}`, text: status.label })),
        h(
          "td",
          { class: "actions-col" },
          h(
            "button",
            { type: "button", class: "link-button", onclick: () => viewSale(sale.id) },
            "Ver ticket"
          )
        )
      )
    );
  }
  $("#history-empty").hidden = sales.length > 0;
  const tableScroll = body.closest(".table-scroll");
  if (tableScroll) tableScroll.hidden = sales.length === 0;
  const completed = sales.filter((sale) => sale.status === "completed");
  const total = completed.reduce((sum, sale) => sum + sale.total_cents, 0);
  let summary = `${sales.length} venta(s) en pantalla · ${money(total)} completados`;
  if (sales.length === 500) summary += " · límite de 500, reduce el periodo";
  $("#history-summary").textContent = summary;
}

// ----------------------------------------------------------------- reports
async function loadReport() {
  const from = $("#report-from").value;
  const to = $("#report-to").value;
  try {
    const params = new URLSearchParams();
    if (from) params.set("from", from);
    if (to) params.set("to", to);
    const report = await api(`/api/reports/summary?${params.toString()}`);
    state.report = report;
    renderReport(report);
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderReport(report) {
  $("#report-revenue").textContent = money(report.revenue_cents);
  $("#report-tickets").textContent = `${report.tickets} venta(s) completada(s)`;
  $("#report-average").textContent = money(report.average_ticket_cents);
  $("#report-profit").textContent = money(report.profit_cents);
  $("#report-discounts").textContent = money(report.discounts_cents);
  $("#report-voided").textContent = `${report.voided_count} venta(s) cancelada(s) en el periodo`;

  const banner = $("#low-stock-banner");
  banner.replaceChildren();
  banner.hidden = report.low_stock_count === 0;
  if (report.low_stock_count) {
    banner.appendChild(
      h("span", {
        text: `${report.low_stock_count} producto(s) necesitan reposición: su existencia ya alcanzó el mínimo.`,
      })
    );
    banner.appendChild(
      h(
        "button",
        {
          type: "button",
          class: "btn btn-secondary btn-small",
          onclick: () => {
            state.inventory = { query: "", categoryId: "", low: true, inactive: false };
            showView("inventory");
          },
        },
        "Ver inventario"
      )
    );
  }

  const byMethod = new Map(report.by_payment.map((row) => [row.method, row]));
  const paymentContainer = $("#payment-breakdown");
  paymentContainer.replaceChildren();
  const maxTotal = Math.max(1, ...report.by_payment.map((row) => row.total_cents));
  for (const method of PAYMENT_ORDER) {
    const data = byMethod.get(method) || { tickets: 0, total_cents: 0 };
    const width = data.total_cents > 0 ? Math.max(2, (data.total_cents / maxTotal) * 100) : 0;
    paymentContainer.appendChild(
      h(
        "div",
        { class: "payment-row" },
        h(
          "div",
          { class: "payment-row-head" },
          h("span", { text: PAYMENT_LABELS[method] }),
          h("span", { class: "payment-row-meta", text: `${data.tickets} ticket(s) · ${money(data.total_cents)}` })
        ),
        h("div", { class: "bar-track" }, h("div", { class: `bar-fill ${method}`, style: `width:${width}%` }))
      )
    );
  }

  const topBody = $("#top-products-body");
  topBody.replaceChildren();
  for (const product of report.top_products) {
    topBody.appendChild(
      h(
        "tr",
        {},
        h("td", { text: product.name, title: product.name }),
        h("td", { class: "num", text: String(product.units) }),
        h("td", { class: "num", text: money(product.revenue_cents) })
      )
    );
  }
  const noTop = report.top_products.length === 0;
  $("#top-products-empty").hidden = !noTop;
  const topScroll = topBody.closest(".table-scroll");
  if (topScroll) topScroll.hidden = noTop;
}

function setReportRange(kind) {
  const today = todayLocal();
  let from = today;
  if (kind === "week") from = addDays(today, -6);
  else if (kind === "month") from = `${today.slice(0, 8)}01`;
  $("#report-from").value = from;
  $("#report-to").value = today;
  loadReport();
}

// ---------------------------------------------------------------- settings
function renderSettingsForm() {
  if (!state.settings) return;
  const settings = state.settings;
  $("#setting-store-name").value = settings.store_name;
  $("#setting-store-address").value = settings.store_address;
  $("#setting-store-phone").value = settings.store_phone;
  $("#setting-store-tax-id").value = settings.store_tax_id;
  $("#setting-ruc-dv").value = settings.ruc_dv;
  $("#setting-receipt-footer").value = settings.receipt_footer;
  $("#setting-currency-symbol").value = settings.currency_symbol;
  $("#setting-low-stock").value = String(settings.low_stock_default);
  $("#setting-negative-stock").checked = settings.allow_negative_stock;
  $("#setting-legal-name").value = settings.legal_name;
  $("#setting-fiscal-email").value = settings.fiscal_email;
  $("#setting-taxpayer-type").value = settings.taxpayer_type;
  $("#setting-dgi-environment").value = settings.dgi_environment;
  $("#setting-dgi-branch").value = settings.dgi_branch_code;
  $("#setting-dgi-point").value = settings.dgi_billing_point;
  $("#setting-dgi-location-code").value = settings.dgi_location_code;
  $("#setting-dgi-province").value = settings.dgi_province;
  $("#setting-dgi-district").value = settings.dgi_district;
  $("#setting-dgi-corregimiento").value = settings.dgi_corregimiento;
  $("#setting-dgi-pac-provider").value = settings.dgi_pac_provider;
  $("#setting-dgi-pac-endpoint").value = settings.dgi_pac_endpoint;
  $("#setting-dgi-cert-ready").checked = settings.dgi_certificate_ready;
  $("#setting-tax-reviewed").checked = settings.tax_classification_reviewed;
}

async function submitSettingsForm(event) {
  event.preventDefault();
  try {
    const lowStock = parseIntegerInput($("#setting-low-stock").value);
    if (lowStock < 0) throw new Error("El stock bajo predeterminado no puede ser negativo.");
    const name = $("#setting-store-name").value.trim();
    const symbol = $("#setting-currency-symbol").value.trim();
    if (!name) throw new Error("El nombre del negocio es obligatorio.");
    if (!symbol) throw new Error("El símbolo de moneda es obligatorio.");
    const button = event.submitter || $('#settings-form button[type="submit"]');
    if (button) button.disabled = true;
    let updated;
    try {
      updated = await api("/api/settings", {
        method: "PUT",
        body: {
          store_name: name,
          store_address: $("#setting-store-address").value.trim(),
          store_phone: $("#setting-store-phone").value.trim(),
          store_tax_id: $("#setting-store-tax-id").value.trim(),
          ruc_dv: $("#setting-ruc-dv").value.trim(),
          receipt_footer: $("#setting-receipt-footer").value.trim(),
          currency_symbol: symbol,
          low_stock_default: lowStock,
          allow_negative_stock: $("#setting-negative-stock").checked,
          legal_name: $("#setting-legal-name").value.trim(),
          fiscal_email: $("#setting-fiscal-email").value.trim(),
          taxpayer_type: $("#setting-taxpayer-type").value,
          dgi_environment: $("#setting-dgi-environment").value,
          dgi_branch_code: $("#setting-dgi-branch").value.trim(),
          dgi_billing_point: $("#setting-dgi-point").value.trim(),
          dgi_location_code: $("#setting-dgi-location-code").value.trim(),
          dgi_province: $("#setting-dgi-province").value.trim(),
          dgi_district: $("#setting-dgi-district").value.trim(),
          dgi_corregimiento: $("#setting-dgi-corregimiento").value.trim(),
          dgi_pac_provider: $("#setting-dgi-pac-provider").value.trim(),
          dgi_pac_endpoint: $("#setting-dgi-pac-endpoint").value.trim(),
          dgi_certificate_ready: $("#setting-dgi-cert-ready").checked,
          tax_classification_reviewed: $("#setting-tax-reviewed").checked,
        },
      });
    } finally {
      if (button) button.disabled = false;
    }
    state.settings = updated;
    syncSettingsUi();
    renderSettingsForm();
    renderProducts();
    renderCart();
    refreshFiscalReadiness();
    toast("Ajustes guardados.");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function createBackup() {
  const button = $("#backup-button");
  const result = $("#backup-result");
  button.disabled = true;
  result.textContent = "Creando respaldo…";
  try {
    const data = await api("/api/backups", { method: "POST", body: {} });
    result.textContent = `Respaldo creado: ${data.filename}`;
    toast("Respaldo guardado en la carpeta backups.");
  } catch (error) {
    result.textContent = error.message;
    toast(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

// ------------------------------------------------------------------ events
function bindEvents() {
  document.addEventListener("click", (event) => {
    const viewButton = event.target.closest("[data-view]");
    if (viewButton) {
      showView(viewButton.dataset.view);
      return;
    }
    const viewLink = event.target.closest("[data-view-link]");
    if (viewLink) {
      event.preventDefault();
      showView(viewLink.dataset.viewLink);
      return;
    }
    const goButton = event.target.closest("[data-go]");
    if (goButton) {
      showView(goButton.dataset.go);
      return;
    }
    const rangeButton = event.target.closest("[data-report-range]");
    if (rangeButton) setReportRange(rangeButton.dataset.reportRange);
  });

  $$("dialog [data-close]").forEach((button) => {
    button.addEventListener("click", () => closeDialog(button.closest("dialog").id));
  });
  $$("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  const search = $("#product-search");
  search.addEventListener("input", () => {
    state.posQuery = search.value;
    renderProducts();
  });
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      handleSearchEnter();
    }
  });

  $("#clear-cart").addEventListener("click", clearCart);
  $("#sale-customer").addEventListener("change", (event) => {
    state.posCustomerId = event.target.value;
    renderPaymentSelection();
    updateCartTotals();
  });
  $$("#mixed-panel input").forEach((input) => {
    input.addEventListener("input", updateMixedSummary);
  });
  $("#discount-input").addEventListener("input", () => {
    try {
      state.discountCents = parseAmount($("#discount-input").value) ?? 0;
    } catch {
      state.discountCents = 0;
    }
    updateCartTotals();
  });
  $$(".payment-option").forEach((button) => {
    button.addEventListener("click", () => {
      const changed = state.payment !== button.dataset.payment;
      state.payment = button.dataset.payment;
      if (changed) $("#payment-reference").value = "";
      renderPaymentSelection();
      updateCartTotals();
    });
  });
  $("#cash-received").addEventListener("input", updateCartTotals);
  $("#exact-cash").addEventListener("click", () => {
    const entries = cartEntries();
    const subtotal = entries.reduce((sum, entry) => sum + entry.product.price_cents * entry.quantity, 0);
    const total = Math.max(0, subtotal - Math.min(state.discountCents, subtotal));
    $("#cash-received").value = (total / 100).toFixed(2);
    updateCartTotals();
  });
  $("#checkout-button").addEventListener("click", checkout);

  $("#customer-search").addEventListener("input", (event) => {
    state.customerQuery = event.target.value;
    loadCustomers();
  });
  $("#customer-inactive").addEventListener("change", (event) => {
    state.customerIncludeInactive = event.target.checked;
    loadCustomers();
  });
  $("#open-new-customer").addEventListener("click", () => openCustomerDialog());
  $("#customer-form").addEventListener("submit", submitCustomerForm);
  $("#credit-payment-form").addEventListener("submit", submitCreditPaymentForm);
  $("#credit-payment-method").addEventListener("change", syncCreditPaymentReference);
  $("#account-pay-button").addEventListener("click", () => {
    if (state.accountCustomerId) openCreditPaymentDialog(state.accountCustomerId);
  });

  $("#shift-open-form").addEventListener("submit", submitShiftOpen);
  $("#shift-cash-in").addEventListener("click", () => openCashMovementDialog("cash_in"));
  $("#shift-cash-out").addEventListener("click", () => openCashMovementDialog("cash_out"));
  $("#cash-movement-form").addEventListener("submit", submitCashMovement);
  $("#shift-close-open").addEventListener("click", openShiftCloseDialog);
  $("#shift-close-form").addEventListener("submit", submitShiftCloseForm);

  $("#inventory-search").addEventListener("input", (event) => {
    state.inventory.query = event.target.value;
    renderInventory();
  });
  $("#inventory-category").addEventListener("change", (event) => {
    state.inventory.categoryId = event.target.value;
    renderInventory();
  });
  $("#inventory-low").addEventListener("change", (event) => {
    state.inventory.low = event.target.checked;
    renderInventory();
  });
  $("#inventory-inactive").addEventListener("change", (event) => {
    state.inventory.inactive = event.target.checked;
    renderInventory();
  });
  $("#open-new-product").addEventListener("click", openNewProduct);
  $("#export-products").addEventListener("click", exportProductsCsv);
  $("#open-import").addEventListener("click", openImportDialog);
  $("#product-form").addEventListener("submit", submitProductForm);
  $("#stock-form").addEventListener("submit", submitStockForm);
  $("#import-form").addEventListener("submit", submitImportForm);
  $("#import-file").addEventListener("change", () => {
    const file = $("#import-file").files[0];
    $("#import-file-name").textContent = file
      ? `${file.name} · ${(file.size / 1024).toFixed(1)} KB`
      : "Hasta 20,000 filas y 5 MB";
  });
  $("#new-category-button").addEventListener("click", createCategoryFromModal);

  $("#history-apply").addEventListener("click", loadHistory);
  $("#report-apply").addEventListener("click", loadReport);
  $("#void-button").addEventListener("click", voidCurrentSale);
  $("#print-sale-button").addEventListener("click", printCurrentSale);
  $("#fiscal-draft-button").addEventListener("click", openFiscalDraft);
  $("#download-fiscal-draft").addEventListener("click", downloadFiscalDraft);
  $("#refresh-fiscal").addEventListener("click", refreshFiscalReadiness);
  $("#settings-form").addEventListener("submit", submitSettingsForm);
  $("#backup-button").addEventListener("click", createBackup);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && state.activeView === "pos") {
      const active = document.activeElement;
      if (active && active.tagName !== "INPUT" && active.tagName !== "SELECT" && active.tagName !== "TEXTAREA") {
        // Native dialogs already handle Escape; this simply returns focus to search when idle.
        if (!document.querySelector("dialog[open]")) $("#product-search").focus();
      }
    }
  });
}

document.addEventListener("DOMContentLoaded", init);
