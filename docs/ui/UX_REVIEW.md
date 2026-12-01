# UX review

Reviewed 2026-12-01 against the page that was a seven-step control walk, and against the invalid-agent weekly pattern.

## Before

The page was Step 1 of 7 with a row of seven pills, a suggested-move row, and a Next button. A hiring manager could jump to Outcome before seeing a chart. Free explore put the query controls in a sidebar. Captions were Streamlit's default gray. Jargon such as comparator sat in the metric label with the explanation one scroll away. A result from one step stayed on screen after Next. Integration failures used the raw client error.

## After

The page is Week 1 of 4. Each week has one intro, one Show me button, and one Next button. The chart, table, spreadsheet, and close-out stay behind Show me, so the order is fixed. The progress bar is the week number over 4. An expander on each week says what the terms mean in plain words. The gloss is added next to a term and does not replace a figure. A result banner is cleared when the week changes. Buttons that call Asana or Salesforce use a spinner named for the action, and a `finally` clears the busy flag so a failed call does not leave the button disabled. Missing credentials and a used-up daily budget are one sentence each. The page does not draw a fake task list.

## Contrast

Caption text is `#1F2937` on white. That pair is about 12:1, above the 4.5:1 body minimum. The navy banner is `#0B3A5B` with `#F7F5F2` text, also above 4.5:1. Primary buttons are Streamlit's default red on white.

## Not changed

Free explore still has the source, measure, state, and name filters, because that is the full table a reviewer already had. The public files and the Python rates are the same functions as before.
