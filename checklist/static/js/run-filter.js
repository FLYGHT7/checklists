// Run page: the counters at the top show only the questions with that result (issue #37).
;(() => {
  "use strict"

  const buttons = [...document.querySelectorAll("#runStats [data-filter]")]
  const table = document.querySelector(".cl-run-table")

  // While the run is being filled in, the answer on screen counts, saved or not.
  function resultOf(row) {
    if (!row.querySelector("input[type=radio]")) return row.dataset.result
    const checked = row.querySelector("input[type=radio]:checked")
    return checked ? checked.value : "pending"
  }

  // Only runs on a click, so a question does not disappear while someone answers it.
  function filter(result) {
    buttons.forEach((b) => b.setAttribute("aria-pressed", b.dataset.filter === result))
    table.querySelectorAll("tbody[data-section]").forEach((section) => {
      const rows = [...section.querySelectorAll(".cl-item")]
      rows.forEach((row) => (row.hidden = result !== "total" && resultOf(row) !== result))
      section.hidden = rows.every((row) => row.hidden)
    })
    document.getElementById("filterEmpty").hidden = Boolean(table.querySelector(".cl-item:not([hidden])"))
  }

  buttons.forEach((b) => b.addEventListener("click", () => filter(b.dataset.filter)))
})()
