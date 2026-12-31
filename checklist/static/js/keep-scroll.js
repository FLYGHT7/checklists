// The form editor posts and comes back to itself after most changes. Return to
// the same place, and to the button that was used, instead of the top (issue #63).
;(() => {
  "use strict"

  const KEY = "dragtask:scroll"
  let used = null

  const name = (button) => `${button.className}|${JSON.stringify(button.dataset)}`

  document.addEventListener("click", (e) => {
    const button = e.target.closest("button")
    if (button && !button.closest(".modal")) used = name(button)
  })

  window.addEventListener("pagehide", () => {
    try {
      sessionStorage.setItem(KEY, JSON.stringify({ path: location.pathname, y: scrollY, used }))
    } catch {} // Storage can be blocked: the page just opens at the top.
  })

  document.addEventListener("DOMContentLoaded", () => {
    let last = null
    try {
      last = JSON.parse(sessionStorage.getItem(KEY))
      sessionStorage.removeItem(KEY)
    } catch {}
    const cameFrom = document.referrer && new URL(document.referrer).pathname
    if (!last || last.path !== location.pathname || cameFrom !== location.pathname) return
    const button = [...document.querySelectorAll("button")].find((b) => name(b) === last.used)
    if (button) button.focus({ preventScroll: true })
    window.scrollTo({ top: last.y, behavior: "instant" })
  })
})()
