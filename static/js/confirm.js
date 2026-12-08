/* One confirmation window for the whole app (release 1.6, templates/includes/confirm_dialog.html).
   A button or a form with data-confirm="question" asks before it is sent. data-confirm-yes: the words of the
   "yes" button; data-confirm-danger: a red "yes". A field of a form with data-confirm-change="question" asks only
   when it was changed (its data-initial holds the saved value); in its question, {new} becomes the option chosen.
   When several such fields were changed, one window asks every question, one per line.
   window.confirmAction(question, yes) gives the same window to a page's own script (the board). Without
   JavaScript, the action is sent at once: the server's rules are the same either way. */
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

  // The questions of a form's fields that were changed (data-confirm-change), and the "yes" of the first one
  function changedFields(form) {
    var questions = [];
    var yesLabel = "";
    form.querySelectorAll("[data-confirm-change]").forEach(function (field) {
      if (field.disabled || String(field.value) === String(field.dataset.initial)) return;
      var chosen = field.options ? field.options[field.selectedIndex] : null;
      questions.push(field.dataset.confirmChange.replace("{new}", chosen ? chosen.text.trim() : field.value));
      yesLabel = yesLabel || field.dataset.confirmYes || "";
    });
    return { question: questions.join("\n"), yes: yesLabel };
  }

  // A button that asks (one of several buttons of a form, like the status buttons)
  document.addEventListener("click", function (event) {
    var button = event.target.closest("button[data-confirm]");
    if (!button || !button.form || button.disabled) return;
    event.preventDefault();
    confirmAction(button.dataset.confirm, button.dataset.confirmYes, "confirmDanger" in button.dataset)
      .then(function (ok) { if (ok) send(button.form, button); });
  });

  // A form that asks, always or because some of its fields were changed
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (form.dataset.confirmed) return;
    var asked = form.dataset.confirm ? { question: form.dataset.confirm, yes: form.dataset.confirmYes }
                                     : changedFields(form);
    if (!asked.question) return;
    event.preventDefault();
    var submitter = event.submitter;
    confirmAction(asked.question, asked.yes, "confirmDanger" in form.dataset)
      .then(function (ok) { if (ok) send(form, submitter); });
  });
})();
