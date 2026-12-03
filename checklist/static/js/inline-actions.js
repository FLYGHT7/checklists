// CSP-safe replacements for inline on*= handlers.
// The Content-Security-Policy uses a script nonce, so attributes such as
// onclick="..." are blocked. Templates use these data-* hooks instead:
//   data-confirm="Message"        ask before following a link / submitting
//   data-call="fnName"            call window.fnName() on click
//     data-arg="value"            ...as window.fnName("value")
//     data-pass-event             ...as window.fnName(event)
//   data-autosubmit               submit the element's form on change
;(function () {
  "use strict"

  // HTML-escape a value before interpolating it into innerHTML templates.
  window.escHtml = function (value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;")
  }

  document.addEventListener(
    "click",
    function (e) {
      var el = e.target.closest("[data-confirm]")
      if (el && !window.confirm(el.getAttribute("data-confirm"))) {
        e.preventDefault()
        e.stopImmediatePropagation()
      }
    },
    true,
  )

  document.addEventListener("click", function (e) {
    var el = e.target.closest("[data-call]")
    if (!el) return
    var fn = window[el.getAttribute("data-call")]
    if (typeof fn !== "function") return
    if (el.hasAttribute("data-pass-event")) fn.call(el, e)
    else if (el.hasAttribute("data-arg")) fn.call(el, el.getAttribute("data-arg"))
    else fn.call(el)
  })

  document.addEventListener("change", function (e) {
    var el = e.target.closest("[data-autosubmit]")
    if (el && el.form) el.form.submit()
  })
})()
