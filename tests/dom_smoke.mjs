// Optional UI smoke test. Start a FRESH demo server first, then run `npm run test:dom`.
// jsdom executes the real HTML/JS against the real HTTP server but does not test CSS layout.
import assert from "node:assert/strict";
import { JSDOM, VirtualConsole } from "jsdom";

const baseUrl = process.env.BASE_URL || "http://127.0.0.1:8878";
const logs = [];
const virtualConsole = new VirtualConsole();
virtualConsole.on("jsdomError", (error) => logs.push(`jsdomError: ${error.message}`));
virtualConsole.on("error", (...args) => logs.push(`console.error: ${args.join(" ")}`));

const dom = await JSDOM.fromURL(baseUrl, {
  runScripts: "dangerously",
  resources: "usable",
  pretendToBeVisual: true,
  virtualConsole,
  beforeParse(window) {
    window.addEventListener("error", (event) => {
      logs.push(`window.error: ${event.message}`);
    });
    window.addEventListener("unhandledrejection", (event) => {
      logs.push(`unhandledrejection: ${event.reason && event.reason.message ? event.reason.message : event.reason}`);
    });
    window.fetch = (input, init) => globalThis.fetch(new URL(String(input), baseUrl), init);
    window.print = () => {
      window.__printed = (window.__printed || 0) + 1;
    };
    window.prompt = () => null;
    window.scrollTo = () => {};
    window.Element.prototype.scrollTo = () => {};
    // jsdom's Blob predates Blob.text(); real browsers used by the app already have it.
    window.File.prototype.text = function () {
      return new Promise((resolve, reject) => {
        const reader = new window.FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsText(this);
      });
    };
    const dialog = window.HTMLDialogElement.prototype;
    dialog.showModal = function () {
      this.setAttribute("open", "");
    };
    dialog.close = function () {
      if (!this.hasAttribute("open")) return;
      this.removeAttribute("open");
      this.dispatchEvent(new window.Event("close"));
    };
  },
});
const { window } = dom;
const { document } = window;
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

async function waitFor(predicate, label, timeout = 6000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    let value;
    try {
      value = predicate();
    } catch {
      value = false;
    }
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error(`Timed out waiting for: ${label}`);
}

function setValue(element, value, eventName = "input") {
  element.value = String(value);
  element.dispatchEvent(new window.Event(eventName, { bubbles: true }));
}

function click(selectorOrElement) {
  const element =
    typeof selectorOrElement === "string" ? $(selectorOrElement) : selectorOrElement;
  assert.ok(element, `Missing element for click: ${selectorOrElement}`);
  element.click();
  return element;
}

function nav(label) {
  click($$(".nav-item").find((button) => button.textContent.includes(label)));
}

