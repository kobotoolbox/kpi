// Behaviour shared by the legacy KoboCAT pages. Plain JS on purpose: these
// pages are unmaintained, so they must not depend on vendored libraries.

// kobo-branding.css hides the page chrome when KPI embeds a page in an iframe
document.body.classList.add(window.self === window.top ? 'not-in-iframe' : 'in-iframe')

// <button data-dialog-open="some-id"> opens <dialog id="some-id"> as a modal;
// [data-dialog-close] and clicks on the backdrop close it. Escape is native.
document.addEventListener('click', (event) => {
  const opener = event.target.closest('[data-dialog-open]')
  if (opener) {
    document.getElementById(opener.dataset.dialogOpen).showModal()
    return
  }
  const closer = event.target.closest('[data-dialog-close]')
  if (closer) {
    closer.closest('dialog').close()
    return
  }
  // The dialog's content fills its box, so only a backdrop click targets the dialog itself
  if (event.target instanceof HTMLDialogElement) {
    event.target.close()
  }
})
