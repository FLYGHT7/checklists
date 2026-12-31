// Checklist editor. Every change is saved on its own and the page never reloads,
// so no text is lost (issue #73) and the place is kept (issue #63).
//
// Without this script every form still works by posting and reloading the page.
// Each request returns the whole editor; sync() copies from it only what changed.
;(() => {
  "use strict"

  const editor = document.getElementById("checklistEditor")
  const status = document.getElementById("saveStatus")
  const sending = new Set() // forms whose text is on its way
  const failed = new Map() // form -> why its text could not be saved
  let queue = Promise.resolve()

  const all = (selector, root = editor) => [...root.querySelectorAll(selector)]
  const fields = (form) => [...form.elements].filter((f) => f.matches("input:not([type=hidden]), textarea"))
  const isChanged = (form) => fields(form).some((f) => f.value !== f.defaultValue)
  const unsaved = () => all("form[data-autosave]").filter(isChanged)
  const rows = (list) => all(":scope > [data-row]", list)

  function show(text, isError = false) {
    status.textContent = text
    status.classList.toggle("is-error", isError)
  }

  // Never say "saved" while the text of some row is not.
  function done() {
    failed.forEach((text, form) => {
      if (!form.isConnected || !isChanged(form)) failed.delete(form)
    })
    const [problem] = failed.values()
    show(problem || status.dataset.saved, Boolean(problem))
  }

  // Requests run one after another, so an old one can never undo a newer one.
  function enqueue(task) {
    queue = queue.then(task).catch((error) => {
      console.error("checklist-editor:", error)
      show(error.shown || status.dataset.failed, true)
    })
    return queue
  }

  async function post(url, body) {
    show(status.dataset.saving)
    // keepalive: the request finishes even if the page is closed meanwhile.
    const response = await fetch(url, { method: "POST", body, keepalive: true })
    const page = new DOMParser().parseFromString(await response.text(), "text/html")
    const fresh = page.getElementById("checklistEditor")
    if (!response.ok || !fresh) { // no editor in the page: for example, the login page
      const shown = response.status === 404 ? status.dataset.gone : status.dataset.failed
      throw Object.assign(new Error(`HTTP ${response.status}`), { shown })
    }
    const problem = page.querySelector(".cl-page .alert-danger, .cl-page .text-danger")
    if (problem) throw Object.assign(new Error("rejected"), { shown: problem.textContent.trim() })
    return fresh
  }

  // ── Saving ────────────────────────────────────────────────────────────────

  async function saveForm(form) {
    if (!isChanged(form)) return
    const empty = fields(form).find((f) => f.required && !f.value.trim())
    if (empty) {
      empty.classList.add("is-invalid")
      throw Object.assign(new Error("empty"), { shown: status.dataset.empty })
    }
    const sent = fields(form).map((f) => [f, f.value])
    const button = form.querySelector("[formaction]")
    sending.add(form)
    try {
      await post(button ? button.formAction : form.action, new FormData(form))
      sent.forEach(([field, value]) => {
        field.defaultValue = value
        field.classList.remove("is-invalid")
      })
      failed.delete(form)
    } finally {
      sending.delete(form)
    }
  }

  // Saves every changed row. One that fails does not stop the others.
  const saveAll = (except) =>
    enqueue(async () => {
      for (const form of unsaved()) {
        if (except && except.contains(form)) continue
        await saveForm(form).catch((error) => failed.set(form, error.shown || status.dataset.failed))
      }
      done()
    })

  // ── Adding, deleting and moving ───────────────────────────────────────────

  function sync(fresh, deleted) {
    const find = (key) => editor.querySelector(`[data-row="${key}"]`)
    const inFresh = (row) => fresh.querySelector(`[data-row="${row.dataset.row}"]`)
    all("[data-list]", fresh).forEach((freshList) => {
      const list = editor.querySelector(`[data-list="${freshList.dataset.list}"]`)
      let next = list.firstElementChild
      rows(freshList).forEach((freshRow) => {
        while (next && !inFresh(next)) next = next.nextElementSibling
        const row = find(freshRow.dataset.row) || document.importNode(freshRow, true)
        if (row === next) next = row.nextElementSibling
        else list.insertBefore(row, next)
      })
    })
    all("[data-row]").forEach((row) => {
      if (inFresh(row)) return
      // Deleted by someone else: keep it while it holds text that is not saved.
      if (row !== deleted && [row, ...all("form", row)].some((f) => f.matches("form") && isChanged(f))) return
      row.remove()
    })
    renumber()
  }

  function renumber() {
    rows(editor.querySelector('[data-list="sections"]')).forEach((section, s) => {
      section.querySelector(".cl-section-num").textContent = `${s + 1}.`
      all(".cl-num", section).forEach((number, i) => (number.textContent = `${s + 1}.${i + 1}`))
    })
  }

  const add = (form) =>
    enqueue(async () => {
      const [field] = fields(form)
      const text = field.value
      sync(await post(form.action, new FormData(form)))
      if (field.value === text) field.value = ""
      field.focus()
      done()
    })

  const remove = (button) =>
    enqueue(async () => {
      const row = button.closest("[data-row]")
      const near = row.nextElementSibling || row.previousElementSibling || row.parentElement.nextElementSibling
      const hadFocus = row.contains(document.activeElement)
      sync(await post(button.formAction, new FormData(button.form)), row)
      if (hadFocus && near) near.querySelector("input:not([type=hidden]), textarea").focus()
      done()
    })

  const move = (button) =>
    enqueue(async () => {
      sync(await post(button.formAction, new FormData(button.form)))
      button.focus()
      done()
    })

  // ── Events ────────────────────────────────────────────────────────────────

  editor.addEventListener("change", (e) => {
    if (e.target.form && e.target.form.matches("[data-autosave]")) saveAll()
  })

  editor.addEventListener("input", (e) => e.target.classList.remove("is-invalid"))

  editor.addEventListener("submit", (e) => {
    e.preventDefault()
    const form = e.target
    const button = e.submitter
    if (!form.matches("[data-autosave]")) {
      saveAll()
      add(form)
    } else if (button && button.formNoValidate) {
      saveAll(button.closest("[data-row]"))
      remove(button)
    } else if (button && button.formAction.includes("/move/")) {
      saveAll()
      move(button)
    } else {
      saveAll()
    }
  })

  // Going to another page waits for what is being saved, so it shows there.
  const isBusy = () => sending.size || unsaved().length

  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[href]")
    if (!link || link.target || link.getAttribute("href").startsWith("#")) return
    if (e.ctrlKey || e.metaKey || e.shiftKey || !isBusy()) return
    e.preventDefault()
    saveAll().then(() => (location.href = link.href))
  })

  let changingLanguage = false // language-draft.js keeps the text in that case
  document.addEventListener("submit", (e) => {
    if (e.target.hasAttribute("data-language-form")) changingLanguage = true
    else if (!editor.contains(e.target) && isBusy()) {
      e.preventDefault()
      saveAll().then(() => e.target.submit())
    }
  })

  window.addEventListener("beforeunload", (e) => {
    const pending = all("form").some((form) => isChanged(form) && !sending.has(form))
    if (pending && !changingLanguage) e.preventDefault()
  })
})()
