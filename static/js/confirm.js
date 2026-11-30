/* One confirmation window for the whole app (release 1.6, templates/includes/confirm_dialog.html).
   A button or a form with data-confirm="question" asks before it is sent. data-confirm-yes: the words of the
   "yes" button; data-confirm-danger: a red "yes". On a form, data-confirm-if-changed="field" only asks when that
   field was changed (its data-initial holds the old value). window.confirmAction(question, yes) gives the same
   window to a page's own script (the board). Without JavaScript, the action is sent at once: the server's rules
   are the same either way. */
(function () {
  var dialog = document.getElementById("confirm-dialog");
  if (!dialog || !window.tabler) return;
  var modal = tabler.Modal.getOrCreateInstance(dialog);
  var text = document.getElementById("confirm-text");
  var yes = document.getElementById("confirm-yes");
  var pending = null;

  window.confirmAction = function (question, yesLabel, danger) {
    return new Promise(function (resolve) {
      text.textContent = question;
      yes.textContent = yesLabel || yes.dataset.default;
      yes.classList.toggle("btn-danger", Boolean(danger));
      yes.classList.toggle("btn-primary", !danger);
      pending = resolve;
      modal.show();
    });
  };
  yes.addEventListener("click", function () {
    var answer = pending;
    pending = null;
    modal.hide();
    if (answer) answer(true);
  });
  dialog.addEventListener("shown.bs.modal", function () { yes.focus(); });
  dialog.addEventListener("hidden.bs.modal", function () {  // Cancel, Esc, the cross, a click outside
    if (!pending) return;
    var answer = pending;
    pending = null;
    answer(false);
  });

  function send(form, button) {
    form.dataset.confirmed = "1";
    if (form.requestSubmit) form.requestSubmit(button || undefined); else form.submit();
    delete form.dataset.confirmed;
  }

  // A button that asks (one of several buttons of a form, like the status buttons)
  document.addEventListener("click", function (event) {
    var button = event.target.closest("button[data-confirm]");
    if (!button || !button.form || button.disabled) return;
    event.preventDefault();
    confirmAction(button.dataset.confirm, button.dataset.confirmYes, "confirmDanger" in button.dataset)
      .then(function (ok) { if (ok) send(button.form, button); });
  });

  // A form that asks
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.dataset.confirm || form.dataset.confirmed) return;
    var watched = form.dataset.confirmIfChanged ? form.elements[form.dataset.confirmIfChanged] : null;
    if (watched && String(watched.value) === String(watched.dataset.initial)) return;
    event.preventDefault();
    var submitter = event.submitter;
    confirmAction(form.dataset.confirm, form.dataset.confirmYes, "confirmDanger" in form.dataset)
      .then(function (ok) { if (ok) send(form, submitter); });
  });
})();