try {
  await waitFor(
    () => $("#app-content") && !$("#app-content").hidden && $$(".product-card").length === 12,
    "initial catalog render"
  );
  assert.equal($("#page-title").textContent, "Caja");
  assert.match($("#product-count-label").textContent, /12 productos/);
  assert.equal($("#app-loading").hidden, true);

  const arroz = $$(".product-card").find((card) => card.textContent.includes("Arroz súper 1 kg"));
  click(arroz);
  click(arroz);
  setValue($("#discount-input"), "1.50");
  setValue($("#cash-received"), "100");
  assert.equal($$(".cart-line").length, 1);
  assert.equal($("#cart-total").textContent, "$55.50");
  assert.equal($("#cash-change").textContent, "$44.50");
  click("#checkout-button");
  await waitFor(
    () => $("#sale-dialog").hasAttribute("open") && $("#sale-modal-title").textContent === "V-000001",
    "completed cash sale dialog"
  );
  assert.equal($$("#sale-detail-body .receipt").length, 1);
  assert.match($("#sale-detail-body").textContent, /Total\$55\.50/);
  click("#print-sale-button");
  assert.equal(window.__printed, 1);
  assert.match($("#receipt-print").textContent, /Mi tienda/);
  assert.match($("#receipt-print").textContent, /TOTAL\$55\.50/);
  click($("#sale-dialog .modal-header [data-close]"));
  assert.equal($("#sale-dialog").hasAttribute("open"), false);
  assert.equal($$(".cart-line").length, 0);
  assert.equal($("#cart-empty").hidden, false);

  nav("Historial");
  await waitFor(() => $("#history-body tr") && $$("#history-body tr").length === 1, "history row");
  assert.match($("#history-body tr").textContent, /V-000001/);
  click($("#history-body .link-button"));
  await waitFor(() => $("#sale-dialog").hasAttribute("open"), "history sale dialog");
  setValue($("#void-reason"), "Prueba de cancelación");
  click("#void-button");
  await waitFor(() => $("#sale-detail-body .void-notice"), "voided receipt notice");
  assert.match($("#sale-detail-body .void-notice").textContent, /Venta cancelada/);
  click($("#sale-dialog .modal-header [data-close]"));
  await waitFor(
    () => $$("#history-body tr")[0]?.querySelector(".badge")?.textContent === "Cancelada",
    "cancelled status in history"
  );

  nav("Caja");
  const agua = $$(".product-card").find((card) => card.textContent.includes("Agua natural 1.5 L"));
  click(agua);
  click(agua);
  click($$(".payment-option").find((button) => button.dataset.payment === "yappy"));
  assert.equal($("#cash-panel").hidden, true);
  assert.equal($("#electronic-payment-panel").hidden, false);
  assert.match($("#payment-reference-label").textContent, /Yappy/);
  assert.equal($("#cart-total").textContent, "$36.00");
  assert.match($("#checkout-button").textContent, /Cobrar/);
  click("#checkout-button");
  assert.equal($("#sale-dialog").hasAttribute("open"), false);
  assert.match($("#toasts").textContent, /referencia de confirmación de Yappy/);
  setValue($("#payment-reference"), "YAPPY-778899");
  click("#checkout-button");
  await waitFor(
    () => $("#sale-dialog").hasAttribute("open") && $("#sale-modal-title").textContent === "V-000002",
    "card sale dialog"
  );
  assert.match($("#sale-detail-body").textContent, /Yappy/);
  assert.match($("#sale-detail-body").textContent, /YAPPY-778899/);
  assert.equal($("#fiscal-draft-button").hidden, true);
  assert.equal($("#fiscal-card").hidden, true);
  click($("#sale-dialog .modal-header [data-close]"));

  nav("Reportes");
  await waitFor(() => $("#report-revenue").textContent === "$36.00", "report revenue");
  assert.equal($("#report-profit").textContent, "$11.00");
  assert.equal($("#report-tickets").textContent, "1 venta(s) completada(s)");
  assert.match($("#report-voided").textContent, /1 venta\(s\) cancelada/);
  assert.match($("#payment-breakdown").textContent, /Yappy1 ticket\(s\) · \$36\.00/);
  assert.match($("#top-products-body").textContent, /Agua natural 1\.5 L/);

  nav("Historial");
  await waitFor(() => $$("#history-body tr").length === 2, "two history rows");
  assert.match($("#history-body").textContent, /V-000001/);
  assert.match($("#history-body").textContent, /V-000002/);

  nav("Clientes");
  await waitFor(() => $("#customer-empty") && !$("#customer-empty").hidden, "empty customers view");
  click("#open-new-customer");
  await waitFor(() => $("#customer-dialog").hasAttribute("open"), "customer dialog opens");
  setValue($("#customer-name"), "María Cliente");
  setValue($("#customer-phone"), "6000-1234");
  setValue($("#customer-address"), "Chitré");
  setValue($("#customer-limit"), "100");
  click("#customer-submit");
  await waitFor(() => !$("#customer-dialog").hasAttribute("open"), "customer dialog closes");
  await waitFor(() => $$("#customer-body tr").length === 1, "customer row appears");
  assert.match($("#customer-body").textContent, /C-0001/);
  assert.match($("#customer-body").textContent, /María Cliente/);
  assert.match($("#customer-body").textContent, /\$100\.00/);
  assert.equal($("#customer-count").textContent, "1");

  nav("Caja");
  const arrozCredito = $$(".product-card").find((card) => card.textContent.includes("Arroz súper 1 kg"));
  click(arrozCredito);
  click($$(".payment-option").find((button) => button.dataset.payment === "credit"));
  assert.equal($("#credit-panel").hidden, false);
  assert.equal($("#electronic-payment-panel").hidden, true);
  assert.match($("#credit-hint").textContent, /Selecciona un cliente/);
  const customerSelect = $("#sale-customer");
  const mariaOption = Array.from(customerSelect.options).find((option) => option.textContent.includes("María Cliente"));
  setValue(customerSelect, mariaOption.value, "change");
  assert.match($("#credit-hint").textContent, /Se cargarán \$28\.50/);
  assert.equal($("#credit-available").textContent, "$100.00");
  click("#checkout-button");
  await waitFor(
    () => $("#sale-dialog").hasAttribute("open") && $("#sale-modal-title").textContent === "V-000003",
    "credit sale dialog"
  );
  assert.match($("#sale-detail-body").textContent, /Cliente: María Cliente/);
  assert.match($("#sale-detail-body").textContent, /Pago: Crédito/);
  assert.match($("#sale-detail-body").textContent, /Total\$28\.50/);
  click($("#sale-dialog .modal-header [data-close]"));

  nav("Clientes");
  await waitFor(
    () => $$("#customer-body tr").length === 1 && $("#customer-body").textContent.includes("$28.50"),
    "credit balance appears in customers table"
  );
  assert.match($("#customer-body").textContent, /\$71\.50/);
  assert.equal($("#customer-receivable").textContent, "$28.50");
  click($$("#customer-body .link-button").find((button) => button.textContent === "Abonar"));
  await waitFor(() => $("#credit-payment-dialog").hasAttribute("open"), "credit payment dialog opens");
  setValue($("#credit-payment-amount"), "10");
  click("#credit-payment-submit");
  await waitFor(() => !$("#credit-payment-dialog").hasAttribute("open"), "credit payment dialog closes");
  await waitFor(
    () => $("#customer-body").textContent.includes("$18.50") && $("#customer-body").textContent.includes("$81.50"),
    "credit payment updates balance"
  );
  assert.equal($("#customer-receivable").textContent, "$18.50");
  click($$("#customer-body .link-button").find((button) => button.textContent === "Estado"));
  await waitFor(
    () => $("#customer-account-dialog").hasAttribute("open") && $("#customer-account-body").textContent.includes("Cargo por venta"),
    "customer account statement opens"
  );
  assert.match($("#customer-account-body").textContent, /Abono recibido/);
  assert.match($("#customer-account-dialog").textContent, /María Cliente/);
  assert.match($("#customer-account-body").textContent, /\$18\.50/);
  click($("#customer-account-dialog .modal-header [data-close]"));

  nav("Caja");
  const aguaMixta = $$(".product-card").find((card) => card.textContent.includes("Agua natural 1.5 L"));
  click(aguaMixta);
  click($$(".payment-option").find((button) => button.dataset.payment === "mixed"));
  assert.equal($("#mixed-panel").hidden, false);
  assert.equal($("#cash-panel").hidden, true);
  assert.equal($("#electronic-payment-panel").hidden, true);
  setValue($("#mixed-cash-amount"), "5");
  setValue($("#mixed-cash-tendered"), "10");
  setValue($("#mixed-yappy-amount"), "3");
  setValue($("#mixed-yappy-ref"), "YAPPY-MIX-1");
  setValue($("#mixed-credit-amount"), "10");
  assert.equal($("#mixed-applied").textContent, "$18.00");
  assert.equal($("#mixed-remaining").textContent, "$0.00");
  const mixedCustomer = Array.from($("#sale-customer").options).find((option) => option.textContent.includes("María Cliente"));
  setValue($("#sale-customer"), mixedCustomer.value, "change");
  click("#checkout-button");
  await waitFor(
    () => $("#sale-dialog").hasAttribute("open") && $("#sale-modal-title").textContent === "V-000004",
    "mixed payment sale dialog"
  );
  assert.match($("#sale-detail-body").textContent, /Pago: Efectivo \$5\.00 \+ Yappy \$3\.00 · Ref\. YAPPY-MIX-1 \+ Crédito \$10\.00/);
  assert.match($("#sale-detail-body").textContent, /Recibido\$13\.00/);
  assert.match($("#sale-detail-body").textContent, /Cambio\$5\.00/);
  click($("#sale-dialog .modal-header [data-close]"));
  nav("Clientes");
  await waitFor(
    () => $("#customer-body").textContent.includes("$28.50") && $("#customer-receivable").textContent === "$28.50",
    "mixed sale credit portion updates customer balance"
  );

  nav("Inventario");
  await waitFor(() => $$("#inventory-body tr").length === 12, "inventory rows");
  click("#open-new-product");
  assert.equal($("#product-dialog").hasAttribute("open"), true);
  setValue($("#product-sku"), "TEST-001");
  setValue($("#product-name"), 'Galletas <img src=x onerror="window.__xss=1">');
  const categorySelect = $("#product-category");
  const botanas = Array.from(categorySelect.options).find((option) => option.textContent === "Botanas");
  setValue(categorySelect, botanas.value, "change");
  setValue($("#product-price"), "12.50");
  setValue($("#product-cost"), "8");
  setValue($("#product-tax-code"), "00", "change");
  setValue($("#product-stock"), "7");
  setValue($("#product-min-stock"), "2");
  click("#product-submit");
  await waitFor(() => !$("#product-dialog").hasAttribute("open"), "new product dialog closes");
  setValue($("#inventory-search"), "TEST-001");
  await waitFor(() => $$("#inventory-body tr").length === 1, "new product appears in inventory");
  assert.match($("#inventory-body tr").textContent, /Galletas <img src=x/);
  assert.match($("#inventory-body tr").textContent, /Exento/);
  assert.equal(window.__xss, undefined);
  click($$("#inventory-body .link-button").find((button) => button.textContent === "Ajustar"));
  await waitFor(() => $("#stock-dialog").hasAttribute("open"), "stock dialog opens");
  setValue($("#stock-target"), "5");
  setValue($("#stock-reason"), "loss", "change");
  setValue($("#stock-note"), "Prueba de merma");
  click("#stock-submit");
  await waitFor(() => !$("#stock-dialog").hasAttribute("open"), "stock dialog closes");
  await waitFor(
    () => $$("#inventory-body tr")[0]?.querySelector('td[data-field="stock"]')?.textContent.trim() === "5",
    "stock badge updates after adjustment"
  );
  assert.equal(
    $$("#inventory-body tr")[0].querySelector('td[data-field="status"] .badge').textContent,
    "Disponible"
  );

  click("#open-import");
  await waitFor(() => $("#import-dialog").hasAttribute("open"), "import dialog opens");
  const file = new window.File(
    ["codigo;descripcion;departamento;pventa;pcosto;dinventario;dinvminimo\r\nIMP-001;Chocolate;Abarrotes;18.50;13.00;9;2\r\n"],
    "productos-ejemplo.csv",
    { type: "text/csv" }
  );
  Object.defineProperty($("#import-file"), "files", { value: [file], configurable: true });
  $("#import-file").dispatchEvent(new window.Event("change", { bubbles: true }));
  click("#import-submit");
  await waitFor(() => !$("#import-success").hidden, "import success message");
  assert.match($("#import-success").textContent, /1 nuevo\(s\).*Total 1 fila/);
  click($("#import-dialog .modal-actions [data-close]"));
  setValue($("#inventory-search"), "IMP-001");
  await waitFor(
    () => $$("#inventory-body tr").length === 1 && $$("#inventory-body tr")[0].textContent.includes("IMP-001"),
    "imported product appears"
  );

  nav("Ajustes");
  setValue($("#setting-store-name"), "Abarrotes Prueba");
  setValue($("#setting-store-address"), "Calle Principal 10, Centro");
  setValue($("#setting-store-phone"), "555 123 4567");
  setValue($("#setting-receipt-footer"), "Gracias por comprar en el barrio");
  setValue($("#setting-store-tax-id"), "123456789");
  setValue($("#setting-ruc-dv"), "12");
  $("#setting-tax-reviewed").checked = true;
  $("#setting-tax-reviewed").dispatchEvent(new window.Event("change", { bubbles: true }));
  click($('#settings-form button[type="submit"]'));
  await waitFor(() => $("#store-name-top").textContent === "Abarrotes Prueba", "store name update");
  assert.equal(document.title, "Abarrotes Prueba · Punto Libre");
  click("#backup-button");
  await waitFor(() => $("#backup-result").textContent.includes("Respaldo creado"), "backup result");

  nav("Turnos");
  await waitFor(
    () => $("#shift-open-card") && !$("#shift-open-card").hidden && $("#shift-pill").textContent === "Caja cerrada",
    "empty shift view"
  );
  setValue($("#shift-opening-cash"), "100");
  setValue($("#shift-opening-note"), "Fondo de prueba");
  click("#shift-open-submit");
  await waitFor(
    () => !$("#shift-active-card").hidden && $("#shift-pill").textContent.includes("Caja abierta"),
    "shift opens"
  );
  assert.equal($("#shift-metric-expected").textContent, "$100.00");
  click("#shift-cash-in");
  await waitFor(() => $("#cash-movement-dialog").hasAttribute("open"), "cash in dialog");
  setValue($("#cash-movement-amount"), "20");
  setValue($("#cash-movement-note"), "Cambio adicional");
  click("#cash-movement-submit");
  await waitFor(() => !$("#cash-movement-dialog").hasAttribute("open"), "cash in saved");
  await waitFor(() => $("#shift-metric-expected").textContent === "$120.00", "cash in updates expected");
  click("#shift-cash-out");
  await waitFor(() => $("#cash-movement-dialog").hasAttribute("open"), "cash out dialog");
  setValue($("#cash-movement-amount"), "5");
  setValue($("#cash-movement-note"), "Compra de bolsas");
  click("#cash-movement-submit");
  await waitFor(() => !$("#cash-movement-dialog").hasAttribute("open"), "cash out saved");
  await waitFor(() => $("#shift-metric-expected").textContent === "$115.00", "cash out updates expected");
  assert.match($("#shift-movement-body").textContent, /Ingreso manual/);
  assert.match($("#shift-movement-body").textContent, /Egreso manual/);

  nav("Caja");
  const arrozTurno = $$(".product-card").find((card) => card.textContent.includes("Arroz súper 1 kg"));
  click(arrozTurno);
  setValue($("#cash-received"), "50");
  click("#checkout-button");
  await waitFor(
    () => $("#sale-dialog").hasAttribute("open") && $("#sale-modal-title").textContent === "V-000005",
    "cash sale during shift"
  );
  click($("#sale-dialog .modal-header [data-close]"));
  nav("Turnos");
  await waitFor(
    () => $("#shift-metric-expected").textContent === "$143.50",
    "cash sale updates expected drawer"
  );
  assert.equal($("#shift-metric-sales").textContent, "$28.50");
  assert.match($("#shift-metric-tickets").textContent, /1 ticket/);
  assert.match($("#shift-movement-body").textContent, /Venta en efectivo/);
  click("#shift-close-open");
  await waitFor(() => $("#shift-close-dialog").hasAttribute("open"), "close shift dialog");
  assert.equal($("#shift-close-expected").textContent, "$143.50");
  setValue($("#shift-close-counted"), "142.50");
  setValue($("#shift-close-note"), "Falta una moneda");
  click("#shift-close-submit");
  await waitFor(() => !$("#shift-close-dialog").hasAttribute("open"), "close shift saved");
  await waitFor(
    () => !$("#shift-open-card").hidden && $("#shift-history-body").textContent.includes("Cerrado"),
    "shift closes and appears in history"
  );
  assert.equal($("#shift-pill").textContent, "Caja cerrada");
  assert.match($("#shift-history-body").textContent, /#1/);
  assert.match($("#shift-history-body").textContent, /− \$1\.00/);

  assert.deepEqual(logs, []);
  console.log(
    JSON.stringify({
      status: "ok",
      note: "Executed the real HTML/JS in jsdom against the real HTTP server; dialog methods were minimally shimmed because jsdom does not implement showModal(). This does not test CSS layout.",
      flows: [
        "initial catalog",
        "cash sale with discount/change",
        "printable receipt",
        "history and void",
        "Yappy sale with required reference",
        "reports",
        "customer account, credit sale and credit payment",
        "mixed payment with cash, Yappy reference and store credit",
        "cash shift opening, cash in/out, sale and closing with difference",
        "new product with HTML payload escaped",
        "stock adjustment",
        "CSV import",
        "settings and backup",
      ],
    })
  );
} catch (error) {
  console.error("DOM SMOKE FAILED:", error.stack || error);
  console.error("Browser logs:", logs);
  if ($("#import-errors")) console.error("Import form error:", $("#import-errors").textContent);
  process.exitCode = 1;
} finally {
  dom.window.close();
}
