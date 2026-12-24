// components/InstallHost.jsx — Ajustes · Instalado: pegar componentes (JSON) → plan SIN efectos → InstallPlan (vista previa y aprobación) → aplicar.
// Solo orquesta: la lógica pura y las llamadas están en services/installPlan.js; aprobar es siempre una acción de la persona.
import { Show, createSignal } from "solid-js";
import { tp } from "../services/pmnText.js";
import InstallPlan from "./InstallPlan.jsx";
import { applyPlan, approvePlan, parseComponents, planInstall } from "../services/installPlan.js";

export default function InstallHost(props) {
  const t = (k) => tp(`pmn.ih_${k}`);
  const [text, setText] = createSignal("");
  const [scope, setScope] = createSignal("user");
  const [plan, setPlan] = createSignal(null);
  const [msg, setMsg] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const run = async (fn) => {
    setBusy(true);
    try { await fn(); } catch (e) { setMsg(`${t("err")}: ${e.message}`); } finally { setBusy(false); }
  };
  const makePlan = () => run(async () => {
    const r = parseComponents(text());
    if (!r.ok) { setMsg(t(`bad_${r.error}`)); return; }
    setMsg("");
    setPlan(await planInstall(r.components, scope()));
  });
  const approve = (dangerous) => run(async () => {
    await approvePlan(plan(), dangerous);
    const r = await applyPlan(plan().id);
    setMsg(r.ok ? t("done") : `${t("err")}: ${r.error || r.status}`);
    setPlan(null);
    if (r.ok && props.onInstalled) props.onInstalled();
  });
  return (
    <div class="ah-card install-host" data-testid="install-host" style={{ "margin-bottom": "16px" }}>
      <strong>{t("title")}</strong>
      <Show when={!plan()} fallback={<InstallPlan plan={plan()} onApprove={approve} onCancel={() => setPlan(null)} />}>
        <p class="muted">{t("hint")}</p>
        <textarea rows="6" style={{ width: "100%", "font-family": "var(--mono)", background: "var(--inset-surface)", color: "var(--text-1)", border: "1px solid var(--glass-border)", "border-radius": "10px", padding: "8px" }}
          value={text()} onInput={(e) => setText(e.currentTarget.value)} aria-label={t("title")} />
        <div style={{ display: "flex", gap: "8px", "align-items": "center", "margin-top": "8px" }}>
          <select value={scope()} onChange={(e) => setScope(e.currentTarget.value)} aria-label={tp("pmn.ip_scope")}>
            <option value="user">user</option><option value="project">project</option><option value="local">local</option>
          </select>
          <button class="btn btn-glass btn-xs" disabled={busy() || !text().trim()} onClick={makePlan}>{t("plan")}</button>
        </div>
      </Show>
      <Show when={msg()}><p class="muted" role="status">{msg()}</p></Show>
    </div>
  );
}
