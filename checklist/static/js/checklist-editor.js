// Checklist editor. Every change is saved on its own and the page never reloads,
// so no text is lost (issue #73) and the place is kept (issue #63). Rows are moved
// by dragging or with the arrow keys, also to another section (issues #30 and #32).
//
// Without this script every form still works by posting and reloading the page.
// Each request returns the whole editor; sync() copies from it only what changed.
;(() => {
  "use strict"

  const editor = document.getElementById("checklistEditor")
  const status = document.getElementById("saveStatus")
  const sending = new Set() // forms whose text is on its way
  const failed = new Map() // form -> why its text could not be saved
  const moves = [] // moves not confirmed yet, oldest first
  let queue = Promise.resolve()

  const all = (selector, root = editor) => [...root.querySelectorAll(selector)]
  const fields = (form) => [...form.elements].filter((f) => f.matches("input:not([type=hidden]), textarea"))
  const isEdited = (f) => (f.type === "checkbox" ? f.checked !== f.defaultChecked : f.value !== f.defaultValue)
  const isChanged = (form) => fields(form).some(isEdited)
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
    const sent = fields(form).map((f) => [f, f.value, f.checked])
    const button = form.querySelector("[formaction]")
    sending.add(form)
    try {
      await post(button ? button.formAction : form.action, new FormData(form))
      sent.forEach(([field, value, checked]) => {
        field.defaultValue = value
        field.defaultChecked = checked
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
    // A row on its way to another place stays there until the server confirms it.
    const settled = !moves.length && !(window.Sortable && window.Sortable.active)
    const find = (key) => editor.querySelector(`[data-row="${key}"]`)
    const inFresh = (row) => fresh.querySelector(`[data-row="${row.dataset.row}"]`)
    all("[data-list]", fresh).forEach((freshList) => {
      const list = editor.querySelector(`[data-list="${freshList.dataset.list}"]`)
      let next = list.firstElementChild
      rows(freshList).forEach((freshRow) => {
        while (next && !inFresh(next)) next = next.nextElementSibling
        const known = find(freshRow.dataset.row)
        const row = known || document.importNode(freshRow, true)
        if (row === next || (known && !settled)) next = row.parentElement === list ? row.nextElementSibling : next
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
    makeSortable()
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

  // The row is already in its new place; `from` says where it was.
  function move(row, from) {
    const step = { row, from }
    moves.push(step)
    renumber()
    const list = row.parentElement
    const handle = row.querySelector(".cl-handle")
    const body = new FormData()
    body.set("csrfmiddlewaretoken", row.querySelector("[name=csrfmiddlewaretoken]").value)
    body.set("position", rows(list).indexOf(row))
    if (list.dataset.section) body.set("section", list.dataset.section)
    enqueue(async () => {
      if (!moves.includes(step)) return // undone by an earlier failure
      try {
        const fresh = await post(handle.dataset.moveUrl, body)
        moves.shift()
        sync(fresh)
        done()
      } catch (error) {
        while (moves.length) {
          const { row, from } = moves.pop()
          from.list.insertBefore(row, from.next && from.next.parentElement === from.list ? from.next : null)
        }
        renumber()
        throw error
      }
    })
  }

  const place = (row) => ({ list: row.parentElement, next: row.nextElementSibling })

  function moveWithKeyboard(e) {
    const handle = e.target.closest(".cl-handle")
    if (!handle || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return
    e.preventDefault()
    const up = e.key === "ArrowUp"
    const row = handle.closest("[data-row]")
    const from = place(row)
    const sibling = up ? row.previousElementSibling : row.nextElementSibling
    if (sibling) {
      sibling[up ? "before" : "after"](row)
    } else {
      // First or last question: go on to the section next to it.
      const lists = all("[data-section]")
      const list = from.list.dataset.section && lists[lists.indexOf(from.list) + (up ? -1 : 1)]
      if (!list) return
      list[up ? "append" : "prepend"](row)
    }
    handle.focus()
    row.scrollIntoView({ block: "nearest" })
    move(row, from)
  }

  // While dragging, scroll the page when the pointer is near the top or the bottom.
  let pointerY = 0
  let scrolling = 0
  const followPointer = (e) => (pointerY = e.clientY)

  function edgeScroll(on) {
    clearInterval(scrolling)
    document.removeEventListener("pointermove", followPointer)
    if (!on) return
    pointerY = innerHeight / 2
    document.addEventListener("pointermove", followPointer)
    scrolling = setInterval(() => {
      if (pointerY < 130) window.scrollBy(0, -16) // the sticky header takes the first 70px
      else if (pointerY > innerHeight - 80) window.scrollBy(0, 16)
    }, 16)
  }

  function makeSortable() {
    if (!window.Sortable) return // The CDN is blocked: the arrow keys still work.
    all("[data-list]").forEach((list) => {
      if (window.Sortable.get(list)) return
      let from
      window.Sortable.create(list, {
        group: list.dataset.section ? "items" : list.dataset.list,
        handle: ".cl-handle",
        draggable: "[data-row]",
        // Native drag does not start on buttons in every browser.
        forceFallback: true,
        fallbackTolerance: 3,
        emptyInsertThreshold: 40, // an empty section is a small target
        animation: 150,
        scroll: false, // keeps scrolling after leaving the edge; see edgeScroll
        onChoose: (e) => (from = place(e.item)),
        onStart: () => edgeScroll(true),
        onEnd: (e) => {
          edgeScroll(false)
          if (e.from !== e.to || e.oldDraggableIndex !== e.newDraggableIndex) move(e.item, from)
        },
      })
    })
  }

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
    } else {
      saveAll()
    }
  })

  editor.addEventListener("keydown", moveWithKeyboard)

  // Going to another page waits for what is being saved, so it shows there.
  const isBusy = () => sending.size || moves.length || unsaved().length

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
    // One move is on its way (keepalive); the ones behind it would not be sent.
    if ((pending || moves.length > 1) && !changingLanguage) e.preventDefault()
  })

  makeSortable()
})()
