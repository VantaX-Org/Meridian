#!/usr/bin/env node
/**
 * Writes docs/academy/tours.json, the recording script of the Academy course videos: one tour per module, built from
 * the course files in docs/academy/courses (objectives, task, persona) and the screens listed in ROUTES below.
 * Each tour is a title card, a context step, 3 to 6 walk steps, and a recap card that ends "Now try it".
 * The runner e2e/guided-tours-v2.spec.ts reads it with TOURS_FILE=docs/academy/tours.json.
 *
 *   node scripts/academy-tours.mjs
 */
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const O = "/o/ecc-production/material-master";
const R = `${O}/records/000000000010004711`;
const RUN = "d3229ded-0708-4967-9dfb-1b7f4fada953";
const PREV = "b0500000-0000-4000-8000-000000000005";
const SYS = "/s/a1b2c3d4-0001-4000-8000-000000000001";
const CUST = "/o/ecc-production/sd-customer-master";

/** Per course: the fixture persona (and role) the video is recorded as, and its label. */
const PERSONA = {
  "MER-101": ["persona=steward", "Demo Steward"], "MER-102": ["persona=steward", "Demo Steward"],
  "VWR-110": ["persona=viewer", "Demo Viewer"], "STW-201": ["persona=steward", "Demo Steward"],
  "STW-202": ["persona=steward", "Demo Steward"], "STW-203": ["persona=steward", "Demo Steward"],
  "ENH-210": ["persona=steward&role=data_enhancer", "Demo Enhancer"], "CAP-220": ["persona=steward&role=data_capturer", "Demo Capturer"],
  "OWN-230": ["persona=owner", "Demo Owner"], "LEAD-240": ["persona=lead", "Demo Lead"],
  "ANA-250": ["persona=analyst", "Demo Analyst"], "PRO-260": ["persona=process", "Demo Process Owner"],
  "BAS-270": ["persona=basis", "Demo Basis"], "AUD-280": ["persona=auditor", "Demo Auditor"],
  "ADM-290": ["persona=admin", "Demo Admin"], "ADM-291": ["persona=admin", "Demo Admin"],
  "MIG-300": ["persona=lead", "Demo Lead"], "OBJ-310": ["persona=steward", "Demo Steward"],
};

/** Per module: the screens its walk steps visit, in order. The first is the screen of the lesson task. */
const ROUTES = {
  "mer-101-01": ["/", `${O}`], "mer-101-02": ["/insights/score", `${O}/rules`], "mer-101-03": ["/", "/runs"],
  "mer-101-04": [`${O}/analysis?rules.f.state=failing`, `${O}/rules`], "mer-101-05": [`${O}/rules?open=rule%3AMM142`, "/insights/aletheia"],
  "mer-101-06": ["/me/notifications", "/?open=help"],
  "mer-102-01": ["/o", "/people/assignments"], "mer-102-02": ["/o/ecc-production/hcm", "/people/assignments"],
  "mer-102-03": ["/reports", "/approvals"], "mer-102-04": ["/approvals", "/reports"],
  "vwr-110-01": [`${O}/trend`, "/"], "vwr-110-02": ["/reports", "/"], "vwr-110-03": ["/insights/value", "/insights/score"],
  "stw-201-01": ["/work?open=triage", "/work/queues"], "stw-201-02": [R, `${O}/fixes`], "stw-201-03": [`${O}/clean`, `${O}/fixes`],
  "stw-201-04": [`${O}/fixes`, R], "stw-201-05": [`${O}/fixes`, "/approvals"], "stw-201-06": [`/run/${PREV}/vs/${RUN}`, `${O}/trend`],
  "stw-201-07": ["/work?open=exceptions", "/work/exceptions"],
  "stw-202-01": [`${O}/rules`, `${O}/rules?open=rule%3AMM142`], "stw-202-02": ["/rules/dry-run", `${O}/rules`], "stw-202-03": ["/rules/promotion", "/rules/dry-run"],
  "stw-202-04": [`${O}/rules`, "/setup/scoring"], "stw-202-05": ["/rules", `${O}/rules`],
  "stw-203-01": ["/mdm/match", "/mdm/match-rules"], "stw-203-02": ["/mdm/match-rules", "/mdm/match"], "stw-203-03": ["/mdm/survivorship", `${O}/golden`],
  "stw-203-04": ["/mdm/golden", `${O}/golden`], "stw-203-05": ["/mdm/reference", `${O}/glossary`],
  "enh-210-01": ["/work", `${O}/fixes`], "enh-210-02": [R, `${O}/fixes`], "enh-210-03": [`${O}/fixes`, "/work"],
  "enh-210-04": [`${O}/clean`, `${O}/fixes`], "enh-210-05": ["/work/requests", "/work"],
  "cap-220-01": ["/requests", "/requests/workflows"], "cap-220-02": ["/requests/new", "/requests"], "cap-220-03": ["/requests/new", "/requests"],
  "cap-220-04": ["/requests/req-1", "/requests/analytics"],
  "own-230-01": ["/approvals", "/work?filter=approvals"], "own-230-02": ["/approvals", "/work?open=batch%3AB-241"],
  "own-230-03": ["/approvals", "/people?open=delegations"], "own-230-04": ["/approvals", "/work?filter=exceptions"],
  "own-230-05": [`/run/${RUN}/agreement`, "/approvals"],
  "lead-240-01": ["/insights/forecast", "/"], "lead-240-02": ["/people/stewardship", "/people"], "lead-240-03": ["/load/waves/wave-1", "/load/plan"],
  "lead-240-04": [`${O}/readiness`, "/load/go-live"], "lead-240-05": ["/people/digests", "/reports"], "lead-240-06": ["/monitor/controls", "/people?open=contracts"],
  "ana-250-01": [`${O}/profile`, `${O}/analysis`], "ana-250-02": [`${O}/analysis`, `${O}/profile`], "ana-250-03": [`/run/${PREV}/vs/${RUN}`, `${O}/trend`],
  "ana-250-04": [`${O}/lineage`, "/catalogue"], "ana-250-05": ["/work/analytics", "/reports"],
  "pro-260-01": ["/mdm/processes", `${O}/processes`], "pro-260-02": ["/mdm/processes", `${O}/processes`], "pro-260-03": [`${O}/processes`, "/mdm/processes"],
  "pro-260-04": [`${O}/processes/design`, `${O}/processes`], "pro-260-05": [`${O}/processes`, "/reports"],
  "bas-270-01": ["/s", SYS], "bas-270-02": [`${O}/source-config`, SYS], "bas-270-03": ["/runs", `${SYS}?tab=extractions`],
  "bas-270-04": ["/status", "/runs"], "bas-270-05": ["/load/runs", SYS], "bas-270-06": ["/status", "/runs"],
  "aud-280-01": ["/admin/audit", "/approvals"], "aud-280-02": [R, "/admin/audit"], "aud-280-03": [`/run/${RUN}/agreement`, "/approvals"],
  "aud-280-04": ["/insights/score", `${O}/rules`], "aud-280-05": ["/admin/academy", "/learn/certificates"],
  "adm-290-01": ["/admin/users", "/admin/roles"], "adm-290-02": ["/people/assignments", "/people"], "adm-290-03": ["/people/stewardship", "/people/stewardship"],
  "adm-290-04": ["/admin/adoption", "/learn"], "adm-290-05": ["/admin/academy", "/admin/audit"],
  "adm-291-01": ["/admin/licence", "/admin/settings"], "adm-291-02": ["/setup/scoring", "/admin/settings"], "adm-291-03": ["/people/digests", "/people/digests"],
  "adm-291-04": ["/admin/settings", "/insights/aletheia"], "adm-291-05": ["/admin/system", "/admin/runs"], "adm-291-06": ["/admin/system", "/admin/runs"],
  "mig-300-01": ["/load/plan", "/load"], "mig-300-02": ["/load/maps", "/load/templates"], "mig-300-03": ["/load/move", "/load/maps"],
  "mig-300-04": ["/load/compare", "/load/runs"], "mig-300-05": ["/load/go-live", "/load/waves/wave-1"],
  "obj-310-01": [`${O}/rules`, `${O}/analysis`], "obj-310-02": [CUST, "/o/ecc-production/business-partner"], "obj-310-03": ["/o/ecc-production/hcm", "/people/assignments"],
  "obj-310-04": [`${O}/extensions`, `${O}/analysis`],
};

