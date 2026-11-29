// Ashby quick fill (jobs.ashbyhq.com/<org>/<id>/application). Verified live 2026-11-29.
// The autofill drop zone at the top is skipped: it parses the resume over typed values.
await runQuickFill({
  ready: "#_systemfield_email",
  entry: '.ashby-application-form-field-entry, [class*="_fieldEntry_"]',
  title: ".ashby-application-form-question-title",
  skip: ".ashby-application-form-autofill-input-root",
  resume: "_systemfield_resume",
});
