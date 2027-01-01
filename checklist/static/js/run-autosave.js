// Run page: answers, remarks and the run name are saved on their own (issue #67).
//
// Only what changed is sent, so two people can fill in the same run without
// overwriting each other. Without this script "Save progress" works as always.
;(() => {
  "use strict"

  const form = document.getElementById("runForm")
  const status = document.getElementById("saveStatus")
  let queue = Promise.resolve()
  let sending = new Map() // field name -> value on its way
  let timer = 0
  let leaving = false // completing the run or changing the language

  const fields = () => [...form.elements].filter((f) => f.matches("textarea, input[type=text], input[type=radio]"))
  const isChanged = (f) => (f.type === "radio" ? f.checked !== f.defaultChecked : f.value !== f.defaultValue)
  const isEmpty = (f) => f.required && !f.value.trim()
  const unsaved = () => fields().filter(isChanged)
  const isBusy = () => sending.size || unsaved().length

  function show(text, isError = false) {
    if (status.textContent !== text) status.textContent = text
    status.classList.toggle("is-error", isError)
  }

  // Every request of this form, also "Complete run", carries only what changed.
  form.addEventListener("formdata", (e) => {
    const changed = new Set(unsaved().filter((f) => !isEmpty(f)).map((f) => f.name))
    fields().forEach((f) => changed.has(f.name) || e.formData.delete(f.name))
  })

  async function post(body) {
    // keepalive: the request finishes even if the page is closed meanwhile (64 KB at most).
    const keepalive = body.toString().length < 60000
    // Not form.action: the buttons are named "action" and hide it.
    const response = await fetch(form.getAttribute("action"), { method: "POST", body, keepalive })
    const page = new DOMParser().parseFromString(await response.text(), "text/html")
    if (!response.ok || !page.getElementById("runForm")) { // for example, the login page
      const shown = { 403: status.dataset.locked, 404: status.dataset.gone }[response.status]
      throw Object.assign(new Error(`HTTP ${response.status}`), { shown })
    }
    const problem = page.querySelector(".cl-page .alert-danger")
    if (problem) throw Object.assign(new Error("rejected"), { shown: problem.textContent.trim() })
    return page
  }

  // What was sent is now the saved value.
  function settle(sent) {
    fields().forEach((f) => {
      if (!sent.has(f.name)) return
      if (f.type === "radio") f.defaultChecked = f.value === sent.get(f.name)
      else f.defaultValue = sent.get(f.name)
    })
  }

  // Counters, row colors and what other people answered. Never touches unsaved text.
  function sync(page) {
    const changed = new Set(unsaved().map((f) => f.name))
    fields().forEach((f) => {
      const fresh = page.getElementById(f.id)
      if (!fresh || changed.has(f.name) || f === document.activeElement) return
      if (f.type === "radio") f.checked = f.defaultChecked = fresh.defaultChecked
      else if (f.value !== fresh.defaultValue) f.value = f.defaultValue = fresh.defaultValue
    })
    form.querySelectorAll("tr[id]").forEach((row) => {
      const fresh = page.getElementById(row.id)
      if (fresh) row.className = fresh.className
    })
    document.querySelectorAll("#runStats [data-count]").forEach((count) => {
      const fresh = page.querySelector(`#runStats [data-count="${count.dataset.count}"]`)
      if (fresh) count.textContent = fresh.textContent
    })
    document.title = page.title
  }

  async function send() {
    const empty = unsaved().find(isEmpty)
    if (empty) empty.classList.add("is-invalid")
    const body = new URLSearchParams(new FormData(form))
    const sent = new Map(body)
    sent.delete("csrfmiddlewaretoken")
    try {
      if (sent.size) {
        sending = sent
        show(status.dataset.saving)
        const page = await post(body)
        settle(sent)
        sync(page)
      }
    } catch (error) {
      console.error("run-autosave:", error)
      show(error.shown || status.dataset.failed, true)
      return false
    } finally {
      sending = new Map()
    }
    if (empty) show(status.dataset.empty, true)
    else show(unsaved().length ? status.dataset.saving : status.dataset.saved)
    return !empty
  }

  // One request at a time, so an old one can never undo a newer one.
  function save() {
    clearTimeout(timer)
    queue = queue.then(send)
    return queue
  }

  // ── Events ────────────────────────────────────────────────────────────────

  document.addEventListener("input", (e) => {
    if (e.target.form !== form) return
    e.target.classList.remove("is-invalid")
    show(status.dataset.saving)
    clearTimeout(timer)
    timer = setTimeout(save, 1000)
  })

  document.addEventListener("change", (e) => {
    if (e.target.form === form) save()
  })

  // A phone can close a page in the background without asking.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && unsaved().length) save()
  })

  window.addEventListener("online", () => {
    if (unsaved().length) save()
  })

  document.addEventListener("submit", (e) => {
    if (e.target.hasAttribute("data-language-form")) {
      leaving = true // language-draft.js keeps the text
    } else if (e.target !== form) {
      if (!isBusy()) return
      e.preventDefault()
      save().then(() => e.target.submit())
    } else if (!leaving) {
      e.preventDefault()
      const button = e.submitter
      save().then((saved) => {
        if (!saved || !button || button.value !== "complete") return
        leaving = true
        // Later: the browser ignores a submit started while it handles this one.
        setTimeout(() => form.requestSubmit(button))
      })
    }
  })

  // Going to another page waits for what is being saved, so it shows there.
  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[href]")
    if (!link || link.target || link.getAttribute("href").startsWith("#")) return
    if (e.ctrlKey || e.metaKey || e.shiftKey || !isBusy()) return
    e.preventDefault()
    save().then(() => (location.href = link.href))
  })

  window.addEventListener("pageshow", () => (leaving = false))

  window.addEventListener("beforeunload", (e) => {
    const pending = unsaved().some((f) => (f.type !== "radio" || f.checked) && sending.get(f.name) !== f.value)
    if (pending && !leaving) e.preventDefault()
  })
})()