/** Where each walk step points on its screen, in turn: the page heading first, then controls that exist on every screen. */
const POINTS = [
  { role: "heading", nth: 0 }, { role: "button", nth: 1 }, { role: "link", nth: 1 },
  { role: "button", nth: 2 }, { role: "heading", nth: 0 }, { role: "link", nth: 2 },
];

const clip = (s) => (s.length <= 110 ? s : `${s.slice(0, 107).replace(/\s+\S*$/, "")}...`);
const tours = [];
for (const f of readdirSync(path.join(root, "docs/academy/courses")).sort()) {
  const course = JSON.parse(readFileSync(path.join(root, "docs/academy/courses", f), "utf8"));
  const [params, who] = PERSONA[course.code];
  course.modules.forEach((m, mi) => {
    const routes = ROUTES[m.key];
    if (!routes) throw new Error(`no routes for ${m.key}`);
    const walk = [...m.objectives, m.task.instruction].slice(0, 6);
    const dwell = Math.min(30_000, Math.round((150_000 - 38_000) / walk.length / 1000) * 1000);
    const instr = m.task.instruction.replace(/\.$/, "");
    const steps = [
      { caption: clip(`${m.title}. Lesson ${mi + 1} of ${course.modules.length} in ${course.code}.`), go: routes[0], card: { kicker: `${course.code}, lesson ${mi + 1}`, title: m.title, lines: [`Recorded as ${who}`] }, hold_ms: 10_000 },
      { caption: clip(`Work as ${who} and follow each step on the screen.`), point: POINTS[0], hold_ms: 16_000 },
    ];
    let at = 0;
    walk.forEach((cap, i) => {
      const step = { caption: clip(cap) };
      const want = Math.min(Math.floor((i * routes.length) / walk.length), routes.length - 1);
      if (want !== at) { step.go = routes[want]; at = want; }
      step.point = POINTS[i % POINTS.length];
      step.hold_ms = dwell;
      steps.push(step);
    });
    steps.push({ caption: clip(`Now try it: ${instr}.`), card: { kicker: "Recap", title: "Now try it", lines: m.objectives.slice(0, 3).concat(`Your task: ${instr}.`) }, hold_ms: 12_000 });
    tours.push({ video: m.video_key, chapter: m.key, params, steps });
  });
}
const about = "The recording script of the Academy course videos: one tour per module, generated by scripts/academy-tours.mjs from docs/academy/courses. Run with TOURS_FILE=docs/academy/tours.json. Every video opens with a title card and ends with a recap card; its captions are the video's subtitle track.";
writeFileSync(path.join(root, "docs/academy/tours.json"), `${JSON.stringify({ about, tours }, null, 1)}\n`);
console.log(`${tours.length} tours`);
