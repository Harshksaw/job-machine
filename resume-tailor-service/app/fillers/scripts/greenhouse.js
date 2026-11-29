// Greenhouse quick fill (boards.greenhouse.io and job-boards.greenhouse.io). Not yet
// verified live: the react-select phone country and location fields are comboboxes.
await runQuickFill({
  ready: "#email",
  entry: '.field, .field-wrapper, .text-input-wrapper, .select__container, fieldset',
  title: "label, legend",
  skip: "[data-qf-never]",
  resume: "resume",
});
