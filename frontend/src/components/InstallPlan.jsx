// components/InstallPlan.jsx — IN-02: SOLO la vista previa y la aprobación de un plan de instalación (sin lógica de red propia).
// Props: plan (salida de /api/install/plan), onApprove(dangerousAcked), onCancel().
// Los comandos se muestran literales dentro de <pre>; nada se interpreta como HTML.
import { For, Show, createSignal } from "solid-js";
import { tp } from "../services/pmnText.js";
import { canApprove, dangerousTools, envInfo, executables, requestedTools, tokenSummary } from "../services/installPlan.js";

export default function InstallPlan(props) {
  const t = (k) => tp(`pmn.ip_${k}`);
  const [acked, setAcked] = createSignal([]);
  const toggle = (id) => setAcked((a) => (a.includes(id) ? a.filter((x) => x !== id) : [...a, id]));
  const tk = () => tokenSummary(props.plan);
  return (
    <section class="install-plan" data-testid="install-plan" style={{ background: "#14161a", color: "#e6e8ec", padding: "16px", "border-radius": "10px" }}>
      <h3>{t("title")} · <small>{props.plan.scope}</small></h3>
      <Show when={envInfo(props.plan).text}><p data-testid="install-env"><small>{envInfo(props.plan).text}</small></p></Show>
      <Show when={envInfo(props.plan).mismatches.length}>
        <p role="alert" style={{ color: "#ff8a80" }}>{tp("pmn.ip_env_mismatch")}: {envInfo(props.plan).mismatches.join(" · ")}</p>
      </Show>
      <Show when={props.plan.status === "quarantined"}>
        <p role="alert" style={{ color: "#ff8a80" }}>{t("quarantined")}: {props.plan.quarantined.join(", ")}</p>
      </Show>
      <For each={props.plan.components}>{(c) => (
        <article style={{ "border-top": "1px solid #2a2e36", "margin-top": "12px", "padding-top": "8px" }}>
          <h4>{c.kind} · {c.id} <small>{c.version}</small> <span data-trust={c.trust}>[{c.trust}]</span></h4>
          <div>{t("origin")}: <code>{c.source || "-"}</code> · <code>{c.content_sha256.slice(0, 16)}</code></div>
          <div>{t("files")}:</div>
          <For each={c.files}>{(f) => (
            <details><summary>{f.action} · {f.path}</summary><div class="disclosure-grid"><div><pre>{f.binary ? "(binario)" : f.diff}</pre></div></div></details>
          )}</For>
          <Show when={(c.depends || []).length}><div>{t("deps")}: {c.depends.join(", ")}</div></Show>
          <div>{t("scan")}: {c.scan.verdict} ({c.scan.findings.length})</div>
        </article>
      )}</For>
      <Show when={executables(props.plan).length}>
        <h4>{t("commands")}</h4>
        <For each={executables(props.plan)}>{(e) => <pre data-kind={e.kind}>{e.component} · {e.kind}: {e.text}</pre>}</For>
      </Show>
      <Show when={requestedTools(props.plan).length}>
        <h4>{t("tools")}</h4>
        <For each={requestedTools(props.plan)}>{(x) => (
          <div>
            <Show when={x.cls === "danger"} fallback={<span>{x.tool} [{x.cls}]</span>}>
              <label title={t("danger")}>
                <input type="checkbox" checked={acked().includes(`${x.component}:${x.tool}`)} onChange={() => toggle(`${x.component}:${x.tool}`)} />
                {" "}{x.tool} [{x.cls}] — {t("danger")}
              </label>
            </Show>
          </div>
        )}</For>
      </Show>
      <p>{t("tokens")}: {tk().always ?? t("unknown")} {t("always")} · {tk().onDemand} {t("onDemand")}</p>
      <p><small>{t("fingerprint")}: <code>{props.plan.fingerprint}</code></small></p>
      <button disabled={!canApprove(props.plan, acked()) || envInfo(props.plan).mismatches.length > 0} onClick={() => props.onApprove(dangerousTools(props.plan))}>{t("approve")}</button>
      <button onClick={() => props.onCancel && props.onCancel()}>{t("cancel")}</button>
    </section>
  );
}
