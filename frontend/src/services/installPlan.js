// services/installPlan.js — IN-02: cliente de /api/install y lógica PURA de la vista previa (sin DOM, probada con node:test).
// Aprobar es siempre una acción de la persona: la API exige confirm:true y rechaza las llamadas internas del backend.
const BASE = "/api/install";

async function call(method, path, body) {
  const r = await fetch(BASE + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await r.json(); } catch { data = null; }
  if (!r.ok) {
    const e = new Error((data && (data.error || data.error_key)) || `HTTP ${r.status}`);
    e.status = r.status;
    throw e;
  }
  return data;
}

export const planInstall = (components, scope = "user", projectRoot = null) =>
  call("POST", "/plan", { components, scope, ...(projectRoot ? { project_root: projectRoot } : {}) });
export const getPlan = (id) => call("GET", `/plan/${encodeURIComponent(id)}`);
export const approvalBody = (plan, dangerous = []) => ({ fingerprint: plan.fingerprint, nonce: plan.nonce, dangerous, confirm: true });
export const approvePlan = (plan, dangerous = []) =>
  call("POST", `/plan/${encodeURIComponent(plan.id)}/approve`, approvalBody(plan, dangerous));
export const applyPlan = (id) => call("POST", `/plan/${encodeURIComponent(id)}/apply`, { confirm: true });
export const rollbackPlan = (id, force = false) => call("POST", `/plan/${encodeURIComponent(id)}/rollback`, { confirm: true, force });
export const listInstalls = () => call("GET", "/installs");
export const uninstall = (iid, opts = {}) => call("POST", `/installs/${encodeURIComponent(iid)}/uninstall`, { dry_run: true, ...opts });
export const runDoctor = () => call("GET", "/doctor");

// ── lógica pura ──────────────────────────────────────────────────────────────
/** Herramientas peligrosas del plan, como «componente:herramienta» (la aprobación separada las pide por su nombre). */
export function dangerousTools(plan) {
  return [...((plan && plan.approvals_required && plan.approvals_required.dangerous_tools) || [])].sort();
}

/** ¿Se puede pulsar «Aprobar»? Nunca si está en cuarentena; con herramientas peligrosas, solo con la lista marcada EXACTA. */
export function canApprove(plan, acked = []) {
  if (!plan || plan.status !== "planned" || !plan.nonce) return false;       // S-02: sin el código de un solo uso del plan no se aprueba
  const need = dangerousTools(plan);
  const got = [...new Set(acked)].sort();
  return need.length === got.length && need.every((x, i) => x === got[i]);
}

/** Todo lo que ejecutaría código, LITERAL y en una lista plana: la vista previa debe mostrar el 100 %. */
export function executables(plan) {
  const out = [];
  for (const c of (plan && plan.components) || []) {
    for (const x of c.commands || []) out.push({ component: c.id, kind: "command", text: x });
    for (const m of c.mcp || []) out.push({ component: c.id, kind: "mcp", text: `${m.name}: ${m.line}` });
    for (const h of c.hooks || []) out.push({ component: c.id, kind: "hook", text: typeof h === "string" ? h : JSON.stringify(h) });
  }
  return out;
}

/** Permisos / herramientas pedidos con su clase (read | write | danger). */
export function requestedTools(plan) {
  const out = [];
  for (const c of (plan && plan.components) || [])
    for (const [tool, cls] of Object.entries(c.tools_class || {})) out.push({ component: c.id, tool, cls });
  return out;
}

/** Entorno de destino del plan (GP-02): línea legible e incoherencias de rutas. */
export function envInfo(plan) {
  const e = (plan && plan.install_env) || null;
  return e ? { text: e.text || "", mismatches: [...(e.path_mismatches || [])] } : { text: "", mismatches: [] };
}

/** Texto pegado por la persona → lista de componentes (la API valida de verdad; aquí solo se evita enviar basura). */
export function parseComponents(text) {
  let v;
  try { v = JSON.parse(String(text || "")); } catch { return { ok: false, error: "json" }; }
  if (v && !Array.isArray(v) && Array.isArray(v.components)) v = v.components;
  if (!Array.isArray(v) || !v.length || v.some((c) => !c || typeof c !== "object" || Array.isArray(c))) return { ok: false, error: "shape" };
  return { ok: true, components: v };
}

export function tokenSummary(plan) {
  const t = (plan && plan.totals) || {};
  return { always: t.tokens_always ?? null, onDemand: t.tokens_on_demand ?? 0 };
}
