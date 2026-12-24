import test from "node:test";
import assert from "node:assert/strict";
import { canApprove, dangerousTools, executables, requestedTools, tokenSummary } from "../src/services/installPlan.js";

const plan = (over = {}) => ({
  id: "p-1", status: "planned", fingerprint: "f", nonce: "n1",
  approvals_required: { human: true, dangerous_tools: ["a:Bash", "a:Edit"] },
  totals: { tokens_always: null, tokens_on_demand: 120 },
  components: [{ id: "a", commands: ["npm test"], mcp: [{ name: "s", line: "npx -y pkg@1.0.0" }], hooks: [{ command: "./h.sh" }],
    tools_class: { Read: "read", Bash: "danger", Edit: "danger" } }], ...over,
});

test("canApprove exige la lista exacta de herramientas peligrosas", () => {
  assert.equal(canApprove(plan(), []), false);
  assert.equal(canApprove(plan(), ["a:Bash"]), false);
  assert.equal(canApprove(plan(), ["a:Edit", "a:Bash"]), true);
  assert.equal(canApprove(plan(), ["a:Edit", "a:Bash", "a:Otra"]), false);
});
test("un plan en cuarentena nunca se aprueba", () => {
  assert.equal(canApprove(plan({ status: "quarantined", approvals_required: { dangerous_tools: [] } }), []), false);
});
test("executables lista el 100 % de comandos, MCP y hooks, literales", () => {
  const e = executables(plan());
  assert.deepEqual(e.map((x) => x.kind), ["command", "mcp", "hook"]);
  assert.equal(e[1].text, "s: npx -y pkg@1.0.0");
});
test("requestedTools, dangerousTools y tokenSummary", () => {
  assert.equal(requestedTools(plan()).filter((x) => x.cls === "danger").length, 2);
  assert.deepEqual(dangerousTools(plan()), ["a:Bash", "a:Edit"]);
  assert.deepEqual(tokenSummary(plan()), { always: null, onDemand: 120 });
});
