// Changing the language reloads the page. Keep what the user typed but has not
// saved in sessionStorage during that reload, and put it back once (issue #61).
// Never stored: passwords, files, hidden fields and forms inside a dialog.
;(function () {
  "use strict"

  var KEY = "dragtask:language-draft"
  var SKIP = ["hidden", "password", "file", "submit", "button", "reset", "image"]

  // Rows of the checklist editor have no action of their own, so they are told
  // apart by the URL of their first button, which carries the id of the row.
  function formKey(form) {
    var button = form.querySelector("[formaction]")
    return (
      form.id ||
      form.getAttribute("action") ||
      (button && button.getAttribute("formaction")) ||
      "form"
    )
  }

  // Calls fn(key, field) for every field worth keeping. Repeated keys are numbered.
  function eachField(fn) {
    var seen = {}
    function unique(key) {
      seen[key] = (seen[key] || 0) + 1
      return key + "#" + seen[key]
    }
    Array.prototype.forEach.call(document.forms, function (form) {
      if (form.method !== "post") return
      if (form.hasAttribute("data-language-form")) return
      if (form.closest('.modal, [role="dialog"]')) return
      var key = unique(formKey(form))
      Array.prototype.forEach.call(form.elements, function (field) {
        if (!field.name || !("value" in field) || SKIP.indexOf(field.type) !== -1) return
        if (field.hasAttribute("data-autosubmit")) return
        fn(unique(key + "|" + field.name), field)
      })
    })
  }

  function isToggle(field) {
    return field.type === "checkbox" || field.type === "radio"
  }

  function isChanged(field) {
    if (isToggle(field)) return field.checked !== field.defaultChecked
    if (field.options) {
      return Array.prototype.some.call(field.options, function (option) {
        return option.selected !== option.defaultSelected
      })
    }
    return field.value !== field.defaultValue
  }

  function save() {
    var fields = {}
    eachField(function (key, field) {
      fields[key] = {
        value: isToggle(field) ? field.checked : field.value,
        changed: isChanged(field),
      }
    })
    sessionStorage.setItem(KEY, JSON.stringify({ path: location.pathname, fields: fields }))
  }

  function restore() {
    var raw = sessionStorage.getItem(KEY)
    if (!raw) return
    sessionStorage.removeItem(KEY)
    var draft = JSON.parse(raw)
    if (draft.path !== location.pathname) return
    eachField(function (key, field) {
      var saved = draft.fields[key]
      if (!saved) return
      if (isToggle(field)) {
        if (!saved.changed || field.checked === saved.value) return
        field.checked = saved.value
      } else {
        // Unchanged fields matter only when the page showed a rejected form: the
        // server had filled them in and the reload brings them back empty.
        if (field.value === saved.value || (!saved.changed && field.value !== "")) return
        if (field._flatpickr) field._flatpickr.setDate(saved.value, true)
        else field.value = saved.value
      }
      // Let previews and counters that listen to the field catch up.
      field.dispatchEvent(new Event("input", { bubbles: true }))
      field.dispatchEvent(new Event("change", { bubbles: true }))
    })
  }

  // Storage can be blocked by the browser; the language must still change.
  function quietly(fn) {
    try {
      fn()
    } catch (error) {
      console.warn("language-draft:", error)
    }
  }

  document.addEventListener("submit", function (e) {
    if (e.target.hasAttribute("data-language-form")) quietly(save)
  })

  // After the DOMContentLoaded handlers of the page, so its widgets exist.
  document.addEventListener("DOMContentLoaded", function () {
    setTimeout(function () {
      quietly(restore)
    }, 0)
  })
})()
