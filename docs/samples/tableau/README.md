# Tableau Public extract

`care_gap_tableau.csv` on the week 4 page has one `center` row and one `state` row. The UDS file has no latitude or longitude. Use the `state` abbreviation for a filled US map.

1. Go to [Tableau Public](https://public.tableau.com) and create a workbook from the CSV.
2. Set the geographic role of `state` to State/Province.
3. Put `state` on the map and `gap_points` or `severity` on color. Filter to `level` = state for the map, and `level` = center for a bar list.
4. Add filters for `gap_issue`, `pct_uninsured`, `pct_medicaid`, `pct_medicare`, `pct_private`, `pct_below_100_fpl`, the age and race shares, and `pct_rural`.
5. Publish, copy the viz URL, and set `TABLEAU_PUBLIC_URL` to that `https://public.tableau.com/...` address. The page shows the link and the embed.

A `.twb` is not included. Tableau writes that file when the workbook is saved.
