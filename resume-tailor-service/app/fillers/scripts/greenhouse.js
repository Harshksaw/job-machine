// Greenhouse quick fill (boards.greenhouse.io and job-boards.greenhouse.io). Tried live
// 2026-11-29 on job-boards. The page is server rendered, so #email exists before React
// attaches; wait for React's props on it, then a little more: an upload in the first
// seconds after hydration fails with "reading 'uploadFile'" and that page never recovers.
await runQuickFill({
  ready: "#email",
  entry: '.field, .field-wrapper, .text-input-wrapper, .select__container, fieldset',
  title: "label, legend",
  skip: "[data-qf-never]",
  resume: "resume",
  prepare: async (page, task, result) => {
    const hydrated = await page.waitForFunction(
      () => Object.keys(document.querySelector("#email") || {}).some((k) => k.startsWith("__reactProps")),
      undefined, { timeout: 15000 },
    ).then(() => true, () => false);
    if (!hydrated) result.notes.push("page did not report React hydration, filled anyway");
    await page.waitForTimeout(3500);
  },
});
