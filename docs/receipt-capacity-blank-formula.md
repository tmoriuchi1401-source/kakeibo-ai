# Blank calculated cells during capacity repair

Google CellData can omit `effectiveValue` when a formula displays an empty
string. The derived-control repair reader fell back to `userEnteredValue`,
encountered its `formulaValue` key and rejected it as an invalid scalar. A normal
blank difference cell could therefore stop the entire repair before any delta.
The former mock always synthesized an empty effectiveValue object, hiding this
representation difference.

The reader must distinguish literal inputs from the permitted calculated fields.
A missing effective value for a permitted calculated formula represents its blank
display. Formula errors and formulas in literal input fields must remain errors.
The complete writable-source digest, original inputs, column/case identity,
catalog, requests, financial OFF and ScriptLock checks remain required. This
interpretation is not receipt approval or accounting authority.

The regression fixture can now faithfully omit empty effective values. Tests
exercise the real Script reader, preserve owner edits and reject actual formula
errors. The existing bounded delta intent/readback/checkpoint mechanism remains
the repair path; no old structural batch is resent.

Fixed derived-grid/plan/send/return phases already called by the Script are now
included in the log allowlist. They contain only constant action and phase names.
No input, receipt content or raw exception message is added to public logs.

Local and synthetic successes do not establish a completed Google migration.
Real acceptance still requires the full postimage, Google formula results,
unchanged inputs and history, all financial tables and originals, followed by
the separately guarded restoration of prior settings.
