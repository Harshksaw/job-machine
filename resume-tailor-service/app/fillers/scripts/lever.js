// Lever quick fill (jobs.lever.co/<org>/<id>/apply). Not yet verified live. Lever shows an
// hCaptcha on every submit, so Harsh always presses Submit himself.
await runQuickFill({
  ready: 'input[name="email"]',
  entry: "li.application-question, .application-question",
  title: ".application-label",
  skip: "[data-qf-never]",
  resume: "resume-upload-input",
});
