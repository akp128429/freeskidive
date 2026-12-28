import groups from "./checks.js";

const titles = [
  "Confirm target hardware",
  "Verify DMG integrity",
  "Install and launch offline",
  "Check safe defaults",
  "Review permission states",
  "Test screen reading and input",
  "Check voice and automation access",
  "Revoke file access",
  "Verify control and denial",
  "Run a multi-step Chrome task",
  "Check sensitive actions",
  "Test voice approval",
  "Verify emergency stop",
  "Measure offline Qwen performance",
  "Check model compatibility and downloads",
  "Test cloud providers",
  "Verify shutdown and restart",
];
const statuses = ["Not run", "Pass", "Fail", "Blocked"];
const icons = ["Circle", "CircleCheck", "CircleX", "CircleMinus"];
const labels = ["Not run", "Passed", "Failed", "Blocked"];
const icon = (name, cls = "") =>
  `<svg aria-hidden="true" class="${cls}"><use href="icons.svg#${name}"/></svg>`;
const form = document.querySelector("form");
const rows = [];
const sections = groups.map(([heading, ...checks], index) => {
  const section = document.createElement("details");
  section.className = "card section";
  section.open = !index;
  section.innerHTML = `<summary><span class="number">0${index + 1}</span><h2>${heading.split(" —")[0]}</h2><span class="subtotal"></span>${icon("ChevronDown", "arrow")}</summary>`;
  checks.forEach((description, position) => {
    const title = titles[rows.length];
    const row = document.createElement("article");
    const id = `note-${rows.length}`;
    row.innerHTML = `<div class="copy"><h3>${title}</h3><p>${index === 0 && !position ? "Start only with a verified build. " : ""}${description}</p></div>
      <div class="actions"><div class="picker"><select aria-label="Result: ${title}">${statuses.map((s) => `<option>${s}</option>`).join("")}</select>${icon("ChevronDown")}</div>
      <button type="button" aria-expanded="false" aria-controls="${id}" title="Evidence and notes" aria-label="Evidence: ${title}">${icon("MessageSquarePlus")}</button></div>
      <textarea hidden id="${id}" aria-label="Notes: ${title}" placeholder="Record evidence or notes…"></textarea>`;
    const note = row.querySelector("textarea");
    const toggle = row.querySelector("button");
    toggle.onclick = () => {
      note.hidden = !note.hidden;
      toggle.setAttribute("aria-expanded", String(!note.hidden));
      if (!note.hidden) note.focus();
    };
    note.oninput = () => toggle.classList.toggle("filled", !!note.value.trim());
    section.append(row);
    rows.push(row);
  });
  document.querySelector("#sections").append(section);
  return section;
});
function update() {
  const counts = [0, 0, 0, 0];
  for (const section of sections) {
    const controls = section.querySelectorAll("select");
    let recorded = 0;
    controls.forEach((select) => {
      const index = select.selectedIndex;
      counts[index]++;
      if (index) recorded++;
      select.parentElement.dataset.status = index;
    });
    section.querySelector(".subtotal").textContent =
      `${recorded} / ${controls.length}`;
  }
  const done = rows.length - counts[0];
  document.querySelector("progress").value = done;
  document.querySelector("#percent").textContent =
    `${Math.round((100 * done) / rows.length)}%`;
  document.querySelector("#total").textContent =
    `${done} of ${rows.length} checks`;
  document.querySelector("#counts").innerHTML = [1, 2, 3, 0]
    .map(
      (i) =>
        `<div data-status="${i}">${icon(icons[i])}${labels[i]}<b>${counts[i]}</b></div>`,
    )
    .join("");
}
form.onchange = update;
form.onsubmit = (event) => event.preventDefault();
update();
const dirty = () =>
  rows.some(
    (row) =>
      row.querySelector("select").selectedIndex ||
      row.querySelector("textarea").value,
  ) || [...new FormData(form).values()].some(Boolean);
window.onbeforeunload = (event) => {
  if (dirty()) {
    event.preventDefault();
    event.returnValue = "";
  }
};
document.querySelector("#reset").onclick = () => {
  if (dirty() && !confirm("Clear all results, notes and run details?")) return;
  form.reset();
  form.querySelectorAll("textarea").forEach((note) => {
    note.hidden = true;
    note.oninput();
  });
  form
    .querySelectorAll("button")
    .forEach((btn) => btn.setAttribute("aria-expanded", "false"));
  update();
};
document.querySelector("#export").onclick = () => {
  const lines = [
    "Freefall · Intel Monterey manual verification",
    document.querySelector("#total").textContent + " recorded",
    "Do not release with unresolved failures.",
    ...Array.from(
      new FormData(form),
      ([key, value]) => `${key}: ${value || "—"}`,
    ),
  ];
  sections.forEach((section) => {
    lines.push("", section.querySelector("h2").textContent);
    section
      .querySelectorAll("article")
      .forEach((row) =>
        lines.push(
          "",
          `[${row.querySelector("select").value}] ${row.querySelector("h3").textContent}`,
          row.querySelector("p").textContent,
          `Evidence: ${row.querySelector("textarea").value || "—"}`,
        ),
      );
  });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }),
  );
  link.download = "Freefall-Monterey-report.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
};
